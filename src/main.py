"""бот для добавления на скачивание на основе переданного сообщения"""
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict

import telebot
from telebot import types

from . import kinopoisk_api as kp
from . import tmdb_api as tmdb
from . import qbittorrent_client as qb
from .message_tools import Message_data
from .metadata_tools import Metadata, get_name_torrent
from .metadata_waiter import (MetadataWaiter, WaitRequest, STAGE_FAST, STAGE_LONG,
                              FAST_WAIT_SECONDS, FAST_CHECK_SECONDS, LONG_CHECK_SECONDS)
from .config_data import env_keys, config, get_allowed_users
from .config_logger import setup_logging


setup_logging()
logger = logging.getLogger(__name__)
logger.info("Логирование запущено")

TG_BOT_TOKEN = env_keys.TG_BOT_TOKEN
bot = telebot.TeleBot(TG_BOT_TOKEN)

WHITELIST = get_allowed_users(env_keys, config)

# сколько минут ждать список файлов после нажатия кнопки "Подождать еще"
METADATA_WAIT_MINUTES = int(getattr(config, 'metadata_wait_minutes', 60))
# сообщения обрабатываются в пуле, чтобы долгие операции не блокировали прием новых
MAX_WORKERS = int(getattr(config, 'max_workers', 8))



def minutes_text(n: int) -> str:
    """'1 минуту', '2 минуты', '60 минут'"""
    if n % 10 == 1 and n % 100 != 11:
        word = "минуту"
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        word = "минуты"
    else:
        word = "минут"
    return f"{n} {word}"


executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="bot-worker")


@dataclass(frozen=True)
class ReplyTarget:
    """Куда отвечать: чат и исходное сообщение пользователя"""
    chat_id: int
    message_id: int


@dataclass(frozen=True)
class WaitOffer:
    """Сообщение, для которого показана кнопка "Подождать еще" """
    target: ReplyTarget
    message_text: str


# кнопки "Подождать еще": id кнопки -> данные сообщения. Хранятся в памяти
wait_offers: Dict[str, WaitOffer] = {}
wait_offers_lock = threading.Lock()


def startup_checks():
    """Проверки при старте: пишем в лог понятную причину, если что-то не настроено"""
    search_database = getattr(config, 'search_database', None)
    if search_database == 'tmdb' and not tmdb.is_configured():
        logger.error("search_database = tmdb, но не задан TMDB_API - ID фильмов искаться не будут")
    elif search_database == 'kp' and not kp.is_configured():
        logger.error("search_database = kp, но не задан KINOPOISK_API - ID фильмов искаться не будут")
    elif search_database not in ('tmdb', 'kp'):
        logger.error("search_database = %r, допустимо 'tmdb' или 'kp' - ID фильмов искаться не будут", search_database)

    try:
        version = qb.check_connection()
        logger.info("Подключение к qBittorrent: OK, версия %s", version)
    except Exception as e:
        logger.error("Подключение к qBittorrent не удалось: %s", qb.describe_error(e))
        return
    try:
        removed = qb.cleanup_stale_waits()
        if removed:
            logger.info("Удалено временных торрентов от прошлого запуска: %d", removed)
    except Exception:
        logger.exception("Не удалось удалить временные торренты от прошлого запуска")


def send(target: ReplyTarget, text: str, reply_markup=None):
    """Ответить на сообщение пользователя, не роняя обработку при ошибке Telegram API"""
    try:
        bot.send_message(target.chat_id, text, reply_markup=reply_markup,
                         reply_parameters=types.ReplyParameters(message_id=target.message_id,
                                                                allow_sending_without_reply=True))
    except telebot.apihelper.ApiTelegramException:
        logger.exception("Ошибка при отправке сообщения в Telegram")


def run_safely(target: ReplyTarget, fn, *args):
    """Выполнить шаг обработки; любую ошибку залогировать и сообщить пользователю"""
    try:
        fn(*args)
    except Exception as e:
        logger.exception("Ошибка при обработке сообщения")
        send(target, f"Ошибка при обработке сообщения: {qb.describe_error(e)}")


def submit(target: ReplyTarget, fn, *args):
    executor.submit(run_safely, target, fn, *args)


# текст и посты с вложением: у пересланного поста с картинкой текст лежит в подписи (caption)
@bot.message_handler(func=lambda message: True,
                     content_types=['text', 'photo', 'video', 'document', 'animation'])
def echo_all(message):
    target = ReplyTarget(message.chat.id, message.message_id)
    user_id = message.from_user.id
    if user_id not in WHITELIST:
        send(target, "❌ Извините, у вас нет доступа к этому боту.")
        logger.warning("Доступ запрещен для %s", user_id)
        return

    # обработка в пуле потоков: обработчик Telegram сразу свободен для следующих сообщений
    submit(target, process_message, target, message.text or message.caption or '')


def process_message(target: ReplyTarget, text: str):
    send(target, "Анализируем сообщение...")

    message_data = Message_data.prepare_message_data(text)  # получаем данные из сообщения
    logger.info("Данные из сообщения: %r", message_data)

    if not message_data.magnet:
        send(target, "Магнет ссылка не найдена!")
        return

    # торрент добавляется в qBittorrent один раз; дальше список файлов ждет фоновый поток,
    # а этот поток сразу свободен для следующих сообщений
    if begin_wait(target, text, message_data.magnet, STAGE_FAST):
        send(target, "Получаем список файлов через qBittorrent, это может занять до минуты...")


def begin_wait(target: ReplyTarget, text: str, magnet: str, stage: str) -> bool:
    """Добавить торрент в qBittorrent и поставить в ожидание списка файлов.
    stage: STAGE_FAST - первая минута после сообщения, STAGE_LONG - после кнопки "Подождать еще"."""
    try:
        info_hash = qb.get_info_hash(magnet)
    except qb.GetInfoFromMagnet as e:
        send(target, f"Не удалось получить список файлов торрента: {qb.describe_error(e)}")
        return False

    if waiter.is_waiting(info_hash):
        send(target, "Этот торрент уже ожидает список файлов.")
        return False

    try:
        info_hash, owned = qb.start_metadata_wait(magnet)
    except Exception as e:
        logger.exception("Не удалось добавить торрент для получения списка файлов")
        send(target, f"Не удалось получить список файлов торрента: {qb.describe_error(e)}")
        return False

    if stage == STAGE_FAST:
        deadline = waiter.now() + FAST_WAIT_SECONDS
        check_interval = FAST_CHECK_SECONDS
    else:
        deadline = waiter.deadline_after(METADATA_WAIT_MINUTES)
        check_interval = LONG_CHECK_SECONDS

    request = WaitRequest(info_hash=info_hash, magnet=magnet, message_text=text,
                          chat_id=target.chat_id, message_id=target.message_id,
                          deadline=deadline, owned=owned, stage=stage, check_interval=check_interval)
    if not waiter.add(request):
        send(target, "Этот торрент уже ожидает список файлов.")
        return False
    return True


def continue_with_metadata(target: ReplyTarget, message_data: Message_data, metadata: Metadata,
                           waited_hash: str = None):
    """Вторая часть алгоритма: поиск ID, выбор папки и добавление торрента.
    waited_hash - торрент бота, который уже в qBittorrent: его перемещаем, а не добавляем заново."""
    logger.info("Метаданные: name=%s, inDir=%s, isMovies=%s, files=%s",
                metadata.name, metadata.inDir, metadata.isMovies, metadata.files)

    send(target, "Подготавливаем torrent к скачиванию...")

    id_film = 0
    if metadata.isMovies:
        if config.search_database == 'kp':
            id_film = kp.get_id_kinopoisk(message_data)
        elif config.search_database == 'tmdb':
            id_film = tmdb.get_id_tmdb(message_data)

    id_suffix = None
    if id_film > 0 and config.search_database == 'kp':
        id_suffix = 'kp' + str(id_film)
    elif id_film > 0 and config.search_database == 'tmdb':
        id_suffix = f'[tmdbid-{id_film}]'

    # подготавливаем путь для скачивания
    tags_add = []
    title_folder = ''
    if not metadata.inDir:
        # если нет папки 1 уровня в торренте, формируем ее название
        title_folder = get_name_torrent(message_data, metadata, id_suffix)
    elif id_suffix is not None:
        # если папка есть, ее надо будет переименовать на пост обработке,
        # для этого добавим тег, по которому скрипт найдет скачанную папку
        tags_add = [id_suffix]

    # определяем, в какую папку скачиваем
    if id_suffix is not None:
        path_download = config.serials_path if message_data.season else config.movies_path
    else:
        path_download = config.default_path

    if title_folder:
        path_download = path_download + '/' + title_folder

    # наименование торрента в клиенте
    name_torrent = get_name_torrent(message_data, metadata, id_suffix)

    # добавляем задачу на скачивание
    if waited_hash:
        result_string = qb.finish_metadata_wait(waited_hash, rename=name_torrent,
                                                path=path_download, tags_add=tags_add)
    else:
        result_string = qb.add_torrent_from_magnet(message_data.magnet, rename=name_torrent,
                                                   path=path_download, tags_add=tags_add)
    send(target, result_string + f" Папка: {path_download}")


# --- кнопка "Подождать еще" -------------------------------------------------

WAIT_CALLBACK_PREFIX = "wait:"


def offer_wait(target: ReplyTarget, message_text: str, error: Exception):
    """Сообщение об ошибке получения файлов с кнопкой "Подождать еще N минут" """
    offer_id = uuid.uuid4().hex[:16]
    with wait_offers_lock:
        wait_offers[offer_id] = WaitOffer(target, message_text)

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(f"Подождать еще {minutes_text(METADATA_WAIT_MINUTES)}",
                                          callback_data=WAIT_CALLBACK_PREFIX + offer_id))
    send(target, f"Не удалось получить список файлов торрента: {qb.describe_error(error)}",
         reply_markup=markup)


@bot.callback_query_handler(func=lambda call: (call.data or '').startswith(WAIT_CALLBACK_PREFIX))
def on_wait_button(call):
    if call.from_user.id not in WHITELIST:
        bot.answer_callback_query(call.id, "Нет доступа")
        return

    offer_id = call.data[len(WAIT_CALLBACK_PREFIX):]
    with wait_offers_lock:
        offer = wait_offers.pop(offer_id, None)

    if offer is None:
        bot.answer_callback_query(call.id, "Запрос устарел (бот перезапускался). Отправь сообщение заново.",
                                  show_alert=True)
        return

    bot.answer_callback_query(call.id)
    # убираем кнопку, чтобы не нажать дважды
    try:
        bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
    except telebot.apihelper.ApiTelegramException:
        logger.exception("Не удалось убрать кнопку")

    submit(offer.target, start_wait, offer)


def start_wait(offer: WaitOffer):
    message_data = Message_data.prepare_message_data(offer.message_text)
    if not begin_wait(offer.target, offer.message_text, message_data.magnet, STAGE_LONG):
        return
    send(offer.target, f"Ждем список файлов до {minutes_text(METADATA_WAIT_MINUTES)}, проверяю раз в минуту. "
                       "Можно отправлять другие торренты.")


def on_wait_ready(request: WaitRequest, files):
    """Список файлов получен - продолжаем алгоритм с того же места"""
    target = ReplyTarget(request.chat_id, request.message_id)
    logger.info("Список файлов получен (%s): %s", request.stage, request.info_hash)
    if request.stage == STAGE_LONG:
        send(target, "Список файлов получен!")

    message_data = Message_data.prepare_message_data(request.message_text)
    metadata = Metadata.from_data(qb.build_torrent_info(request.info_hash, request.magnet, files))
    continue_with_metadata(target, message_data, metadata,
                           waited_hash=request.info_hash if request.owned else None)


def on_wait_timeout(request: WaitRequest):
    """Время ожидания вышло - убираем временный торрент и предлагаем подождать (еще)"""
    target = ReplyTarget(request.chat_id, request.message_id)
    logger.info("Список файлов не получен (%s): %s", request.stage, request.info_hash)
    if request.owned:
        qb.cancel_metadata_wait(request.info_hash)
    offer_wait(target, request.message_text, qb.MetadataTimeout(qb.METADATA_TIMEOUT_TEXT))


def submit_wait_result(fn, request: WaitRequest, *args):
    """Запуск обработчиков ожидания в пуле потоков с сообщением об ошибке пользователю"""
    submit(ReplyTarget(request.chat_id, request.message_id), fn, request, *args)


waiter = MetadataWaiter(submit=submit_wait_result, on_ready=on_wait_ready, on_timeout=on_wait_timeout)


if __name__ == '__main__':
    startup_checks()
    waiter.start()
    logger.info("Бот запущен...")
    bot.infinity_polling()
