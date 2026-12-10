from typing import List, Optional
import re

def correct_forbidden_characters(folder_name):
    """проверяем и убираем в наименование запрещенные символы"""
    forbidden_characters_regex = r'[<>:"/\\|?*\x00-\x1F]'
    sanitized_name = re.sub(forbidden_characters_regex, '_', folder_name)
    # точки и пробелы по краям имени плохо работают в Windows и по SMB
    sanitized_name = sanitized_name.strip(". ")
    return sanitized_name

# magnet ссылка: строгий шаблон, чтобы слово "magnet" в названии не принималось за ссылку
MAGNET_REGEX = re.compile(r'magnet:\?[^\s<>"\'`]+', re.IGNORECASE)

# год: 4 цифры сразу после '[' в диапазоне 1900-2099 (а не, например, [1080p])
YEAR_REGEX = re.compile(r'\[((?:19|20)\d{2})\b')

# признаки сериала, по порядку проверки. Группа 1 - номер сезона, если он есть
SEASON_PATTERNS = [
    re.compile(r'\bS(\d{1,2})(?:E\d{1,3})?\b', re.IGNORECASE),                            # S02, S02E05
    re.compile(r'\b(?:сезоны?|seasons?)\s*:?\s*(\d+)', re.IGNORECASE),                       # Сезон: 1, Season 2
    re.compile(r'\b(\d+)\s*(?:-?й\s+)?(?:сезон|сезона|сезоны)\b', re.IGNORECASE),            # 3 сезон, 1-й сезон
]
# серии без номера сезона: [43 из 43], "Серии: 1-10 из 10" - считаем первым сезоном
EPISODES_PATTERNS = [
    re.compile(r'\[\s*(\d+)\s+из\s+\1\s*(?:\]|,)'),
    re.compile(r'\bсери[ияй]\s*:?\s*\d+(?:\s*-\s*\d+)?\s+из\s+\d+', re.IGNORECASE),
    re.compile(r'\bepisodes?\s*:?\s*\d+(?:\s*-\s*\d+)?\s+(?:of|из)\s+\d+', re.IGNORECASE),
]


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
    for line in message_text.splitlines():
        if YEAR_REGEX.search(line) and not MAGNET_REGEX.search(line):
            return line.strip()

    lines = message_text.splitlines()
    for i, line in enumerate(lines[:-1]):
        if line.rstrip().endswith(':'):
            candidate = lines[i + 1].strip()
            if candidate and not MAGNET_REGEX.search(candidate):
                return candidate
    return None


# Сегменты вида "Сезон: 1", "Серии: 1-7 из 7" - это не названия
NOT_TITLE_SEGMENT_REGEX = re.compile(r'^(?:сезон|сезоны|серии|серия|season|seasons|episodes?)\b', re.IGNORECASE)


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


def split_titles(text_before_year: str) -> List[str]:
    """Разбить строку до года на список названий.
    Пример: 'Дорога, дорога домой / На заднем сиденье / The Way Way Back (Нат Факсон / Nat Faxon)'
    -> ['Дорога, дорога домой', 'На заднем сиденье', 'The Way Way Back']"""
    # всё после первой '[' - это уже теги раздачи ([TV], [43 из 43] и т.п.)
    text = text_before_year.split('[', 1)[0].strip()
    # последняя группа в скобках - режиссеры, в ней тоже бывает '/', поэтому убираем до разбиения
    text = re.sub(r'\s*\([^()]*\)\s*$', '', text).strip()

    titles = []
    for segment in text.split('/'):
        segment = segment.strip()
        if not segment or NOT_TITLE_SEGMENT_REGEX.match(segment):
            continue
        titles.append(segment)
    return titles


def choose_alternative_title(titles: List[str]) -> Optional[str]:
    """Альтернативное название: последнее латинское (обычно английское/оригинальное),
    если латинских нет - второе по счету."""
    if len(titles) < 2:
        return None
    latin_titles = [t for t in titles[1:] if has_latin(t) and not has_cyrillic(t)]
    if latin_titles:
        return latin_titles[-1]
    return titles[1]


class Message_data:
    """класс для работы данными из сообщения"""
    magnet: Optional[str] = None
    title: Optional[str] = None
    alternative_title: Optional[str] = None
    year: Optional[int] = None
    season: Optional[str] = None

    def __init__(self, magnet: Optional[str] = None, title: Optional[str] = None,
                 alternative_title: Optional[str] = None, year: Optional[int] = None,
                 season: Optional[str] = None, titles: Optional[List[str]] = None):
        self.magnet = magnet
        self.title = title
        self.alternative_title = alternative_title
        self.year = year
        self.season = season
        # все найденные названия в порядке из сообщения (русские, английские, оригинальные)
        self.titles = list(titles) if titles else [t for t in (title, alternative_title) if t]

    def __repr__(self): # Для удобного вывода объекта
        return (f"Message_data(title='{self.title}', alt_title='{self.alternative_title}', "
                f"year={self.year}, season='{self.season}', titles={self.titles}, magnet_present={bool(self.magnet)})")


    @classmethod
    def prepare_message_data(cls, message_text: Optional[str]) -> 'Message_data':
        """Получение данных из сообщения и создание нового экземпляра Message_data"""
        message_text = message_text or ''

        magnet_match = MAGNET_REGEX.search(message_text)
        magnet = magnet_match.group(0) if magnet_match else None

        title_string = find_title_line(message_text)
        if not title_string:
            return cls(magnet=magnet)

        year_match = YEAR_REGEX.search(title_string)
        if not year_match:
            # без года название и сезон определить надежно нельзя: берем всю строку как название
            return cls(magnet=magnet, title=title_string)

        titles = split_titles(title_string[:year_match.start()])
        return cls(
            magnet=magnet,
            title=titles[0] if titles else None,
            alternative_title=choose_alternative_title(titles),
            year=int(year_match.group(1)),
            season=find_season(title_string),
            titles=titles,
        )
