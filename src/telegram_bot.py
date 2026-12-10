"""Telegram: прием сообщений, ответы, кнопка "Подождать еще".

Сообщения обрабатываются в пуле потоков, поэтому обработчик Telegram сразу
свободен для следующих сообщений.
"""
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, Iterable, Optional

import telebot
from telebot import types

from .pipeline import Pipeline, ReplyTarget, minutes_text

logger = logging.getLogger(__name__)

WAIT_CALLBACK_PREFIX = "wait:"
# пересланный пост с картинкой: текст лежит в подписи (caption)
CONTENT_TYPES = ['text', 'photo', 'video', 'document', 'animation']


@dataclass(frozen=True)
class WaitOffer:
    """Сообщение, для которого показана кнопка "Подождать еще" """
    target: ReplyTarget
    message_text: str


class TelegramBot:
    def __init__(self, bot: telebot.TeleBot, allowed_users: Iterable[int], wait_minutes: int,
                 executor: Optional[ThreadPoolExecutor] = None, max_workers: int = 8):
        self.bot = bot
        self.allowed_users = set(allowed_users)
        self.wait_minutes = wait_minutes
        self.executor = executor or ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bot-worker")
        self.pipeline: Optional[Pipeline] = None
        # кнопки "Подождать еще": id кнопки -> данные сообщения. Хранятся в памяти
        self.wait_offers: Dict[str, WaitOffer] = {}
        self._offers_lock = threading.Lock()

        bot.register_message_handler(self.on_message, content_types=CONTENT_TYPES, func=lambda m: True)
        bot.register_callback_query_handler(
            self.on_wait_button, func=lambda call: (call.data or '').startswith(WAIT_CALLBACK_PREFIX))

    def attach(self, pipeline: Pipeline):
        self.pipeline = pipeline

    # --- Notifier ------------------------------------------------------------
    def send(self, target: ReplyTarget, text: str, reply_markup=None):
        """Ответить на сообщение пользователя, не роняя обработку при ошибке Telegram API"""
        try:
            self.bot.send_message(target.chat_id, text, reply_markup=reply_markup,
                                  reply_parameters=types.ReplyParameters(message_id=target.message_id,
                                                                         allow_sending_without_reply=True))
        except telebot.apihelper.ApiTelegramException:
            logger.exception("Ошибка при отправке сообщения в Telegram")

    def offer_wait(self, target: ReplyTarget, message_text: str, error_text: str):
        """Сообщение об ошибке получения файлов с кнопкой "Подождать еще N минут" """
        offer_id = uuid.uuid4().hex[:16]
        with self._offers_lock:
            self.wait_offers[offer_id] = WaitOffer(target, message_text)

        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"Подождать еще {minutes_text(self.wait_minutes)}",
                                              callback_data=WAIT_CALLBACK_PREFIX + offer_id))
        self.send(target, error_text, reply_markup=markup)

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
