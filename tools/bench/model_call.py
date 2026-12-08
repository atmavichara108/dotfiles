#!/usr/bin/env python3
"""Вызов модели через opencode run --format json.

Единая точка для всех гейтов бенчмарка: отправляет промпт модели,
возвращает текст ответа. Модель задаётся как provider/model.

Кэш не используется: каждый вызов — живой прогон (детерминированность
проверяется отдельно на уровне задач).
"""
import json
import os
import re
import subprocess
import time

TIMEOUT = 120
SANDBOX = os.path.expanduser("~/.local/state/opencode/bench/sandbox")


def _sandbox():
    try:
        os.makedirs(SANDBOX, mode=0o700, exist_ok=True)
    except OSError:
        pass
    return SANDBOX


def call_model(model_id, prompt, attachments=None):
    """Вызвать модель и вернуть текст ответа.

    model_id: "provider/model"
    prompt: текст запроса
    attachments: список путей к файлам (для vision)

    Возвращает dict: {ok, text, error, duration, raw}
    """
    start = time.time()
    cmd = [
        "opencode", "run",
        "--standalone",  # приватный сервер: env ROTATOR_DISABLED доходит до плагина
        "-m", model_id,
        "--format", "json",
    ]
    if attachments:
        for a in attachments:
            cmd.extend(["-f", a])
    cmd.append(prompt)

    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            cwd=_sandbox(),
            env={**os.environ, "ROTATOR_DISABLED": "1"},
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "", "error": "timeout",
                "duration": time.time() - start, "raw": ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": "", "error": str(e),
                "duration": time.time() - start, "raw": ""}

    duration = time.time() - start
    text = _extract_text(r.stdout)
    if r.returncode != 0 and not text:
        return {"ok": False, "text": "", "error": (r.stderr or "")[:400],
                "duration": duration, "raw": r.stdout[:2000]}
    return {"ok": True, "text": text, "error": None,
            "duration": duration, "raw": r.stdout[:2000]}


def _extract_text(stdout):
    """Извлечь текст ответа из JSON-потока opencode run --format json."""
    texts = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            # не-JSON строка — считаем текстом
            texts.append(line)
            continue
        # V2-события: {"type":"text","part":{"type":"text","text":"..."}}
        part = ev.get("part") if isinstance(ev, dict) else None
        if isinstance(part, dict):
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            # reasoning/thinking не берём
        # Ищем текстовые части ассистентского сообщения (другие форматы)
        for key in ("text", "content", "message"):
            v = ev.get(key) if isinstance(ev, dict) else None
            if isinstance(v, str) and v.strip():
                texts.append(v)
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        texts.append(item["text"])
    if texts:
        return "\n".join(texts).strip()
    # fallback: сырой stdout
    return (stdout or "").strip()


def extract_json_object(text):
    """Вытащить первый JSON-объект из ответа модели (для структурированных задач)."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
