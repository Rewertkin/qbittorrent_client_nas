"""Цепочка обработки сообщения, без привязки к Telegram.

сообщение -> разбор -> торрент в qBittorrent и ожидание списка файлов (фоновый поток)
          -> поиск ID -> имя, папка, теги -> загрузка

Ответы пользователю идут через Notifier, поэтому цепочку можно проверять без Telegram.
"""
import logging
from dataclasses import dataclass
from typing import Callable, Optional, Protocol

from .identify import FoundTitle, IdProvider, KIND_TV
from .parsing import TorrentRequest, parse_message
from .planner import plan_download
from .settings import Settings
from .torrent.metadata import TorrentMetadata
from .torrent.qbittorrent import (QBittorrent, TorrentError, MetadataTimeout, METADATA_TIMEOUT_TEXT,
                                  get_info_hash)
from .torrent.waiter import (MetadataWaiter, WaitRequest, STAGE_FAST, STAGE_LONG,
                             FAST_WAIT_SECONDS, FAST_CHECK_SECONDS, LONG_CHECK_SECONDS)

logger = logging.getLogger(__name__)

ALREADY_WAITING_TEXT = "Этот торрент уже ожидает список файлов."
FILES_ERROR_PREFIX = "Не удалось получить список файлов торрента: "


@dataclass(frozen=True)
class ReplyTarget:
    """Куда отвечать: чат и исходное сообщение пользователя"""
    chat_id: int
    message_id: int


@dataclass(frozen=True)
class DownloadResult:
    """Итог добавления торрента для сообщения пользователю"""
    result: str                          # "Торрент добавлен!" или текст ошибки
    location: str                        # где окажутся файлы
    found_title: Optional[str] = None    # "Название (год)" у поставщика ID
    found_url: Optional[str] = None      # ссылка на страницу фильма
    fix_hash: Optional[str] = None       # торрент, у которого можно исправить ID (кнопка)
    provider_name: Optional[str] = None


FIX_PROMPT_EXAMPLES = {
    "TMDB": "1583756\nhttps://www.themoviedb.org/movie/1583756\nhttps://www.themoviedb.org/movie/1583756-nobody",
    "Кинопоиск": "1234567\nhttps://www.kinopoisk.ru/film/1234567/",
}
FIX_OK_TEXT = "ID исправлен!"


class Notifier(Protocol):
    def send(self, target: ReplyTarget, text: str) -> None:
        """Сообщение пользователю"""

    def offer_wait(self, target: ReplyTarget, message_text: str, error_text: str) -> None:
        """Сообщение об ошибке получения файлов с кнопкой "Подождать еще" """

    def send_result(self, target: ReplyTarget, result: DownloadResult) -> None:
        """Итог добавления торрента: папка, найденный фильм, кнопка исправления ID"""


def minutes_text(n: int) -> str:
    """'1 минуту', '2 минуты', '60 минут'"""
    if n % 10 == 1 and n % 100 != 11:
        word = "минуту"
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        word = "минуты"
    else:
        word = "минут"
    return f"{n} {word}"


class Pipeline:
    def __init__(self, settings: Settings, qb: QBittorrent, provider: IdProvider, notifier: Notifier,
                 submit: Callable, clock: Optional[Callable[[], float]] = None):
        """submit(target, fn, *args) - запуск шага в пуле потоков с сообщением об ошибке пользователю"""
        self.settings = settings
        self.qb = qb
        self.provider = provider
        self.notifier = notifier
        self._submit = submit
        waiter_kwargs = {'clock': clock} if clock else {}
        self.waiter = MetadataWaiter(check_files=qb.try_get_files, submit=self._submit_wait_result,
                                     on_ready=self.on_wait_ready, on_timeout=self.on_wait_timeout,
                                     **waiter_kwargs)

    # --- вход ----------------------------------------------------------------
    def handle_message(self, target: ReplyTarget, text: str):
        send = self.notifier.send
        send(target, "Анализируем сообщение...")

        request = parse_message(text)
        logger.info("Данные из сообщения: %r", request)

        if not request.magnet:
            send(target, "Магнет ссылка не найдена!")
            return

        # торрент добавляется в qBittorrent один раз; дальше список файлов ждет фоновый поток,
        # а этот поток сразу свободен для следующих сообщений
        if self.begin_wait(target, text, request.magnet, STAGE_FAST):
            send(target, "Получаем список файлов через qBittorrent, это может занять до минуты...")

    def handle_wait_button(self, target: ReplyTarget, text: str):
        """Нажата кнопка "Подождать еще" """
        request = parse_message(text)
        if self.begin_wait(target, text, request.magnet, STAGE_LONG):
            minutes = minutes_text(self.settings.metadata_wait_minutes)
            self.notifier.send(target, f"Ждем список файлов до {minutes}, проверяю раз в минуту. "
                                       "Можно отправлять другие торренты.")

    # --- ожидание списка файлов ----------------------------------------------
    def begin_wait(self, target: ReplyTarget, text: str, magnet: str, stage: str) -> bool:
        """Добавить торрент в qBittorrent и поставить в ожидание списка файлов"""
        send = self.notifier.send
        try:
            info_hash = get_info_hash(magnet)
        except TorrentError as e:
            send(target, FILES_ERROR_PREFIX + self.qb.describe_error(e))
            return False

        if self.waiter.is_waiting(info_hash):
            send(target, ALREADY_WAITING_TEXT)
            return False

        try:
            info_hash, owned = self.qb.start_wait(magnet)
        except Exception as e:
            logger.exception("Не удалось добавить торрент для получения списка файлов")
            send(target, FILES_ERROR_PREFIX + self.qb.describe_error(e))
            return False

        if stage == STAGE_FAST:
            deadline, check_interval = self.waiter.now() + FAST_WAIT_SECONDS, FAST_CHECK_SECONDS
        else:
            deadline = self.waiter.deadline_after(self.settings.metadata_wait_minutes)
            check_interval = LONG_CHECK_SECONDS

        wait = WaitRequest(info_hash=info_hash, magnet=magnet, message_text=text,
                           chat_id=target.chat_id, message_id=target.message_id,
                           deadline=deadline, owned=owned, stage=stage, check_interval=check_interval)
        if not self.waiter.add(wait):
            send(target, ALREADY_WAITING_TEXT)
            return False
        return True

    def _submit_wait_result(self, fn, wait: WaitRequest, *args):
        self._submit(ReplyTarget(wait.chat_id, wait.message_id), fn, wait, *args)

    def on_wait_ready(self, wait: WaitRequest, files):
        """Список файлов получен - продолжаем алгоритм"""
        target = ReplyTarget(wait.chat_id, wait.message_id)
        logger.info("Список файлов получен (%s): %s", wait.stage, wait.info_hash)
        if wait.stage == STAGE_LONG:
            self.notifier.send(target, "Список файлов получен!")

        request = parse_message(wait.message_text)
        metadata = self.qb.get_metadata(wait.info_hash, files)
        self.download(target, request, metadata, waited_hash=wait.info_hash if wait.owned else None)

    def on_wait_timeout(self, wait: WaitRequest):
        """Время ожидания вышло - убираем торрент и предлагаем подождать (еще)"""
        target = ReplyTarget(wait.chat_id, wait.message_id)
        logger.info("Список файлов не получен (%s): %s", wait.stage, wait.info_hash)
        if wait.owned:
            self.qb.cancel_wait(wait.info_hash)
        self.notifier.offer_wait(target, wait.message_text,
                                 FILES_ERROR_PREFIX + self.qb.describe_error(MetadataTimeout(METADATA_TIMEOUT_TEXT)))

    # --- поиск ID и загрузка --------------------------------------------------
    def find_title(self, request: TorrentRequest, metadata: TorrentMetadata) -> Optional[FoundTitle]:
        """Фильм/сериал у поставщика ID; None, если это не видео или ID не найден"""
        if not metadata.has_video:
            return None
        found = self.provider.find(request)
        if found:
            logger.info("%s: найден ID %s (год %s) для %r (%s)", self.provider.name, found.id, found.year,
                        request.title, request.year)
        else:
            logger.info("%s: ID не найден для %r (%s)", self.provider.name, request.title, request.year)
        return found

    def download(self, target: ReplyTarget, request: TorrentRequest, metadata: TorrentMetadata,
                 waited_hash: Optional[str] = None):
        """Поиск ID, выбор папки и загрузка.
        waited_hash - торрент бота, который уже в qBittorrent: его перемещаем, а не добавляем заново."""
        logger.info("Метаданные: name=%s, has_root_folder=%s, has_video=%s, files=%d",
                    metadata.name, metadata.has_root_folder, metadata.has_video, len(metadata.files))
        self.notifier.send(target, "Подготавливаем torrent к скачиванию...")

        s = self.settings
        found = self.find_title(request, metadata)
        plan = plan_download(request, metadata, found, self.provider.suffix(found.id) if found else None,
                             s.default_path, s.movies_path, s.serials_path)

        if waited_hash:
            result = self.qb.finish_wait(waited_hash, rename=plan.name, path=plan.path,
                                         root_folder=plan.root_folder, rename_root_to=plan.rename_root_to)
        else:
            # торрент добавлен не ботом и уже есть в клиенте - qBittorrent его не добавит повторно
            result = self.qb.add(request.magnet, rename=plan.name, path=plan.path)
        logger.info("Итог: %s Имя: %r, файлы: %s", result, plan.name, plan.location)
        # исправить ID можно только у видео, которое бот сам добавил и успешно разложил
        can_fix = bool(waited_hash) and metadata.has_video and result == "Торрент добавлен!"
        self.notifier.send_result(target, self._result(result, plan.location, found,
                                                       waited_hash if can_fix else None))

    def _result(self, result: str, location: str, found: Optional[FoundTitle],
                fix_hash: Optional[str]) -> DownloadResult:
        title = None
        if found:
            title = found.title or str(found.id)
            if found.year:
                title = f"{title} ({found.year})"
        return DownloadResult(result=result, location=location, found_title=title,
                              found_url=self.provider.url(found) if found else None,
                              fix_hash=fix_hash, provider_name=self.provider.name)

    # --- ручное исправление ID ------------------------------------------------
    def fix_problem(self, info_hash: str) -> Optional[str]:
        """Почему у торрента нельзя менять ID; None - можно"""
        progress = self.qb.progress(info_hash)
        if progress is None:
            return "Торрент не найден в qBittorrent."
        if progress >= 1:
            return "Торрент уже скачан полностью - ID можно менять только во время загрузки."
        return None

    def fix_id(self, target: ReplyTarget, info_hash: str, text: str):
        """Пользователь прислал правильный ID: все данные берутся по нему из API,
        торрент переименовывается и переносится по тем же правилам, что при добавлении"""
        send = self.notifier.send
        reference = self.provider.parse_reference(text)
        if reference is None:
            send(target, self.fix_prompt())
            return

        problem = self.fix_problem(info_hash)
        if problem:
            send(target, problem)
            return

        metadata = self.qb.current_metadata(info_hash)
        found = self.provider.lookup(reference, is_series=metadata.looks_like_series)
        if found is None:
            send(target, f"В {self.provider.name} нет фильма или сериала с ID {reference.id}.")
            return

        is_series = found.kind == KIND_TV
        request = TorrentRequest(title=found.title, year=found.year,
                                 season="1" if is_series else None,
                                 season_number=metadata.season_number if is_series else None)
        s = self.settings
        plan = plan_download(request, metadata, found, self.provider.suffix(found.id),
                             s.default_path, s.movies_path, s.serials_path)
        result = self.qb.finish_wait(info_hash, rename=plan.name, path=plan.path,
                                     root_folder=plan.root_folder, rename_root_to=plan.rename_root_to)
        ok = result == "Торрент добавлен!"
        logger.info("ID исправлен вручную на %s: %s Имя: %r, файлы: %s", found.id, result, plan.name, plan.location)
        self.notifier.send_result(target, self._result(FIX_OK_TEXT if ok else result, plan.location, found,
                                                       info_hash if ok else None))

    def fix_prompt(self) -> str:
        examples = FIX_PROMPT_EXAMPLES.get(self.provider.name, "")
        return f"Пришли ID или ссылку на {self.provider.name}, например:\n{examples}".rstrip()
