from .base import FoundTitle, IdProvider, KIND_MOVIE, KIND_TV, TitleReference
from .kinopoisk import KinopoiskProvider
from .tmdb import TmdbProvider


def create_provider(settings) -> IdProvider:
    """Поставщик ID по настройке search_database"""
    if settings.search_database == 'kp':
        return KinopoiskProvider(settings.kinopoisk_api)
    return TmdbProvider(settings.tmdb_api)


__all__ = ['FoundTitle', 'IdProvider', 'KIND_MOVIE', 'KIND_TV', 'TitleReference', 'KinopoiskProvider', 'TmdbProvider', 'create_provider']
