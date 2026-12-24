#!/usr/bin/env python3
"""session-clean — чистильщик одноразовых сессий (слово владельца 19.12 + 24.12).

Критерии удаления: у сессии есть title, совпадающий с паттернами одноразовых
(тест/проба/New session/Untitled/probe-*/ACK/2+2/пустые), И сообщений ≤ 6
(счёт по `opencode session export`). Длинные (>6 сообщений) не трогаются.
Защищены: сессии из peer-registry (живые носители), текущая сессия.

Корни: /tmp/opencode, ~, ~/Projects/* (в каждом — свой `opencode session list`).
Журнал: ~/.local/state/opencode/session-clean/journal.jsonl (append-only).

Использование:
  session-clean.py            # dry-run: найти кандидатов, ничего не удалять
  session-clean.py --apply    # удалить кандидатов
  session-clean.py --json     # машиночитаемый отчёт
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
OPENCODE = os.path.expanduser("~/.opencode/bin/opencode")
STATE_DIR = Path(os.environ.get(
    "SESSION_CLEAN_STATE", str(HOME / ".local/state/opencode/session-clean")))
JOURNAL = STATE_DIR / "journal.jsonl"
REGISTRY = HOME / "Projects/OpenCode-Vault/04-Memory/peer-registry.md"

TITLE_PATTERNS = [
    r"(?i)\bтест\b", r"(?i)\btest\b", r"(?i)\bпроба\b", r"(?i)\bпробн",
    r"(?i)^new session$", r"(?i)^untitled", r"(?i)^без названия",
    r"(?i)\bprobe[-_ ]?\d*\b", r"(?i)\back\b", r"(?i)\b2\s*\+\s*2\b",
    r"(?i)^проверк", r"(?i)\btrial\b", r"(?i)^om[\s_-]?(test|probe)",
]
MAX_MESSAGES = 6

# сессии-носители из peer-registry (ses_*) — не трогать никогда
_PROTECTED = set()


def protected_sessions() -> set[str]:
    out = set()
    try:
        text = REGISTRY.read_text(encoding="utf-8", errors="replace")
        out |= set(re.findall(r"ses_[A-Za-z0-9]+", text))
    except OSError:
        pass
    try:
        out.add(Path(os.environ.get("OPENCODE_SESSION_ID", "")).name)
    except Exception:  # noqa: BLE001
        pass
    return out


def roots() -> list[Path]:
    out = [Path("/tmp/opencode"), HOME]
    proj = HOME / "Projects"
    if proj.is_dir():
        for p in sorted(proj.iterdir()):
            if p.is_dir():
                out.append(p)
    # дедуп и существование
    seen = set()
    res = []
    for r in out:
        rp = r.resolve() if r.exists() else r
        if str(rp) in seen:
            continue
        seen.add(str(rp))
        res.append(rp)
    return res


def sessions_in(root: Path) -> list[dict]:
    if not root.exists():
        return []
    r = subprocess.run([OPENCODE, "session", "list", "-n", "200", "--format", "json"],
                       cwd=str(root), capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return []
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    for s in data:
        s["directory"] = str(root)
    return data


def message_count(root: Path, sid: str) -> int | None:
    """Число сообщений сессии через opencode session export (≤6 → кандидат)."""
    try:
        r = subprocess.run([OPENCODE, "session", "export", sid],
                           cwd=str(root), capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None
    if r.returncode != 0:
        return None
    try:
        d = json.loads(r.stdout)
    except json.JSONDecodeError:
        return None
    msgs = d.get("messages")
    if isinstance(msgs, list):
        return len(msgs)
    # некоторые форматы: {session:..., messages:[...]}
    if isinstance(d, dict) and isinstance(d.get("session"), dict):
        m = d.get("messages")
        if isinstance(m, list):
            return len(m)
    return None


def title_matches(title: str) -> bool:
    t = (title or "").strip()
    if not t:
        return True  # пустой title — одноразовая
    for p in TITLE_PATTERNS:
        if re.search(p, t):
            return True
    return False


def journal(row: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **row}
    with JOURNAL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(prog="session-clean")
    ap.add_argument("--apply", action="store_true",
                    help="удалить найденных кандидатов (по умолчанию dry-run)")
    ap.add_argument("--json", action="store_true", help="машиночитаемый отчёт")
    args = ap.parse_args()

    protected = protected_sessions()
    rows = []
    deleted = []
    for root in roots():
        for s in sessions_in(root):
            sid = s.get("id", "")
            title = (s.get("title") or "").strip()
            if sid in protected:
                rows.append({"root": str(root), "id": sid, "title": title,
                             "action": "skip-protected"})
                continue
            if not title_matches(title):
                continue
            mc = message_count(root, sid)
            if mc is None or mc > MAX_MESSAGES:
                rows.append({"root": str(root), "id": sid, "title": title,
                             "messages": mc, "action": "skip-long-or-unknown"})
                continue
            rows.append({"root": str(root), "id": sid, "title": title,
                         "messages": mc, "action": "delete" if args.apply else "candidate"})
            if args.apply:
                r = subprocess.run([OPENCODE, "session", "delete", sid],
                                   cwd=str(root), capture_output=True, text=True,
                                   timeout=60)
                ok = r.returncode == 0
                rows[-1]["deleted"] = ok
                rows[-1]["detail"] = (r.stderr or r.stdout or "").strip()[:200]
                if ok:
                    deleted.append(sid)
                journal({"root": str(root), "id": sid, "title": title,
                         "messages": mc, "result": "deleted" if ok else "failed",
                         "detail": rows[-1]["detail"]})
    summary = {"scanned_roots": len(roots()), "candidates": len(rows),
               "deleted": len(deleted), "apply": bool(args.apply)}
    rows = [{"summary": summary}] + rows
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        print(f"session-clean: roots={summary['scanned_roots']} "
              f"кандидатов={summary['candidates']} удалено={summary['deleted']} "
              f"({'apply' if args.apply else 'dry-run'})")
        for r in rows[1:]:
            if r.get("action") in ("delete", "candidate", "skip-protected") or r.get("messages") is not None:
                print(f"  {r.get('action'):18} {r.get('id','')}  «{r.get('title','')[:40]}»"
                      + (f" msgs={r.get('messages')}" if r.get("messages") is not None else ""))
        if not args.apply and rows[0]["candidates"]:
            print("dry-run: для удаления — session-clean.py --apply")
    if args.apply:
        journal({"summary": summary})
    return 0


if __name__ == "__main__":
    sys.exit(main())