"""Разбор пересланного сообщения с описанием раздачи"""
import re
from dataclasses import dataclass, field
from typing import List, Optional

# magnet ссылка: строгий префикс, чтобы слово "magnet" в названии не принималось за ссылку
MAGNET_REGEX = re.compile(r'magnet:\?[^\s<>"\'`]+', re.IGNORECASE)

# год: 4 цифры сразу после '[' в диапазоне 1900-2099 (а не, например, [1080p])
YEAR_REGEX = re.compile(r'\[((?:19|20)\d{2})\b')

# признаки сериала, по порядку проверки. Группа 1 - номер сезона
SEASON_PATTERNS = [
    re.compile(r'\bS(\d{1,2})(?:E\d{1,3})?\b', re.IGNORECASE),                       # S02, S02E05
    re.compile(r'\b(?:сезоны?|seasons?)\s*:?\s*(\d+)', re.IGNORECASE),                  # Сезон: 1, Season 2
    re.compile(r'\b(\d+)\s*(?:-?й\s+)?(?:сезон|сезона|сезоны)\b', re.IGNORECASE),       # 3 сезон, 1-й сезон
]
# серии без номера сезона: [43 из 43], "Серии: 1-10 из 10" - считаем первым сезоном
EPISODES_PATTERNS = [
    re.compile(r'\[\s*(\d+)\s+из\s+\1\s*(?:\]|,)'),
    re.compile(r'\bсери[ияй]\s*:?\s*\d+(?:\s*-\s*\d+)?\s+из\s+\d+', re.IGNORECASE),
    re.compile(r'\bepisodes?\s*:?\s*\d+(?:\s*-\s*\d+)?\s+(?:of|из)\s+\d+', re.IGNORECASE),
]

# сегменты вида "Сезон: 1", "Серии: 1-7 из 7" - это не названия
NOT_TITLE_SEGMENT_REGEX = re.compile(r'^(?:сезон|сезоны|серии|серия|season|seasons|episodes?)\b', re.IGNORECASE)


@dataclass(frozen=True)
class TorrentRequest:
    """Что удалось понять из сообщения"""
    magnet: Optional[str] = None
    title: Optional[str] = None                 # первое (обычно русское) название
    alternative_title: Optional[str] = None     # обычно английское/оригинальное
    year: Optional[int] = None
    season: Optional[str] = None                # None - фильм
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


def find_season(title_string: str) -> Optional[str]:
    """Номер сезона из строки заголовка; "1", если есть только признаки серий; None для фильма"""
    for pattern in SEASON_PATTERNS:
        match = pattern.search(title_string)
        if match:
            return str(int(match.group(1)))
    for pattern in EPISODES_PATTERNS:
        if pattern.search(title_string):
            return "1"
    return None


def find_title_line(message_text: str) -> Optional[str]:
    """Строка с названием: первая строка с годом в квадратных скобках,
    иначе строка после заголовка, заканчивающегося на ':'"""
    lines = message_text.splitlines()
    for line in lines:
        if YEAR_REGEX.search(line) and not MAGNET_REGEX.search(line):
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
        segment = segment.strip()
        if segment and not NOT_TITLE_SEGMENT_REGEX.match(segment):
            titles.append(segment)
    return titles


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
    if not year_match:
        # без года название и сезон определить надежно нельзя: берем всю строку как название
        return TorrentRequest(magnet=magnet, title=title_string)

    titles = split_titles(title_string[:year_match.start()])
    return TorrentRequest(
        magnet=magnet,
        title=titles[0] if titles else None,
        alternative_title=choose_alternative_title(titles),
        year=int(year_match.group(1)),
        season=find_season(title_string),
        titles=titles,
    )
