#!/usr/bin/env python3
"""om_lib — общие помощники операции «ОМ» (stdlib, без зависимостей).

Пути (переопределяемы env для тестов):
  OM_CONFIG_DIR  ~/.config/om
  OM_STATE_DIR   ~/.local/state/om
  OM_CACHE_DIR   ~/.cache/om
  OM_WAL_CACHE   ~/.cache/wal
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

HOME = Path.home()


def _path(env: str, default: Path) -> Path:
    return Path(os.environ.get(env, str(default))).expanduser()


CFG = _path("OM_CONFIG_DIR", HOME / ".config/om")
STATE = _path("OM_STATE_DIR", HOME / ".local/state/om")
CACHE = _path("OM_CACHE_DIR", HOME / ".cache/om")
WAL_CACHE = _path("OM_WAL_CACHE", HOME / ".cache/wal")


def ensure_dirs() -> None:
    for d in (CFG, STATE, CACHE):
        d.mkdir(parents=True, exist_ok=True)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_text_atomic(path, text: str, mode: int = 0o644) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, p)


def write_json_atomic(path, obj, mode: int = 0o644) -> None:
    write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=1) + "\n", mode)


def have(name: str) -> bool:
    return shutil.which(name) is not None


def run(argv, timeout: float = 60, input_text: str | None = None,
        env: dict | None = None, cwd=None):
    """Запустить команду, не бросая исключений (rc=127 при сбое)."""
    try:
        return subprocess.run(argv, input=input_text, text=True,
                              capture_output=True, timeout=timeout, env=env,
                              cwd=cwd)
    except Exception as exc:  # noqa: BLE001
        class _R:
            returncode = 127
            stdout = ""
            stderr = str(exc)
        return _R()


def session_env() -> dict:
    """env для X-утилит из systemd --user (DISPLAY/XAUTHORITY), если в шелле пусто."""
    env = dict(os.environ)
    if not env.get("DISPLAY") and have("systemctl"):
        r = run(["systemctl", "--user", "show-environment"], timeout=5)
        for line in (r.stdout or "").splitlines():
            if line.startswith(("DISPLAY=", "XAUTHORITY=")) and "=" in line:
                k, v = line.split("=", 1)
                env.setdefault(k, v)
    return env


def load_palette() -> dict | None:
    """Палитра pywal из ~/.cache/wal/colors.json (None если её нет)."""
    d = read_json(WAL_CACHE / "colors.json")
    if not isinstance(d, dict):
        return None
    cs = d.get("colors", {}) or {}
    sp = d.get("special", {}) or {}
    bg = sp.get("background", "#1a1b26")
    fg = sp.get("foreground", "#c0caf5")
    pal = {"background": bg, "foreground": fg,
           "cursor": sp.get("cursor", fg),
           "wallpaper": d.get("wallpaper", "")}
    for i in range(16):
        pal[f"color{i}"] = cs.get(f"color{i}", bg)
    return pal


_OSD_IDS = {"osd": 9001, "om": 9002, "theme": 9003, "updates": 9004,
            "idle": 9005, "snap": 9006}


def notify(summary: str, body: str = "", urgency: str = "low",
           value: int | None = None, tag: str = "om",
           timeout_ms: int = 4000) -> bool:
    """Уведомление через dunstify (fallback notify-send)."""
    if have("dunstify"):
        argv = ["dunstify", "-a", "ОМ", "-u", urgency,
                "-t", str(timeout_ms)]
        rid = _OSD_IDS.get(tag)
        if rid is not None:
            argv += ["-r", str(rid)]
        argv += ["-h", f"string:x-dunst-stack-tag:{tag}"]
        if value is not None:
            argv += ["-h", f"int:value:{int(value)}"]
        argv += [summary, body]
    elif have("notify-send"):
        argv = ["notify-send", "-u", urgency, summary, body]
    else:
        return False
    return run(argv, timeout=10, env=session_env()).returncode == 0


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
