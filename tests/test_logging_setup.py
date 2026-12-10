import logging
import os

import pytest

from src.logging_setup import setup_logging


@pytest.fixture(autouse=True)
def reset_logging():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = []
    yield
    for h in root.handlers:
        h.close()
    root.handlers = saved


def test_log_file_created_in_subdirectory(tmp_path):
    path = tmp_path / "logs" / "app.log"
    setup_logging(str(path))
    logging.getLogger("t").info("привет")
    assert path.exists()


def test_unwritable_log_file_does_not_crash(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    setup_logging(str(blocker / "app.log"))   # папка - это файл, открыть нельзя
    assert "лог только в консоли" in caplog.text or any(
        isinstance(h, logging.StreamHandler) for h in logging.getLogger().handlers)
