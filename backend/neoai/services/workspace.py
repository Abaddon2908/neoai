"""Режим программирования: доступ ИИ только к выбранной пользователем папке.

* все пути проверяются на выход за пределы корня (включая символические ссылки);
* запись файлов — только после показа diff и подтверждения (если папка не отмечена доверенной);
* команды терминала — всегда с подтверждением, в корне проекта, с таймаутом.
"""
from __future__ import annotations

import asyncio
import difflib
import fnmatch
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from ..db import new_id
from ..events import bus
from ..hardware import no_window

IGNORE_DIRS = {".git", "node_modules", ".gradle", "build", "target", "out", "dist", "__pycache__", ".idea", ".vscode",
               ".venv", "venv", "bin", "obj", ".next", "run", "logs", ".mypy_cache", ".pytest_cache"}
MAX_READ_BYTES = 400_000
TEXT_SNIFF = 4096


class WorkspaceError(RuntimeError):
    pass


def detect_project(root: Path) -> dict:
    kinds: list[str] = []
    hints: list[str] = []
    f = lambda *p: (root.joinpath(*p)).exists()  # noqa: E731
    if f("src", "main", "resources", "fabric.mod.json") or f("fabric.mod.json"):
        kinds.append("Minecraft Fabric")
        hints.append("Fabric: точки входа в fabric.mod.json, миксины в *.mixins.json, сборка gradlew build")
    if f("src", "main", "resources", "META-INF", "mods.toml"):
        kinds.append("Minecraft Forge")
    if f("src", "main", "resources", "META-INF", "neoforge.mods.toml"):
        kinds.append("Minecraft NeoForge")
    if f("src", "main", "resources", "plugin.yml") or f("src", "main", "resources", "paper-plugin.yml"):
        kinds.append("Minecraft Paper/Spigot плагин")
    if f("build.gradle") or f("build.gradle.kts"):
        kinds.append("Gradle")
    if f("pom.xml"):
        kinds.append("Maven")
    if f("package.json"):
        kinds.append("Node.js")
        if f("tsconfig.json"):
            kinds.append("TypeScript")
    if f("pyproject.toml") or f("requirements.txt") or f("setup.py"):
        kinds.append("Python")
    if f("composer.json"):
        kinds.append("PHP (Composer)")
    if list(root.glob("*.csproj")) or list(root.glob("*.sln")):
        kinds.append("C# / .NET")
    if f("Cargo.toml"):
        kinds.append("Rust")
    if f("go.mod"):
        kinds.append("Go")
    if not kinds and list(root.glob("*.html")):
        kinds.append("HTML/CSS")
    return {"types": kinds, "hints": hints, "git": f(".git"), "commands": suggested_commands(root, kinds)}


def suggested_commands(root: Path, kinds: list[str]) -> dict[str, str]:
    win = sys.platform == "win32"
    cmds: dict[str, str] = {}
    if "Gradle" in kinds:
        g = ("gradlew.bat" if win else "./gradlew") if (root / ("gradlew.bat" if win else "gradlew")).exists() else "gradle"
        cmds.update(build=f"{g} build", test=f"{g} test", clean=f"{g} clean")
        if any(k.startswith("Minecraft") for k in kinds):
            cmds["run_client"] = f"{g} runClient"
    elif "Maven" in kinds:
        cmds.update(build="mvn -B package", test="mvn -B test", clean="mvn -B clean")
    if "Node.js" in kinds:
        cmds.update(install="npm install", build="npm run build", test="npm test")
    if "Python" in kinds:
        cmds.setdefault("test", "python -m pytest -q")
    if "C# / .NET" in kinds:
        cmds.update(build="dotnet build", test="dotnet test")
    if "PHP (Composer)" in kinds:
        cmds.setdefault("install", "composer install")
    if "Rust" in kinds:
        cmds.update(build="cargo build", test="cargo test")
    if "Go" in kinds:
        cmds.update(build="go build ./...", test="go test ./...")
    if (root / ".git").exists():
        cmds.update(git_status="git status", git_diff="git diff", git_log="git log --oneline -n 20")
    return cmds


class Workspace:
    def __init__(self, root: str, trusted: bool = False):
        r = Path(root).expanduser().resolve()
        if not r.is_dir():
            raise WorkspaceError(f"Папка не найдена: {root}")
        if r == Path(r.anchor) or r == Path.home().resolve():
            raise WorkspaceError("Нельзя открыть корень диска или всю домашнюю папку — выберите папку проекта")
        self.root = r
        self.trusted = trusted

    def resolve(self, rel: str) -> Path:
        p = Path(rel)
        p = (p if p.is_absolute() else self.root / p).resolve()
        if p != self.root and self.root not in p.parents:
            raise WorkspaceError(f"Доступ запрещён: путь вне рабочей папки ({rel})")
        return p

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix() or "."

    def tree(self, rel: str = ".", max_depth: int = 4, max_entries: int = 1500) -> list[dict]:
        base = self.resolve(rel)
        out: list[dict] = []

        def walk(d: Path, depth: int) -> None:
            if len(out) >= max_entries:
                return
            try:
                entries = sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except OSError:
                return
            for e in entries:
                if e.name in IGNORE_DIRS or (e.name.startswith(".") and e.name not in (".gitignore", ".env.example")):
                    continue
                if e.is_symlink():
                    continue
                item = {"path": self.rel(e), "name": e.name, "dir": e.is_dir(), "depth": depth}
                if not e.is_dir():
                    try:
                        item["size"] = e.stat().st_size
                    except OSError:
                        pass
                out.append(item)
                if e.is_dir() and depth < max_depth:
                    walk(e, depth + 1)

        walk(base, 0)
        return out

    def tree_text(self, max_depth: int = 3) -> str:
        lines = []
        for e in self.tree(max_depth=max_depth, max_entries=400):
            lines.append("  " * e["depth"] + e["name"] + ("/" if e["dir"] else ""))
        return "\n".join(lines)

    def read(self, rel: str, start: int = 1, end: int | None = None) -> str:
        p = self.resolve(rel)
        if not p.is_file():
            raise WorkspaceError(f"Файл не найден: {rel}")
        data = p.read_bytes()[:MAX_READ_BYTES]
        if b"\x00" in data[:TEXT_SNIFF]:
            raise WorkspaceError("Это двоичный файл")
        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        end = end or len(lines)
        sel = lines[max(0, start - 1):end]
        return "\n".join(f"{i + start:5d}| {ln}" for i, ln in enumerate(sel))

    def search(self, pattern: str, glob: str = "*", regex: bool = False, limit: int = 200) -> list[dict]:
        rx = re.compile(pattern if regex else re.escape(pattern), re.I)
        hits = []
        for e in self.tree(max_depth=20, max_entries=20000):
            if e["dir"] or not fnmatch.fnmatch(e["name"], glob) or e.get("size", 0) > MAX_READ_BYTES:
                continue
            p = self.root / e["path"]
            try:
                data = p.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:TEXT_SNIFF]:
                continue
            for i, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    hits.append({"path": e["path"], "line": i, "text": line.strip()[:240]})
                    if len(hits) >= limit:
                        return hits
        return hits

    def diff(self, rel: str, new_content: str) -> dict:
        p = self.resolve(rel)
        old = p.read_text("utf-8", errors="replace") if p.exists() else ""
        d = "".join(difflib.unified_diff(old.splitlines(True), new_content.splitlines(True),
                                         fromfile=f"a/{rel}", tofile=f"b/{rel}"))
        return {"path": self.rel(p) if p != self.root else rel, "exists": p.exists(), "diff": d,
                "old_lines": old.count("\n"), "new_lines": new_content.count("\n")}

    def replace_preview(self, rel: str, old: str, new: str) -> tuple[str, dict]:
        p = self.resolve(rel)
        if not p.exists():
            raise WorkspaceError(f"Файл не найден: {rel}")
        content = p.read_text("utf-8", errors="replace")
        n = content.count(old)
        if n == 0:
            raise WorkspaceError("Фрагмент для замены не найден в файле")
        if n > 1:
            raise WorkspaceError(f"Фрагмент встречается {n} раз — уточните его")
        updated = content.replace(old, new, 1)
        return updated, self.diff(rel, updated)

    def write(self, rel: str, content: str) -> dict:
        p = self.resolve(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        backup = None
        if p.exists():
            bdir = self.root / ".neoai-backup" / time.strftime("%Y%m%d-%H%M%S")
            bdir.mkdir(parents=True, exist_ok=True)
            backup = bdir / p.name
            backup.write_bytes(p.read_bytes())
        p.write_text(content, "utf-8", newline="")
        return {"path": self.rel(p), "bytes": len(content.encode()), "backup": str(backup) if backup else None}

    async def run(self, command: str, timeout: int = 600, on_output=None) -> dict:
        """Выполнение одобренной пользователем команды в корне проекта."""
        t0 = time.monotonic()
        env = {**os.environ, "NEOAI_WORKSPACE": str(self.root)}
        proc = await asyncio.create_subprocess_shell(
            command, cwd=self.root, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL, env=env, **no_window())
        out: list[str] = []
        size = 0

        async def pump() -> None:
            nonlocal size
            assert proc.stdout
            async for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace")
                size += len(line)
                if size < 2_000_000:
                    out.append(line)
                if on_output:
                    await on_output(line)

        try:
            await asyncio.wait_for(pump(), timeout)
            code = await proc.wait()
            timed_out = False
        except asyncio.TimeoutError:
            proc.kill()
            code = -1
            timed_out = True
        text = "".join(out)
        return {"command": command, "exit_code": code, "timed_out": timed_out,
                "duration_s": round(time.monotonic() - t0, 2), "output": text[-60000:]}


# ------------------------------------------------------------------ подтверждения
class PendingActions:
    """Действия ИИ, ожидающие решения пользователя."""

    def __init__(self) -> None:
        self._items: dict[str, dict] = {}

    def create(self, kind: str, payload: dict) -> dict:
        aid = new_id()[:12]
        loop = asyncio.get_running_loop()
        item = {"id": aid, "kind": kind, "payload": payload, "created_at": time.time(), "future": loop.create_future()}
        self._items[aid] = item
        bus.publish("action_request", action=self.public(item))
        return item

    def public(self, item: dict) -> dict:
        return {k: v for k, v in item.items() if k != "future"}

    def list(self) -> list[dict]:
        return [self.public(i) for i in self._items.values()]

    def resolve(self, aid: str, approved: bool, remember: bool = False) -> bool:
        item = self._items.pop(aid, None)
        if not item:
            return False
        if not item["future"].done():
            item["future"].set_result({"approved": approved, "remember": remember})
        return True

    async def wait(self, item: dict, timeout: float = 1800) -> dict:
        try:
            return await asyncio.wait_for(item["future"], timeout)
        except asyncio.TimeoutError:
            self._items.pop(item["id"], None)
            return {"approved": False, "timeout": True}


TOOLS: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "list_dir", "description": "Показать структуру папки проекта",
        "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Относительный путь, по умолчанию ."},
                                                        "depth": {"type": "integer"}}}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "Прочитать файл проекта (с номерами строк)",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "start": {"type": "integer"},
                                                        "end": {"type": "integer"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "search_code", "description": "Найти текст в файлах проекта",
        "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "glob": {"type": "string"},
                                                        "regex": {"type": "boolean"}}, "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "write_file", "description": "Создать или полностью перезаписать файл (пользователь увидит diff и подтвердит)",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                       "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "replace_in_file", "description": "Заменить уникальный фрагмент в файле (пользователь подтвердит)",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "old": {"type": "string"},
                                                        "new": {"type": "string"}}, "required": ["path", "old", "new"]}}},
    {"type": "function", "function": {
        "name": "run_command", "description": "Выполнить команду терминала в корне проекта: сборка, тесты, git (только с подтверждением пользователя)",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
]
