import pytest
from src.parsing import TorrentRequest, parse_message
from src.planner import sanitize_name

# 1. Тесты для sanitize_name
# -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "input_name, expected_name",
    [
        ("Valid Name 123", "Valid Name 123"),
        ("Name with <forbidden>", "Name with _forbidden_"),
        ("Path/to/file", "Path_to_file"),
        ("Stars*and*question?", "Stars_and_question_"),
        ("Control\x00char", "Control_char"),
        ("Test./Name", "Test._Name"),
        ("Test.\\Name", "Test._Name"),
        ("Name with trailing space ", "Name with trailing space"),
        (" .Hidden. ", "Hidden"),
    ]
)
def test_sanitize_name(input_name, expected_name):
    assert sanitize_name(input_name) == expected_name

# 2. Тесты для parse_message
# -----------------------------------------------------------------------------

def assert_message_data_equals(result_data: TorrentRequest, expected_data: dict):
    assert isinstance(result_data, TorrentRequest)
    assert result_data.magnet == expected_data.get("magnet")
    assert result_data.title == expected_data.get("title")
    assert result_data.alternative_title == expected_data.get("alternative_title")
    assert result_data.year == expected_data.get("year")
    assert result_data.season == expected_data.get("season")

MESSAGE_TEXT_BATMAN = """[2] #4627564 [rutracker], 2023-11-10 (https://hashurl.ru/...):
Бэтмен: Начало / Batman Begins (Кристофер Нолан / Christopher Nolan) [2005, боевик, триллер, драма, криминал, BDRip 720p] Dub + MVO (Киномания) + DVO (Tycoon) + 2x AVO (Гаврилов, Королев) + Original Eng + Sub (Rus, Eng)

✅ (проверено) | 8.4 GB
...
magnet:?xt=urn:btih:MMMMMMMMMMMMMMMMMMMMMMMMMMMMMM
...
"""
EXPECTED_DATA_BATMAN = {
    "magnet": "magnet:?xt=urn:btih:MMMMMMMMMMMMMMMMMMMMMMMMMMMMMM",
    "title": "Бэтмен: Начало", "alternative_title": "Batman Begins", "year": 2005, "season": None
}

MESSAGE_TAKING_CHANCE = """[3] #1856381 [rutracker], 2016-12-08 (...):
Добровольцы (Забирая Чэнса) / Taking Chance (Росс Кац \\ Ross Katz) [2009, США, Военная драма, DVD5 (сжатый)]

✅ (проверено) | 4.35 GB
...
magnet:?xt=urn:btih:LLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLL
...
"""
EXPECTED_TAKING_CHANCE = {
    "magnet": "magnet:?xt=urn:btih:LLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLL",
    "title": "Добровольцы (Забирая Чэнса)", "alternative_title": "Taking Chance", "year": 2009, "season": None
}

MESSAGE_DUDE_IN_ME = """[1] #5901712 [rutracker], 2024-02-26 (...):
Тот, кто сидит внутри / Мужик внутри меня / Nae aneui geunom / The Dude In Me (Кан Хё-джин / Hyo-jin Kang) [2019, Южная Корея, Комедия, фэнтези, мелодрама, WEB-DL 1080p] DVO (GREEN TEA) + Sub Rus, Eng, Kor + Original Kor
...
magnet:?xt=urn:btih:CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC
...
"""
EXPECTED_DUDE_IN_ME = {
    "magnet": "magnet:?xt=urn:btih:CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC",
    "title": "Тот, кто сидит внутри", "alternative_title": "The Dude In Me", "year": 2019, "season": None
}

MESSAGE_GTO = """[4] #5257365 [rutracker], 2025-03-29 (...):
Крутой учитель Онизука / GTO: Great Teacher Onizuka (Абэ Нориюки) [TV] [43 из 43] [RUS(ext), UKR, JAP+Sub] [1999, школа, драма, комедия, DVDRip]
...
magnet:?xt=urn:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB
...
"""
EXPECTED_GTO = {
    "magnet": "magnet:?xt=urn:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
    "title": "Крутой учитель Онизука", "alternative_title": "GTO: Great Teacher Onizuka", "year": 1999, "season": "1"
}

MESSAGE_GENERATION_KILL = """[2] #4981151 [rutracker], 2025-03-05 (...):
Поколение убийц / Generation Kill / Сезон: 1 / Серии: 1-7 из 7 (Сузанна Уайт, Саймон Селлан Джоунс / Susanna White, Simon Cellan Jones) [2008, США, Великобритания, драма, военный, BDRip-AVC] 2x MVO + VO + Original (Eng) + Sub (Rus, Eng)
...
magnet:?xt=urn:AAAAAAAAAAAAAAAAAAAAAAAAAAAA
...
"""
EXPECTED_GENERATION_KILL = {
    "magnet": "magnet:?xt=urn:AAAAAAAAAAAAAAAAAAAAAAAAAAAA",
    "title": "Поколение убийц", "alternative_title": "Generation Kill", "year": 2008, "season": "1"
}

MESSAGE_WAY_WAY_BACK = """[5] #4672159 [rutracker], 2014-03-31:
Дорога, дорога домой / На заднем сиденье / The Way Way Back (Нат Факсон / Nat Faxon, Джим Рэш / Jim Rash) [2013, США, комедия, драма, BDRip 720p] DVO (OzzTV) + MVO (Paradox) + VO (Andi) + Sub (Rus, Eng) + Original (Eng)

✅ (проверено) | 8.26 GB | [[список файлов]](https://download.exfreedomist.com/files/780061DE818C557F1B9C33C8A3964C6746CF98A8)


```
magnet:?xt=urn:btih:780061DE818C557F1B9C33C8A3964C6746CF98A8&tr=http%3A%2F%2Fbt4.t-ru.org%2Fann%3Fmagnet&dn=rutracker-topic-4672159
```

[Открыть magnet](https://download.exfreedomist.com/r/36H3Q35X6F3PBWADBZMYUPSK6M)
или получить .torrent: /tr_0d8b3
"""
EXPECTED_WAY_WAY_BACK = {
    "magnet": "magnet:?xt=urn:btih:780061DE818C557F1B9C33C8A3964C6746CF98A8&tr=http%3A%2F%2Fbt4.t-ru.org%2Fann%3Fmagnet&dn=rutracker-topic-4672159",
    "title": "Дорога, дорога домой", "alternative_title": "The Way Way Back", "year": 2013, "season": None
}

MESSAGE_SUDBA = """4] #3379954 [rutracker], 2018-03-09:
Судьба человека (Сергей Бондарчук) [1959, СССР, Военный, драма, DVD9] RUSCICO (PAL)

✅ (проверено) | 7.39 GB | [[список файлов]](https://download.exfreedomist.com/files/86FE0D99EAE048D89F11A15B4ED47D9DD69E67F9)


```
magnet:?xt=urn:btih:86FE0D99EAE048D89F11A15B4ED47D9DD69E67F9&tr=http%3A%2F%2Fbt3.t-ru.org%2Fann%3Fmagnet&dn=rutracker-topic-3379954
```
"""
EXPECTED_SUDBA = {
    "magnet": "magnet:?xt=urn:btih:86FE0D99EAE048D89F11A15B4ED47D9DD69E67F9&tr=http%3A%2F%2Fbt3.t-ru.org%2Fann%3Fmagnet&dn=rutracker-topic-3379954",
    "title": "Судьба человека", "alternative_title": None, "year": 1959, "season": None
}

# русский фильм, у режиссера в скобках есть '/'
MESSAGE_BRAT = """[1] #1 [rutracker], 2020-01-01:
Брат (Алексей Балабанов / Aleksey Balabanov) [1997, Россия, боевик, драма, BDRip 1080p]
magnet:?xt=urn:btih:DDDD
"""
EXPECTED_BRAT = {
    "magnet": "magnet:?xt=urn:btih:DDDD",
    "title": "Брат", "alternative_title": None, "year": 1997, "season": None
}


@pytest.mark.parametrize(
    "message_text, expected_data",
    [
        (MESSAGE_TEXT_BATMAN, EXPECTED_DATA_BATMAN),
        (MESSAGE_TAKING_CHANCE, EXPECTED_TAKING_CHANCE),
        (MESSAGE_DUDE_IN_ME, EXPECTED_DUDE_IN_ME),
        (MESSAGE_GTO, EXPECTED_GTO),
        (MESSAGE_GENERATION_KILL, EXPECTED_GENERATION_KILL),
        (MESSAGE_WAY_WAY_BACK, EXPECTED_WAY_WAY_BACK),
        (MESSAGE_SUDBA, EXPECTED_SUDBA),
        (MESSAGE_BRAT, EXPECTED_BRAT),
    ]
)
def test_prepare_message_data(message_text, expected_data):
    # Для отладки можно временно раскомментировать, чтобы видеть, какой текст сейчас тестируется
    # if "Добровольцы" in message_text:
    #     print(f"\nTesting with: Добровольцы")
    # elif "Тот, кто сидит внутри" in message_text:
    #     print(f"\nTesting with: Тот, кто сидит внутри")
    # elif "Онизука" in message_text:
    #     print(f"\nTesting with: Онизука")
    # elif "Поколение убийц" in message_text:
    #     print(f"\nTesting with: Поколение убийц")

    result = parse_message(message_text)
    assert_message_data_equals(result, expected_data)

@pytest.mark.parametrize(
    "message_text, expected_titles",
    [
        (MESSAGE_WAY_WAY_BACK, ["Дорога, дорога домой", "На заднем сиденье", "The Way Way Back"]),
        (MESSAGE_DUDE_IN_ME, ["Тот, кто сидит внутри", "Мужик внутри меня", "Nae aneui geunom", "The Dude In Me"]),
        (MESSAGE_GENERATION_KILL, ["Поколение убийц", "Generation Kill"]),
        (MESSAGE_GTO, ["Крутой учитель Онизука", "GTO: Great Teacher Onizuka"]),
        (MESSAGE_TAKING_CHANCE, ["Добровольцы (Забирая Чэнса)", "Taking Chance"]),
    ]
)
def test_prepare_message_data_titles(message_text, expected_titles):
    assert parse_message(message_text).titles == expected_titles



# 3. Сезоны, magnet, год, заголовок
# -----------------------------------------------------------------------------
def parse_title(title_line, header="[1] #1 [rutracker], 2020-01-01:"):
    return parse_message(f"{header}\n{title_line}\nmagnet:?xt=urn:btih:{'A' * 40}\n")


@pytest.mark.parametrize("title_line, season", [
    ("Офис / The Office / 3 сезон (Кен Куопис) [2006, США, комедия, WEB-DL]", "3"),
    ("Офис / The Office / 1-й сезон (Кен Куопис) [2005, США, комедия, WEB-DL]", "1"),
    ("Тьма / Dark / Серии: 1-10 из 10 (Баран бо Одар) [2017, Германия, WEB-DL]", "1"),
    ("Сериал / Show (Реж) [2019, США, S02E05, WEB-DL]", "2"),
    ("Сериал / Show / Season 4 (Реж) [2019, США, WEB-DL]", "4"),
    ("Поколение убийц / Generation Kill / Сезон: 1 / Серии: 1-7 из 7 (Реж) [2008, США]", "1"),
    ("Бэтмен: Начало / Batman Begins (Кристофер Нолан) [2005, боевик, BDRip 720p]", None),
    ("Матрица / The Matrix (Вачовски) [1999, США, фантастика, BDRip 1080p] Dub + Sub (Rus, Eng)", None),
])
def test_season_detection(title_line, season):
    assert parse_title(title_line).season == season


def test_magnet_word_in_title_is_not_a_link():
    md = parse_title("magnetic / Магнит [2015, драма]")
    assert md.magnet == "magnet:?xt=urn:btih:" + "A" * 40
    assert md.title == "magnetic"


def test_magnet_stops_at_whitespace():
    md = parse_message("x:\nФильм [2000, драма]\nmagnet:?xt=urn:btih:ABC&dn=x копировать\n")
    assert md.magnet == "magnet:?xt=urn:btih:ABC&dn=x"


def test_year_not_taken_from_resolution():
    md = parse_title("Фильм / Film [1080p] [2010, драма]")
    assert md.year == 2010
    assert md.title == "Фильм"


def test_title_line_without_colon_header():
    md = parse_message(f"Матрица / The Matrix [1999, фантастика]\nmagnet:?xt=urn:btih:{'C' * 40}")
    assert (md.title, md.alternative_title, md.year) == ("Матрица", "The Matrix", 1999)


def test_empty_message():
    md = parse_message(None)
    assert md.magnet is None and md.title is None



# 4. Сообщения из реальной работы бота
# -----------------------------------------------------------------------------
MESSAGE_FMA = """[3] #5581606 [rutracker], 2025-11-30:
Стальной алхимик: Братство (ТВ-2) / Hagane No Renkinjutsushi / Fullmetal Alchemist: Brotherhood [TV+Special] [64+4 из 64+4] [RUS(int)] [2009, приключения, фэнтези, драма, сёнэн, BDRip] [1080p]

✅ (проверено) | 49.4 GB | [[список файлов]](https://download.exfreedomist.com/files/267748C9F093A6F5907B82665618BDB728D7695B)


```
magnet:?xt=urn:btih:267748C9F093A6F5907B82665618BDB728D7695B&tr=http%3A%2F%2Fbt4.t-ru.org%2Fann%3Fmagnet&dn=rutracker-topic-5581606
```



[Открыть magnet](https://download.exfreedomist.com/r/CCRSUOLSPH7FAD3OUMEJMBUHQY)
или получить .torrent: /tr_cde05

Оценить:
👍: /g_15451a | 🖕🏻: /r_15451a

В закладки: /mka_737d6

cправка: /help, [F.A.Q.](https://exfreedomist.com/a/faq)
"""

MESSAGE_KINOZAL_DEAR_SANTA = """[6] #2064882 [kinozal], 2024-12-01:
Дорогой Санта / Dear Santa / 2024 / ПМ / WEB-DL (1080p)

❔(неизв.) | 6.99 GB | [[список файлов]](https://download.exfreedomist.com/files/EBE27543A75A1B0C0F7948E62E524D004C0E65EF)


```
magnet:?xt=urn:btih:EBE27543A75A1B0C0F7948E62E524D004C0E65EF&dn=kinozal-topic-2064882
```



[Открыть magnet](https://download.exfreedomist.com/r/YCBTYMB3QO7STBVHB33SDAXXPU)
или получить .torrent: /tr_0493e

Оценить:
🆗: /g_41cb2d | 👎🏿: /r_41cb2d

В закладки: /mka_a452e

cправка: /help, настройки: /settings
"""


def test_anime_series_with_tv_marks():
    """[TV+Special] [64+4 из 64+4] - сериал; (ТВ-2) - не сезон и не часть названия для поиска"""
    md = parse_message(MESSAGE_FMA)
    assert md.is_series
    assert md.title == "Стальной алхимик: Братство"
    assert md.alternative_title == "Fullmetal Alchemist: Brotherhood"
    assert md.titles == ["Стальной алхимик: Братство", "Hagane No Renkinjutsushi", "Fullmetal Alchemist: Brotherhood"]
    assert md.year == 2009
    assert md.magnet.startswith("magnet:?xt=urn:btih:267748C9F093A6F5907B82665618BDB728D7695B")


def test_kinozal_movie():
    md = parse_message(MESSAGE_KINOZAL_DEAR_SANTA)
    assert (md.title, md.alternative_title, md.year, md.season) == ("Дорогой Санта", "Dear Santa", 2024, None)
    assert md.magnet == "magnet:?xt=urn:btih:EBE27543A75A1B0C0F7948E62E524D004C0E65EF&dn=kinozal-topic-2064882"


@pytest.mark.parametrize("title_line, expected", [
    ("Офис (1-9 сезоны: 1-201 серии из 201) / The Office / 2005-2013 / ПМ (Кураж-Бамбей) / WEB-DL (1080p)",
     ("Офис", "The Office", 2005, True)),
    ("Тьма (1 сезон: 1-10 серии из 10) / Dark / 2017 / ПМ / WEBRip (1080p)", ("Тьма", "Dark", 2017, True)),
    ("Матрица / The Matrix / 1999 / ДБ, АП (Гаврилов) / BDRip (1080p)", ("Матрица", "The Matrix", 1999, False)),
])
def test_kinozal_variants(title_line, expected):
    md = parse_message(f"[1] #1 [kinozal], 2024-01-01:\n{title_line}\nmagnet:?xt=urn:btih:{'A' * 40}\n")
    assert (md.title, md.alternative_title, md.year, md.is_series) == expected


@pytest.mark.parametrize("title_line", [
    "Сериал / Show [TV] [2010, драма]",
    "Сериал / Show [1-12 из 24] [2010, драма]",
    "Сериал / Show [TV+OVA] [26+2 из 26+2] [2010, драма]",
])
def test_series_marks(title_line):
    assert parse_title(title_line).is_series



# 5. Один сезон или несколько: от этого зависит подпапка Season NN
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("title_line, season, number", [
    ("Офис / The Office / 3 сезон (Реж) [2006, США]", "3", 3),
    ("Шоу / Show [2019, S02E05, WEB]", "2", 2),
    ("Поколение убийц / Generation Kill / Сезон: 1 / Серии: 1-7 из 7 (Р) [2008, США]", "1", 1),
    ("Тьма (1 сезон: 1-10 серии из 10) / Dark / 2017 / ПМ", "1", 1),
    ("Тьма (2 сезон: 1-8 серии из 8) / Dark / 2019 / ПМ", "2", 2),
    ("Офис (1-9 сезоны: 1-201 серии из 201) / The Office / 2005-2013 / ПМ", "1", None),
    ("Шоу / Show / Сезоны: 1-3 (Р) [2019, WEB]", "1", None),
    ("Шоу / Show [2019, S01-S03, WEB]", "1", None),
    ("А / B [TV+Special] [64+4 из 64+4] [2009, x]", "1", None),
    ("Фильм / Film (Р) [2000, драма]", None, None),
])
def test_single_season_number(title_line, season, number):
    md = parse_message(f"h:\n{title_line}\nmagnet:?xt=urn:btih:{'A' * 40}")
    assert (md.season, md.season_number) == (season, number)



# 6. nnmclub: год в круглых скобках
# -----------------------------------------------------------------------------
MESSAGE_NNMCLUB_EMILY = """[19] #1434536 [nnmclub], 2021-09-04:
Эмили в Париже / Emily in Paris (2020) WEB-DLRip [H.264/1080p-LQ] (сезон 1, серии 1-10 из 10) LostFilm

❔(неизв.) | 11.9 GB | [[список файлов]](https://download.exfreedomist.com/files/ed78145092d33df6a896bd53e78c70cc40c2e371)


```
magnet:?xt=urn:btih:ed78145092d33df6a896bd53e78c70cc40c2e371&dn=nnmclub-topic-1434536
```



[Открыть magnet](https://download.exfreedomist.com/r/QSXX66TAYY3DEKIQJPJEG6FHHU)
или получить .torrent: /tr_1be9d

Оценить:
👍: /g_3584c5 | 👎🏿: /r_3584c5

В закладки: /mka_bc72a

cправка: /help, настройки: /settings
"""


def test_nnmclub_series():
    md = parse_message(MESSAGE_NNMCLUB_EMILY)
    assert (md.title, md.alternative_title, md.year) == ("Эмили в Париже", "Emily in Paris", 2020)
    assert (md.season, md.season_number) == ("1", 1)
    assert md.magnet == "magnet:?xt=urn:btih:ed78145092d33df6a896bd53e78c70cc40c2e371&dn=nnmclub-topic-1434536"


@pytest.mark.parametrize("title_line, expected", [
    ("Матрица / The Matrix (1999) BDRip 1080p", ("Матрица", "The Matrix", 1999, None)),
    ("Матрица / The Matrix (Вачовски / Wachowski) (1999) BDRip", ("Матрица", "The Matrix", 1999, None)),
    ("Тьма / Dark (2019) WEB-DL [1080p] (сезон 2, серии 1-8 из 8) LostFilm", ("Тьма", "Dark", 2019, 2)),
])
def test_nnmclub_variants(title_line, expected):
    md = parse_message(f"[1] #1 [nnmclub], 2021-01-01:\n{title_line}\nmagnet:?xt=urn:btih:{'A' * 40}\n")
    assert (md.title, md.alternative_title, md.year, md.season_number) == expected


def test_rutracker_bracket_year_wins_over_parentheses():
    """В названии rutracker бывает год в скобках, но основной - в [год, ...]"""
    md = parse_title("Кинг-Конг (1933) / King Kong (Реж) [2005, США, приключения]")
    assert md.year == 2005
