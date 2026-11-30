"""Режим «Авто»: определение типа задачи и выбор подходящей установленной модели."""
from __future__ import annotations

import re

from . import catalog

IMAGE_GEN = re.compile(
    r"(нарисуй|нарисовать|сгенерируй\s+(мне\s+)?(картин|изображ|фото|арт|логотип|иконк)|"
    r"(создай|сделай)\s+(мне\s+)?(картин|изображени|рисун|арт|логотип|иконк|обои)|"
    r"\b(draw|paint)\b|generate\s+(an?\s+)?(image|picture|photo|logo)|"
    r"(картинк|изображени)[а-я]*\s+(с|где|на котор))",
    re.I,
)
CODE = re.compile(
    r"(```|\b(java|kotlin|python|javascript|typescript|php|sql|c#|csharp|c\+\+|html|css|gradle|maven|"
    r"fabric|forge|paper|spigot|bukkit|minecraft|mixin|npm|pip|git|docker|regex|json|yaml|api|sdk|"
    r"exception|traceback|stacktrace|nullpointer|compile|refactor|debug|функци|класс|метод|переменн|"
    r"компил|скрипт|код|программ|баг|рефактор|плагин|мод\b|библиотек|алгоритм)\w*)",
    re.I,
)
REASONING = re.compile(
    r"(докажи|доказательств|реши\s+(задачу|уравнени)|уравнени|логическ|головоломк|задач[ауи]\s+на|"
    r"вычисли|посчитай|вероятност|теорем|оптимальн\w+\s+стратеги|шаг\s+за\s+шагом|step by step|prove|"
    r"puzzle|riddle|math|\d+\s*[\+\-\*/\^]\s*\d+.*=)",
    re.I,
)

TASK_LABELS = {
    "chat": "Обычный вопрос", "code": "Программирование", "reasoning": "Логическая задача",
    "vision": "Анализ изображения", "image_gen": "Создание изображения", "voice": "Голосовое сообщение",
}

TASK_CATEGORIES = {
    "chat": ["universal"], "code": ["code", "universal"], "reasoning": ["reasoning", "universal"],
    "vision": ["vision"],
}


def classify(text: str, has_images: bool = False, mode: str = "chat", deep: bool = False) -> str:
    if has_images:
        return "vision"
    if IMAGE_GEN.search(text or ""):
        return "image_gen"
    if mode == "code":
        return "code"
    code_hits = len(CODE.findall(text or ""))
    if code_hits >= 2 or "```" in (text or ""):
        return "code"
    if REASONING.search(text or "") or deep:
        return "reasoning"
    if code_hits == 1 and len(text) < 400:
        return "code"
    return "chat"


def model_categories(m: dict) -> list[str]:
    """Категории установленной модели (из каталога или по имени для импортированных)."""
    entry = catalog.get(m.get("catalog_id") or "")
    if entry:
        cats = list(entry["categories"])
    else:
        n = (m.get("name") or "").lower()
        cats = ["universal"]
        if re.search(r"coder|code|starcoder|codestral|deepseek-coder|devstral", n):
            cats = ["code"]
        if re.search(r"\br1\b|reason|qwq|think|-r1", n):
            cats.append("reasoning")
    if m.get("meta", {}).get("mmproj") or m.get("kind") == "vision":
        cats.append("vision")
    return cats


def pick_model(task: str, installed: list[dict], vram_mb: int = 0, preferred: str | None = None) -> dict | None:
    llms = [m for m in installed if m.get("kind") in ("llm", "vision") and m.get("present", True)]
    if not llms:
        return None
    wanted = TASK_CATEGORIES.get(task, ["universal"])

    def score(m: dict) -> tuple:
        cats = model_categories(m)
        cat_score = 0
        for i, c in enumerate(wanted):
            if c in cats:
                cat_score = len(wanted) - i
                break
        size_mb = (m.get("size_bytes") or 0) / 2**20
        fits = 1 if (vram_mb and size_mb + 1400 <= vram_mb) else 0
        # предпочитаем модели, целиком помещающиеся в VRAM, затем более крупные (качество)
        return (cat_score, 1 if m["id"] == preferred else 0, fits, size_mb if fits else -size_mb)

    ranked = sorted(llms, key=score, reverse=True)
    best = ranked[0]
    if task == "vision" and "vision" not in model_categories(best):
        return None
    return best
