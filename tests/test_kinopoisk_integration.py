"""Реальные запросы к Кинопоиску: pytest -m integration, нужен KINOPOISK_API"""
import os

import pytest

from src.identify import KinopoiskProvider

pytestmark = pytest.mark.integration


@pytest.fixture
def provider():
    token = os.getenv("KINOPOISK_API")
    if not token:
        pytest.skip("не задан KINOPOISK_API")
    return KinopoiskProvider(token)


def test_movie_batman(provider, message_movie_batman):
    assert provider.find_id(message_movie_batman) == 47237


def test_serials_gto(provider, message_serials_gto):
    assert provider.find_id(message_serials_gto) == 408596
