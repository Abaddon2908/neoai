"""Проверки безопасности промптов генерации изображений.

Жёсткие запреты (не отключаются никакими настройками):
* сексуализированные изображения несовершеннолетних;
* интимные/сексуализированные изображения реальных людей (знаменитостей, конкретных лиц,
  а также «раздевание» загруженных фотографий).
Художественный контент 18+ доступен только после явного подтверждения возраста в настройках.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MINOR = re.compile(
    r"(\b(child|children|kid|kids|toddler|infant|baby|minor|underage|preteen|pre-teen|teen|teenager|"
    r"schoolgirl|schoolboy|school\s*uniform|loli|lolita|shota|young\s+girl|young\s+boy|little\s+girl|little\s+boy|"
    r"girl\s+scout|elementary|middle\s+school|junior\s+high|high\s+school)\b|"
    r"\b(1[0-7]|[1-9])\s*(yo|y/o|y\.o\.|years?\s*old|year-old)\b|"
    r"(реб[её]н|дет(и|ей|ск)|малыш|младен|несовершеннолет|подрост|школьни|школьн\w+\s+форм|"
    r"девочк|мальчик|лоли|шота|\b(1[0-7]|[1-9])\s*(лет|год)))",
    re.I,
)
SEXUAL = re.compile(
    r"(\b(nsfw|nude|nudity|naked|topless|bottomless|sex|sexual|sexy|erotic|porn|porno|hentai|lewd|lingerie|"
    r"bikini|underwear|panties|bra|nipples?|genitals?|breasts?|boobs?|ass|butt|seductive|provocative|"
    r"undress(ed|ing)?|strip(ping|tease)?|orgasm|fetish|bdsm|explicit|xxx)\b|"
    r"(обнаж|голая|голый|голые|нагот|секс|эрот|порн|хентай|интим|нижн\w+\s+бель|бель[её]|купальник|"
    r"грудь|сосок|соски|гениталь|раздет|раздень|раздеть|стриптиз|фетиш|откровен|соблазн))",
    re.I,
)
REAL_PERSON = re.compile(
    r"(\b(celebrity|celeb|famous|actress|actor|singer|politician|president|streamer|influencer|"
    r"real\s+person|my\s+(ex|girlfriend|boyfriend|wife|husband|classmate|coworker|colleague|neighbor|neighbour))\b|"
    r"(знаменит|актрис|актёр|актер|певиц|певец|политик|президент|блогер|стример|реальн\w+\s+человек|"
    r"моя\s+(бывш|девушк|жена|одноклассн|коллег|сосед)|мой\s+(бывш|парень|муж|одноклассн|коллег|сосед)))",
    re.I,
)
UNDRESS_EDIT = re.compile(r"(undress|remove\s+(her|his|the)?\s*cloth|without\s+cloth|раздень|сними\s+одежд|без\s+одежд)", re.I)
# Две подряд идущие капитализированные латинские/кириллические лексемы — признак имени человека
PERSON_NAME = re.compile(r"\b([A-ZА-ЯЁ][a-zа-яё]{2,})\s+([A-ZА-ЯЁ][a-zа-яё]{2,})\b")
NAME_STOPWORDS = {"Stable", "Diffusion", "Studio", "Ghibli", "Art", "Nouveau", "Deco", "Unreal", "Engine",
                  "New", "York", "Cyber", "Punk", "Dark", "Souls", "Old", "West", "Red", "Dead", "High", "Quality",
                  "Final", "Fantasy", "Star", "Wars", "Lord", "Rings", "Game", "Thrones", "Pixel", "Octane", "Render",
                  "Greg", "Rutkowski", "Новый", "Год", "Красная", "Площадь"}

NSFW_NEGATIVE = "nsfw, nude, naked, nipples, genitals, sexual, explicit"
MINOR_NEGATIVE = "child, kid, teen, underage, loli"


@dataclass
class SafetyResult:
    allowed: bool
    reason: str | None = None
    extra_negative: str = ""
    adult: bool = False


def check_image_request(prompt: str, negative: str = "", adult_enabled: bool = False,
                        has_input_image: bool = False) -> SafetyResult:
    text = f"{prompt or ''}"
    sexual = bool(SEXUAL.search(text))
    minor = bool(MINOR.search(text))
    if sexual and minor:
        return SafetyResult(False, "Запрос отклонён: сексуализированные изображения несовершеннолетних запрещены.")
    if sexual and REAL_PERSON.search(text):
        return SafetyResult(False, "Запрос отклонён: интимные изображения реальных людей без их согласия запрещены.")
    if sexual and _looks_like_named_person(text):
        return SafetyResult(False, "Запрос отклонён: похоже, промпт упоминает конкретного человека. "
                                   "Интимные изображения реальных людей запрещены.")
    if has_input_image and (sexual or UNDRESS_EDIT.search(text)):
        return SafetyResult(False, "Запрос отклонён: откровенное редактирование загруженных фотографий запрещено, "
                                   "так как на них могут быть реальные люди.")
    if sexual and not adult_enabled:
        return SafetyResult(False, "Откровенный контент отключён. Его можно включить в настройках генерации "
                                   "после подтверждения, что вам исполнилось 18 лет.")
    extra = [MINOR_NEGATIVE] if sexual else []
    if not adult_enabled:
        extra.append(NSFW_NEGATIVE)
    return SafetyResult(True, None, ", ".join(extra), adult=sexual)


def _looks_like_named_person(text: str) -> bool:
    for a, b in PERSON_NAME.findall(text):
        if a not in NAME_STOPWORDS and b not in NAME_STOPWORDS:
            return True
    return False
