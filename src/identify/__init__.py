from .base import IdProvider
from .kinopoisk import KinopoiskProvider
from .tmdb import TmdbProvider


def create_provider(settings) -> IdProvider:
    """Поставщик ID по настройке search_database"""
    if settings.search_database == 'kp':
        return KinopoiskProvider(settings.kinopoisk_api)
    return TmdbProvider(settings.tmdb_api)


__all__ = ['IdProvider', 'KinopoiskProvider', 'TmdbProvider', 'create_provider']
