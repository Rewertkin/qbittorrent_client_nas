"""Общие заглушки для тестов: настройки, уведомления, часы, синхронный запуск"""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.parsing import TorrentRequest  # noqa: E402
from src.settings import Settings  # noqa: E402

HASH = "1f6b39581bd5c4b89cc8bdc1543ee255382431b2"
MAGNET = f"magnet:?xt=urn:btih:{HASH}"
USER_ID = 42


def make_settings(**overrides) -> Settings:
    values = dict(tg_bot_token="123456:test", allowed_users=(USER_ID,), qb_host="qb", qb_port=8080,
                  qb_user="user", qb_password="pass", default_path="/mnt/media/Downloads",
                  movies_path="/mnt/media/Movies", serials_path="/mnt/media/Serials",
                  search_database="tmdb", tmdb_api="test-token", kinopoisk_api="kp-token",
                  metadata_wait_minutes=60, max_workers=4, log_file=None)
    values.update(overrides)
    return Settings(**values)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeNotifier:
    """Записывает, что бот отправил бы пользователю"""

    def __init__(self):
        self.sent = []      # (target, text)
        self.offers = []    # (target, message_text, error_text)
        self.results = []   # (target, DownloadResult)

    def send(self, target, text):
        self.sent.append((target, text))

    def offer_wait(self, target, message_text, error_text):
        self.offers.append((target, message_text, error_text))

    def send_result(self, target, result):
        self.results.append((target, result))
        self.sent.append((target, f"{result.result} Папка: {result.location}"))

    @property
    def texts(self):
        return [text for _, text in self.sent]


def sync_submit(target, fn, *args):
    """Вместо пула потоков: выполнить сразу"""
    fn(*args)


def tmdb_response(results):
    resp = MagicMock()
    resp.json.return_value = {"total_results": len(results), "results": results}
    return resp


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
def message_movie_batman():
    return TorrentRequest(magnet="magnet:?xt=urn:btih:MMMMMMMMMMMMMMMMMMMMMMMMMMMMMM",
                          title="Бэтмен: Начало", alternative_title="Batman Begins", year=2005)


@pytest.fixture
def message_serials_gto():
    return TorrentRequest(magnet="magnet:?xt=urn:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
                          title="Крутой учитель Онизука", alternative_title="GTO: Great Teacher Onizuka",
                          year=1999, season="1")
