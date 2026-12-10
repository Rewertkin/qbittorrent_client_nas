"""Разбор пересланного сообщения с описанием раздачи"""
import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

# magnet ссылка: строгий префикс, чтобы слово "magnet" в названии не принималось за ссылку
MAGNET_REGEX = re.compile(r'magnet:\?[^\s<>"\'`]+', re.IGNORECASE)

# год: 4 цифры сразу после '[' в диапазоне 1900-2099 (а не, например, [1080p])
YEAR_REGEX = re.compile(r'\[((?:19|20)\d{2})\b')

# несколько сезонов в одной раздаче: группы 1 и 2 - первый и последний сезон
SEASON_RANGE_PATTERNS = [
    re.compile(r'\bS(\d{1,2})(?:E\d{1,3})?\s*-\s*S?(\d{1,2})\b', re.IGNORECASE),                # S01-S09, S01-09
    # Сезоны: 1-3 (но не "1 сезон: 1-10 серии" - это диапазон серий)
    re.compile(r'\b(?:сезоны?|seasons?)\s*:?\s*(\d+)\s*-\s*(\d+)(?!\d)(?!\s*(?:сери|эпизод|episod|из\b))',
               re.IGNORECASE),
    re.compile(r'\b(\d+)\s*-\s*(\d+)\s*(?:-?[йе]\s+)?(?:сезон|сезона|сезоны)\b', re.IGNORECASE),  # 1-9 сезоны
]
# признаки сериала, по порядку проверки. Группа 1 - номер сезона
SEASON_PATTERNS = [
    re.compile(r'\bS(\d{1,2})(?:E\d{1,3})?\b', re.IGNORECASE),                       # S02, S02E05
    re.compile(r'\b(\d+)\s*(?:-?й\s+)?(?:сезон|сезона|сезоны)\b', re.IGNORECASE),       # 3 сезон, 1-й сезон
    re.compile(r'\b(?:сезоны?|seasons?)\s*:?\s*(\d+)', re.IGNORECASE),                  # Сезон: 1, Season 2
]
# признаки сериала без номера сезона - считаем первым сезоном:
# [43 из 43], [64+4 из 64+4], [1-12 из 24], "Серии: 1-10 из 10", [TV], [TV+Special], (ТВ-2)
EPISODES_PATTERNS = [
    re.compile(r'\[\s*\d+(?:\s*[-+]\s*\d+)*\s+из\s+\d+(?:\s*[-+]\s*\d+)*\s*(?:\]|,)'),
    re.compile(r'\[\s*(?:TV|ТВ)(?:\s*\+[^\]]*)?\s*\]', re.IGNORECASE),
    re.compile(r'\((?:TV|ТВ)-?\d*\)', re.IGNORECASE),
    re.compile(r'\bсери[ияй]\s*:?\s*\d+(?:\s*-\s*\d+)?\s+из\s+\d+', re.IGNORECASE),
    re.compile(r'\bepisodes?\s*:?\s*\d+(?:\s*-\s*\d+)?\s+(?:of|из)\s+\d+', re.IGNORECASE),
]

# сегменты вида "Сезон: 1", "Серии: 1-7 из 7" - это не названия
NOT_TITLE_SEGMENT_REGEX = re.compile(r'^(?:сезон|сезоны|серии|серия|season|seasons|episodes?)\b', re.IGNORECASE)

# пометки в названии, которые мешают поиску: (ТВ-2), (TV), (1 сезон: 1-8 серии из 8)
TITLE_NOISE_REGEX = re.compile(
    r'\s*\((?:(?:TV|ТВ)-?\d*|[^()]*\b(?:сезон\w*|серии|серия|season|episodes?)\b[^()]*)\)', re.IGNORECASE)

# nnmclub: "Эмили в Париже / Emily in Paris (2020) WEB-DLRip [...] (сезон 1, ...)" - год в круглых скобках
YEAR_PAREN_REGEX = re.compile(r'\(((?:19|20)\d{2})\)')

# kinozal: "Дорогой Санта / Dear Santa / 2024 / ПМ / WEB-DL (1080p)" - год отдельной частью
YEAR_SEGMENT_REGEX = re.compile(r'^\s*((?:19|20)\d{2})(?:\s*-\s*(?:(?:19|20)\d{2})?)?\s*$')


@dataclass(frozen=True)
class TorrentRequest:
    """Что удалось понять из сообщения"""
    magnet: Optional[str] = None
    title: Optional[str] = None                 # первое (обычно русское) название
    alternative_title: Optional[str] = None     # обычно английское/оригинальное
    year: Optional[int] = None
    season: Optional[str] = None                # None - фильм
    season_number: Optional[int] = None         # номер, если в раздаче ровно один известный сезон
    titles: List[str] = field(default_factory=list)  # все названия по порядку из сообщения

    def __post_init__(self):
        if not self.titles:
            object.__setattr__(self, 'titles', [t for t in (self.title, self.alternative_title) if t])

    @property
    def is_series(self) -> bool:
        return self.season is not None


def has_cyrillic(text: str) -> bool:
    return bool(re.search(r'[а-яА-ЯёЁ]', text))


def has_latin(text: str) -> bool:
    return bool(re.search(r'[a-zA-Z]', text))


def normalize_title(text: Optional[str]) -> str:
    """Название для сравнения: без регистра и знаков препинания, ё = е, лишние пробелы убраны.
    'The Way, Way Back' и 'The Way Way Back' считаются одинаковыми."""
    if not text:
        return ''
    text = text.casefold().replace('ё', 'е')
    text = re.sub(r'[^\w\s]', ' ', text)
    return ' '.join(text.split())


def find_season(title_string: str) -> Tuple[Optional[str], Optional[int]]:
    """(сезон, номер единственного сезона) из строки заголовка.
    - "3 сезон" -> ("3", 3);
    - "1-9 сезоны" -> ("1", None): несколько сезонов;
    - только признаки серий ([TV], [64 из 64]) -> ("1", None): номер не известен;
    - фильм -> (None, None)."""
    for pattern in SEASON_RANGE_PATTERNS:
        match = pattern.search(title_string)
        if match and int(match.group(1)) != int(match.group(2)):
            return str(int(match.group(1))), None
    for pattern in SEASON_PATTERNS:
        match = pattern.search(title_string)
        if match:
            number = int(match.group(1))
            return str(number), number
    for pattern in EPISODES_PATTERNS:
        if pattern.search(title_string):
            return "1", None
    return None, None


def find_title_line(message_text: str) -> Optional[str]:
    """Строка с названием: первая строка с годом в квадратных скобках,
    иначе строка после заголовка, заканчивающегося на ':'"""
    lines = message_text.splitlines()
    for line in lines:
        if YEAR_REGEX.search(line) and not MAGNET_REGEX.search(line):
            return line.strip()
    for line in lines:
        if _split_by_year_segment(line) and not MAGNET_REGEX.search(line):
            return line.strip()
    for line in lines:
        if YEAR_PAREN_REGEX.search(line) and not MAGNET_REGEX.search(line):
            return line.strip()

    for i, line in enumerate(lines[:-1]):
        if line.rstrip().endswith(':'):
            candidate = lines[i + 1].strip()
            if candidate and not MAGNET_REGEX.search(candidate):
                return candidate
    return None


def split_titles(text_before_year: str) -> List[str]:
    """Разбить строку до года на список названий.
    'Дорога, дорога домой / На заднем сиденье / The Way Way Back (Нат Факсон / Nat Faxon)'
    -> ['Дорога, дорога домой', 'На заднем сиденье', 'The Way Way Back']"""
    # всё после первой '[' - это уже теги раздачи ([TV], [43 из 43] и т.п.)
    text = text_before_year.split('[', 1)[0].strip()
    # последняя группа в скобках - режиссеры, в ней тоже бывает '/', поэтому убираем до разбиения
    text = re.sub(r'\s*\([^()]*\)\s*$', '', text).strip()

    titles = []
    for segment in text.split('/'):
        segment = clean_title(segment)
        if segment and not NOT_TITLE_SEGMENT_REGEX.match(segment):
            titles.append(segment)
    return titles


def clean_title(title: str) -> str:
    """Убрать из названия пометки, которые мешают поиску: (ТВ-2), (1 сезон: 1-8 серии из 8)"""
    return TITLE_NOISE_REGEX.sub('', title).strip()


def _split_by_year_segment(line: str):
    """kinozal: (названия до года, год) или None, если отдельной части с годом нет"""
    segments = line.split(' / ')
    for i, segment in enumerate(segments):
        match = YEAR_SEGMENT_REGEX.match(segment)
        if match and i > 0:
            return segments[:i], int(match.group(1))
    return None


def choose_alternative_title(titles: List[str]) -> Optional[str]:
    """Альтернативное название: последнее латинское (обычно английское/оригинальное),
    если латинских нет - второе по счету."""
    if len(titles) < 2:
        return None
    latin_titles = [t for t in titles[1:] if has_latin(t) and not has_cyrillic(t)]
    return latin_titles[-1] if latin_titles else titles[1]


def parse_message(message_text: Optional[str]) -> TorrentRequest:
    """Получить данные раздачи из текста сообщения"""
    message_text = message_text or ''

    magnet_match = MAGNET_REGEX.search(message_text)
    magnet = magnet_match.group(0) if magnet_match else None

    title_string = find_title_line(message_text)
    if not title_string:
        return TorrentRequest(magnet=magnet)

    year_match = YEAR_REGEX.search(title_string)
    if year_match:
        # rutracker: "Название / Title (Режиссер) [2009, ...]"
        titles = split_titles(title_string[:year_match.start()])
        year = int(year_match.group(1))
    elif _split_by_year_segment(title_string):
        # kinozal: "Название / Title / 2024 / ПМ / WEB-DL (1080p)"
        by_segment = _split_by_year_segment(title_string)
        titles = split_titles(' / '.join(by_segment[0]))
        year = by_segment[1]
    elif YEAR_PAREN_REGEX.search(title_string):
        # nnmclub: "Название / Title (2020) WEB-DLRip [...] (сезон 1, серии 1-10 из 10)"
        paren_match = YEAR_PAREN_REGEX.search(title_string)
        titles = split_titles(title_string[:paren_match.start()])
        year = int(paren_match.group(1))
    else:
        # без года название и сезон определить надежно нельзя: берем всю строку как название
        return TorrentRequest(magnet=magnet, title=title_string)

    season, season_number = find_season(title_string)
    return TorrentRequest(
        magnet=magnet,
        title=titles[0] if titles else None,
        alternative_title=choose_alternative_title(titles),
        year=year,
        season=season,
        season_number=season_number,
        titles=titles,
    )
