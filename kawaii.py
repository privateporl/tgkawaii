"""Кавайный фильтр текста (русский + английский). Только стандартная библиотека.

Уровень кавайности задается переменной KAWAII_LEVEL в .env:
  1 - мило, 2 - очень мило, 3 - максимум, 4 - ультра (по умолчанию).
"""
import os
import random
import re

DEFAULT_LEVEL = 4

LEVELS = {
    1: dict(stutter_first=0.9, stutter_start=0.4, stutter_other=0.12, kaomoji=0.7, extra_kaomoji=0.0,
            nya_end=0.35, tilde=0.6, elongate=0.0, mid_tilde=0.0, mid_nya=0.0, action=0.0,
            opener=0.0, lisp_ru=False, hearts=0.0),
    2: dict(stutter_first=1.0, stutter_start=0.6, stutter_other=0.2, kaomoji=0.9, extra_kaomoji=0.25,
            nya_end=0.6, tilde=0.8, elongate=0.2, mid_tilde=0.1, mid_nya=0.05, action=0.15,
            opener=0.2, lisp_ru=True, hearts=0.15),
    3: dict(stutter_first=1.0, stutter_start=0.85, stutter_other=0.35, kaomoji=1.0, extra_kaomoji=0.6,
            nya_end=0.9, tilde=1.0, elongate=0.4, mid_tilde=0.25, mid_nya=0.12, action=0.35,
            opener=0.4, lisp_ru=True, hearts=0.3),
    # ультра: почти каждое слово заикается/тянется, смайлики и действия сыплются отовсюду
    4: dict(stutter_first=1.0, stutter_start=1.0, stutter_other=0.6, kaomoji=1.0, extra_kaomoji=0.9,
            max_kaomoji=3, nya_end=1.0, tilde=1.0, elongate=0.7, mid_tilde=0.45, mid_nya=0.25,
            action=0.8, opener=0.8, lisp_ru=True, hearts=0.7, sparkle=0.3, stutter_n=(2, 3, 3)),
}

SPARKLES = ["✨", "💕", "🎀", "🌸", "💖", "🥺", "👉👈", "🐾", "⭐", "💗", "🍓", "🌷"]

KAOMOJI = [
    "(≧◡≦)", "(◕‿◕✿)", "(｡♥‿♥｡)", "(๑>ᴗ<๑)", "(*^‿^*)", "ヾ(＾∇＾)",
    "(´｡• ᵕ •｡`)", "✧(≧▽≦)✧", "(´,,•ω•,,)♡", "(⁄ ⁄>⁄ ▽ ⁄<⁄ ⁄)", "(＾• ω •＾)",
    "(づ｡◕‿‿◕｡)づ", "૮ ˶ᵔ ᵕ ᵔ˶ ა", "♡", "uwu", ">w<", "owo",
]

OPENERS_RU = ["ня~", "ой~", "ам~", "мяу~", "уву~", "ня-ня~", "хихи~", "ой-ой~", "ууу~"]
OPENERS_EN = ["nya~", "oh~", "hehe~", "mew~", "uwu~", "nya nya~", "ehehe~", "ahh~"]

ACTIONS_RU = ["*мурлычет*", "*краснеет*", "*обнимает*", "*тыкает пальчиком*", "*виляет хвостиком*",
              "*прячется под одеялком*", "*утыкается носиком в тебя*", "*катается по полу*",
              "*трётся об ножку*", "*прикрывает личико ладошками*", "*делает глазки*",
              "*дрожит от счастья*", "*машет лапками*"]
ACTIONS_EN = ["*purrs*", "*blushes*", "*hugs you*", "*wiggles tail*", "*pokes you*",
              "*hides behind blanket*", "*nuzzles you*", "*rolls on the floor*", "*makes puppy eyes*"]

DIMINUTIVES_RU = {
    "привет": "приветик", "пока": "покаа", "спасибо": "спасибочки", "пожалуйста": "пожалуйсточка",
    "да": "дааа", "нет": "нетик", "ладно": "ладненько", "хорошо": "хорошоо", "ок": "окии",
    "сейчас": "сейчасик", "дела": "делишки", "дом": "домик", "кот": "котик", "кошка": "кошечка",
    "друг": "дружочек", "люблю": "люблюшки", "спать": "спатки", "кушать": "кушатки",
    "ну": "нуу", "мама": "мамочка", "папа": "папочка", "еда": "едочка", "чай": "чаёк",
    "кофе": "кофеёк", "солнце": "солнышко", "сладкий": "сладенький", "лол": "лоол",
}

DIMINUTIVES_EN = {
    "hello": "hewwo", "hi": "hii", "thanks": "thankies", "yes": "yesh", "no": "nu",
    "please": "pwease", "ok": "okie", "okay": "okie", "love": "wuv", "cute": "kawaii",
    "friend": "fwiend", "good": "gud",
}

# Русский «детский лепет»: р -> л, ж -> з, ш/щ -> с
_TABLE_RU = str.maketrans({"р": "л", "Р": "Л", "ж": "з", "Ж": "З", "ш": "с", "Ш": "С", "щ": "с", "Щ": "С"})
_TABLE_EN = str.maketrans({"r": "w", "l": "w", "R": "W", "L": "W"})

_SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+")
_TOKEN_SPLIT = re.compile(r"(\s+)")
_WORD = re.compile(r"^([^\w]*)([\w'’\-]*?)([^\w]*)$", re.S)
_END = re.compile(r"^(.*?)([.!?…]*)$", re.S)


def _cfg() -> dict:
    try:
        level = int(os.getenv("KAWAII_LEVEL", DEFAULT_LEVEL))
    except ValueError:
        level = DEFAULT_LEVEL
    return LEVELS[min(max(level, 1), max(LEVELS))]


def _is_russian(text: str) -> bool:
    cyr = len(re.findall(r"[а-яёА-ЯЁ]", text))
    lat = len(re.findall(r"[a-zA-Z]", text))
    return cyr >= lat


def _is_protected(token: str) -> bool:
    """Ссылки, @упоминания, #хэштеги, команды, числа и :шорткоды: не трогаем."""
    t = token.lower()
    if any(s in t for s in ("://", "www.", "@", "#", "/")):
        return True
    if re.search(r"\d", t):
        return True
    return bool(re.fullmatch(r":\w+:", t))


def _elongate(word: str, ru: bool) -> str:
    """Растягиваем последнюю гласную: привет -> приветиии."""
    vowels = "аеёиоуыэюяАЕЁИОУЫЭЮЯ" if ru else "aeiouyAEIOUY"
    idx = max((i for i, ch in enumerate(word) if ch in vowels), default=-1)
    if idx < 0:
        return word
    return word[:idx] + word[idx] * random.choice((2, 3, 4)) + word[idx + 1:]


def _transform_word(core: str, ru: bool, stutter_prob: float, c: dict) -> str:
    low = core.lower()
    table = DIMINUTIVES_RU if ru else DIMINUTIVES_EN
    allcaps = core.isupper() and len(core) > 1

    if low in table:
        new = table[low]
        if allcaps:
            new = new.upper()
        elif core[0].isupper():
            new = new[0].upper() + new[1:]
        core = new

    if not allcaps:
        if ru:
            if c["lisp_ru"]:
                core = core.translate(_TABLE_RU)
        else:
            core = core.translate(_TABLE_EN)
        if len(core) >= 3 and random.random() < c["elongate"]:
            core = _elongate(core, ru)

    first = core[0]
    if first.isalpha() and len(core) >= 2 and not allcaps and random.random() < stutter_prob:
        n = random.choice(c.get("stutter_n", (1, 2, 2)))
        if first.isupper():
            core = first + "-" + (first.lower() + "-") * (n - 1) + first.lower() + core[1:]
        else:
            core = (first + "-") * n + core
    return core


def _token(token: str, ru: bool, stutter_prob: float, c: dict):
    """Возвращает новый токен или None, если слово трогать не надо."""
    if _is_protected(token):
        return None
    m = _WORD.match(token)
    if not m:
        return None
    pre, core, post = m.groups()
    if not core or not any(ch.isalpha() for ch in core):
        return None
    word = _transform_word(core, ru, stutter_prob, c)
    r = random.random()
    if r < c["mid_nya"]:
        word += " ня~" if ru else " nya~"
    elif r < c["mid_nya"] + c["mid_tilde"]:
        word += "~"
    if random.random() < c.get("sparkle", 0):
        word += " " + random.choice(SPARKLES)
    return pre + word + post


def _decorate_end(body: str, end: str, c: dict) -> str:
    ends_with_word = body[-1:].isalnum()
    if end == "":
        return "~" if ends_with_word and random.random() < c["tilde"] else ""
    if end == ".":
        return "~" if random.random() < c["tilde"] else "."
    if end.startswith("!"):
        return end + ("~" if random.random() < c["tilde"] * 0.8 else "")
    if end.startswith("?"):
        return end + ("~" if random.random() < c["tilde"] * 0.6 else "")
    return end  # «...», «…» и прочее оставляем


def _sentence(sent: str, ru: bool, first_prob: float, is_final: bool, c: dict) -> str:
    m = _END.match(sent)
    body, end = m.group(1), m.group(2)
    if not body.strip():
        return sent

    tokens = _TOKEN_SPLIT.split(body)
    first_word = True
    for k, tok in enumerate(tokens):
        if not tok or tok.isspace():
            continue
        prob = first_prob if first_word else c["stutter_other"]
        new = _token(tok, ru, prob, c)
        if new is not None:
            tokens[k] = new
            first_word = False
    body = "".join(tokens)

    end = _decorate_end(body, end, c)
    if is_final:
        if random.random() < c["nya_end"]:
            end += " ня~" if ru else " nya~"
        n = 0
        if random.random() < c["kaomoji"]:
            n = random.randint(2, c.get("max_kaomoji", 2)) if random.random() < c["extra_kaomoji"] else 1
        for _ in range(n):
            end += " " + random.choice(KAOMOJI)
        if random.random() < c["action"]:
            end += " " + random.choice(ACTIONS_RU if ru else ACTIONS_EN)
        if random.random() < c["hearts"]:
            end += " " + "♡" * random.choice((1, 2, 3))
    return body + end


def kawaiify(text: str) -> str:
    if not any(ch.isalpha() for ch in text):
        return text

    c = _cfg()
    ru = _is_russian(text)
    lines = text.split("\n")
    last_idx = max(i for i, line in enumerate(lines) if line.strip())

    out_lines = []
    first_done = False
    for i, line in enumerate(lines):
        if not line.strip():
            out_lines.append(line)
            continue
        sentences = _SENT_SPLIT.split(line.strip())
        res = []
        for j, sent in enumerate(sentences):
            first_prob = c["stutter_start"] if first_done else c["stutter_first"]
            first_done = True
            is_final = i == last_idx and j == len(sentences) - 1
            res.append(_sentence(sent, ru, first_prob, is_final, c))
        out_lines.append(" ".join(res))

    if random.random() < c["opener"]:
        opener = random.choice(OPENERS_RU if ru else OPENERS_EN)
        for k, line in enumerate(out_lines):
            if line.strip():
                out_lines[k] = opener + " " + line
                break
    return "\n".join(out_lines)


if __name__ == "__main__":
    samples = ["привет", "Привет, как дела?", "Я иду домой. Позже напишу!", "hello, how are you?",
               "смотри https://example.com вот", "хорошо, давай завтра в 5"]
    for level in (3, 4):
        os.environ["KAWAII_LEVEL"] = str(level)
        print(f"--- уровень {level} ---")
        for s in samples:
            print(s, "->", kawaiify(s))
