"""Telegram: прием сообщений, ответы, кнопка "Подождать еще".

Сообщения обрабатываются в пуле потоков, поэтому обработчик Telegram сразу
свободен для следующих сообщений.

На каждое сообщение пользователя бот ведет одно сообщение-статус и редактирует
его по ходу обработки. Telegram не присылает уведомление об изменении сообщения,
поэтому если событие случилось позже STATUS_EDIT_WINDOW_SECONDS (истекла минута
ожидания, закончилось долгое ожидание), бот присылает новое сообщение.
"""
import html
import logging
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Optional, Tuple

import requests
import telebot
from telebot import types

from .pipeline import Pipeline, ReplyTarget, minutes_text

logger = logging.getLogger(__name__)

WAIT_CALLBACK_PREFIX = "wait:"
# пересланный пост с картинкой: текст лежит в подписи (caption)
CONTENT_TYPES = ['text', 'photo', 'video', 'document', 'animation']
STATUS_EDIT_WINDOW_SECONDS = 45   # позже - новое сообщение с уведомлением вместо правки
SEND_RETRY_DELAYS = (1, 3)        # повторы отправки при сбое сети: через 1 и еще через 3 секунды
NETWORK_ERRORS = (requests.exceptions.ConnectionError, requests.exceptions.Timeout)  # SSLError тоже здесь
MAX_TRACKED_STATUSES = 500        # сколько сообщений-статусов помнить


@dataclass(frozen=True)
class WaitOffer:
    """Сообщение, для которого показана кнопка "Подождать еще" """
    target: ReplyTarget
    message_text: str


class TelegramBot:
    def __init__(self, bot: telebot.TeleBot, allowed_users: Iterable[int], wait_minutes: int,
                 executor: Optional[ThreadPoolExecutor] = None, max_workers: int = 8,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.bot = bot
        self.allowed_users = set(allowed_users)
        self.wait_minutes = wait_minutes
        self.executor = executor or ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bot-worker")
        self.pipeline: Optional[Pipeline] = None
        # кнопки "Подождать еще": id кнопки -> данные сообщения. Хранятся в памяти
        self.wait_offers: Dict[str, WaitOffer] = {}
        self._offers_lock = threading.Lock()
        # сообщение пользователя -> (id сообщения-статуса, когда отправлено)
        self._statuses: "OrderedDict[ReplyTarget, Tuple[int, float]]" = OrderedDict()
        self._status_lock = threading.Lock()
        self._clock = clock
        self._sleep = sleep

        bot.register_message_handler(self.on_message, content_types=CONTENT_TYPES, func=lambda m: True)
        bot.register_callback_query_handler(
            self.on_wait_button, func=lambda call: (call.data or '').startswith(WAIT_CALLBACK_PREFIX))

    def attach(self, pipeline: Pipeline):
        self.pipeline = pipeline

    # --- Notifier ------------------------------------------------------------
    def send(self, target: ReplyTarget, text: str, reply_markup=None, parse_mode: Optional[str] = None):
        """Показать пользователю текст: правкой сообщения-статуса или новым сообщением.
        Ошибки Telegram API логируются и не роняют обработку."""
        with self._status_lock:
            status = self._statuses.get(target)
        if status and self._clock() - status[1] <= STATUS_EDIT_WINDOW_SECONDS:
            if self._edit(target, status[0], text, reply_markup, parse_mode):
                return
        self._send_new(target, text, reply_markup, parse_mode)

    def send_result(self, target: ReplyTarget, result: str, location: str):
        """Итог и папка. Путь - моноширинным шрифтом: иначе Telegram превращает
        части пути вроде "/Season" в команды бота"""
        self.send(target, f"{html.escape(result)}\nПапка: <code>{html.escape(location)}</code>", parse_mode='HTML')

    def _edit(self, target: ReplyTarget, message_id: int, text: str, reply_markup,
              parse_mode: Optional[str] = None) -> bool:
        try:
            self.bot.edit_message_text(text, chat_id=target.chat_id, message_id=message_id,
                                       reply_markup=reply_markup, parse_mode=parse_mode)
            return True
        except Exception as e:
            # ошибки Telegram API и сети не должны ронять обработку
            if 'message is not modified' in str(e):
                return True
            logger.warning("Не удалось изменить сообщение-статус, отправляю новое: %s", e)
            return False

    def _with_retry(self, fn, *args, **kwargs):
        """Вызов Telegram API с повторами при сбое сети (SSL EOF, обрыв соединения, таймаут)"""
        for delay in SEND_RETRY_DELAYS:
            try:
                return fn(*args, **kwargs)
            except NETWORK_ERRORS as e:
                logger.warning("Сбой связи с Telegram, повтор через %s с: %s", delay, type(e).__name__)
                self._sleep(delay)
        return fn(*args, **kwargs)

    def _send_new(self, target: ReplyTarget, text: str, reply_markup, parse_mode: Optional[str] = None):
        try:
            sent = self._with_retry(
                self.bot.send_message, target.chat_id, text, reply_markup=reply_markup, parse_mode=parse_mode,
                reply_parameters=types.ReplyParameters(message_id=target.message_id,
                                                       allow_sending_without_reply=True))
        except Exception:
            # ошибки Telegram API и сети (нет связи с api.telegram.org) не должны ронять обработку
            logger.exception("Ошибка при отправке сообщения в Telegram")
            return
        message_id = getattr(sent, 'message_id', None)
        if isinstance(message_id, int):
            with self._status_lock:
                self._statuses[target] = (message_id, self._clock())
                self._statuses.move_to_end(target)
                while len(self._statuses) > MAX_TRACKED_STATUSES:
                    self._statuses.popitem(last=False)

    def offer_wait(self, target: ReplyTarget, message_text: str, error_text: str):
        """Сообщение об ошибке получения файлов с кнопкой "Подождать еще N минут" """
        offer_id = uuid.uuid4().hex[:16]
        with self._offers_lock:
            self.wait_offers[offer_id] = WaitOffer(target, message_text)

        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"Подождать еще {minutes_text(self.wait_minutes)}",
                                              callback_data=WAIT_CALLBACK_PREFIX + offer_id))
        self.send(target, error_text, reply_markup=markup)

    def notify_users(self, text: str):
        """Сообщение всем пользователям с доступом (в личный чат с ботом)"""
        for user_id in self.allowed_users:
            try:
                self._with_retry(self.bot.send_message, user_id, text)
            except Exception:
                # например, нет связи с Telegram при старте: бот продолжает запуск
                logger.exception("Не удалось отправить сообщение пользователю %s", user_id)

    # --- выполнение в пуле потоков -------------------------------------------
    def submit(self, target: ReplyTarget, fn, *args):
        self.executor.submit(self._run_safely, target, fn, *args)

    def _run_safely(self, target: ReplyTarget, fn, *args):
        """Выполнить шаг обработки; любую ошибку залогировать и сообщить пользователю"""
        try:
            fn(*args)
        except Exception as e:
            logger.exception("Ошибка при обработке сообщения")
            describe = self.pipeline.qb.describe_error if self.pipeline else str
            self.send(target, f"Ошибка при обработке сообщения: {describe(e)}")

    # --- обработчики Telegram ------------------------------------------------
    def on_message(self, message):
        target = ReplyTarget(message.chat.id, message.message_id)
        user_id = message.from_user.id
        if user_id not in self.allowed_users:
            self.send(target, "❌ Извините, у вас нет доступа к этому боту.")
            logger.warning("Доступ запрещен для %s", user_id)
            return
        self.submit(target, self.pipeline.handle_message, target, message.text or message.caption or '')

    def on_wait_button(self, call):
        if call.from_user.id not in self.allowed_users:
            self.bot.answer_callback_query(call.id, "Нет доступа")
            return

        offer_id = call.data[len(WAIT_CALLBACK_PREFIX):]
        with self._offers_lock:
            offer = self.wait_offers.pop(offer_id, None)

        if offer is None:
            self.bot.answer_callback_query(
                call.id, "Запрос устарел (бот перезапускался). Отправь сообщение заново.", show_alert=True)
            return

        self.bot.answer_callback_query(call.id)
        # убираем кнопку, чтобы не нажать дважды
        try:
            self.bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
        except telebot.apihelper.ApiTelegramException:
            logger.exception("Не удалось убрать кнопку")

        self.submit(offer.target, self.pipeline.handle_wait_button, offer.target, offer.message_text)

    def run(self):
        self.bot.infinity_polling()
