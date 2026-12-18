"""Собирает читаемую историю работы с AI из выгрузки сессии Claude Code.

Выгрузка: меню сессии → Export (zip), внутри transcript.jsonl.
Запуск: python tools/make_ai_history.py путь/к/transcript.jsonl docs/ai-history/01-session.md

Оставляет сообщения пользователя, текстовые ответы ассистента и короткие строки
о действиях инструментов. Убирает служебные блоки, внутренние рассуждения,
результаты команд, личные пути и адреса почты.
"""

import json
import re
import sys
from pathlib import Path

src, out = Path(sys.argv[1]), Path(sys.argv[2])

ROOT = Path(__file__).resolve().parents[1]


def _root_pattern(root: Path) -> re.Pattern:
    parts = [re.escape(p) for p in root.parts[1:]]  # без буквы диска
    sep = r"[\\/]+"
    drive = root.drive.rstrip(":").lower()
    return re.compile(rf"(?:{drive}:|/{drive}){sep}" + sep.join(parts) + rf"(?:{sep})?", re.I)


PROJECT_PATTERNS = [_root_pattern(ROOT)]
OTHER_PATTERNS = [
    (re.compile(r"C:[\\/]+Users[\\/]+[^\\/\s\"']+", re.I), "~"),
    (re.compile(r"/c/Users/[^/\s\"']+", re.I), "~"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
]


def clean(text: str) -> str:
    for p in PROJECT_PATTERNS:
        text = p.sub("", text)
    for p, repl in OTHER_PATTERNS:
        text = p.sub(repl, text)
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S)
    text = re.sub(r"<pasted_content[^>]*>", "", text)
    text = text.replace("</pasted_content>", "")
    text = re.sub(r"</?pasted_content[^>]*>", "", text)
    return text.strip()


def tool_line(block: dict) -> str | None:
    name = block.get("name", "")
    inp = block.get("input") or {}
    short = name.split("__")[-1]
    if name in ("Write", "Edit", "Read"):
        if ".claude" in str(inp.get("file_path", "")):
            return None  # служебная память ассистента, к проекту не относится
        path = clean(str(inp.get("file_path", "")))
        verb = {"Write": "Записан файл", "Edit": "Правка файла", "Read": "Прочитан файл"}[name]
        return f"{verb} `{path}`"
    if name in ("Bash", "PowerShell"):
        return f"Команда: {clean(inp.get('description') or inp.get('command', '')[:80])}"
    if short in ("update_plan", "ToolSearch", "show_pane", "TaskStop"):
        return None
    if "Browser" in name or "browser" in name:
        action = inp.get("action") or ""
        summary = inp.get("action_summary") or inp.get("url") or ""
        if short == "browser_batch":
            return "Браузер: проверка интерфейса (несколько действий)"
        return f"Браузер: {short} {clean(str(action))} {clean(str(summary))}".strip()
    return f"Инструмент: {short}"


lines = [
    "# История работы с AI",
    "",
    "Диалог с Claude (Claude Code, модель Claude Opus 5.5) в приложении Claude для Windows.",
    "Собран из выгрузки сессии скриптом: оставлены сообщения пользователя, ответы ассистента",
    "и короткие строки о действиях инструментов (какие файлы записаны, какие команды запущены).",
    "Внутренние рассуждения модели, результаты команд и служебные данные не включены;",
    "личные пути заменены на относительные.",
    "",
    "Что известно о полноте: в выгрузке сохранились все сообщения пользователя, план и",
    "основные ответы. Часть коротких промежуточных заметок ассистента между вызовами",
    "инструментов («закоммитил этап, перехожу к …») в выгрузку не попала — о ходе работы",
    "по ним можно судить по списку действий и по истории коммитов (`git log`).",
    "",
]
pending_tools: list[str] = []


def flush_tools():
    global pending_tools
    if pending_tools:
        lines.append("<details><summary>Действия инструментов: " + str(len(pending_tools)) + "</summary>\n")
        lines.extend(f"- {t}" for t in pending_tools)
        lines.append("\n</details>\n")
        pending_tools = []


for raw in src.read_text(encoding="utf-8").splitlines():
    d = json.loads(raw)
    t = d.get("type")
    if d.get("isSidechain"):
        continue
    msg = d.get("message") or {}
    content = msg.get("content")
    if t == "user" and d.get("isCompactSummary"):
        # длинный диалог приложение сжимает: вместо пересказа ставим пометку
        flush_tools()
        lines += ["---", "", "*Здесь приложение автоматически сжало контекст длинного диалога;"
                  " дальше та же сессия продолжается.*", ""]
        continue
    if t == "user":
        if isinstance(content, str):
            text = clean(content)
            if not text or text.startswith("<local-command") or "<command-name>" in text:
                continue
            flush_tools()
            lines += ["---", "", "## 👤 Пользователь", "", text, ""]
        elif isinstance(content, list):
            texts = [clean(b.get("text", "")) for b in content if b.get("type") == "text"]
            texts = [x for x in texts if x and not x.startswith("<local-command") and "<command-name>" not in x
                     and not x.startswith("Tool loaded") and not x.startswith("[SYSTEM")
                     and not x.startswith("[Image: source:")]
            if texts:
                if any(b.get("type") == "image" for b in content):
                    texts.insert(0, "*(приложен скриншот)*")
                flush_tools()
                lines += ["---", "", "## 👤 Пользователь", "", "\n\n".join(texts), ""]
    elif t == "assistant" and isinstance(content, list):
        for b in content:
            if b.get("type") == "text":
                text = clean(b.get("text", ""))
                if text:
                    flush_tools()
                    lines += ["### 🤖 Claude", "", text, ""]
            elif b.get("type") == "tool_use":
                line = tool_line(b)
                if line:
                    pending_tools.append(line)
flush_tools()
out.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(out, len(lines))
