#!/usr/bin/env python3
"""book-to-skill-verify — прибор кафедры: вендоренный book-to-skill здоров.

Проверки (канон К5 «живое — независимым свидетелем», Р-041 lockfile):
  1. SKILL.md с name: book-to-skill на месте (иначе скилл не скилл).
  2. UPSTREAM.sha называет официальный upstream-коммит (защита от подделки
     Leutenegger/book-to-skill — SECURITY-NOTICE).
  3. requirements.txt: каждая строка «имя==версия» (lockfile, не «последняя»).
  4. В book_to_skill/ и scripts/ нет сетевых импортов (requests/urllib/socket/
     http.client/urlopen) — файловый режим обязан быть офлайновым.
  5. LICENSE.md = MIT (конвертер свободен; книги — отдельно).
  6. Живой прогон: экстрактор на встроенной фикстуре даёт full_text.txt с
     маркером и metadata.json с sha256 — extractor работает end-to-end.

Коды: 0 = PASS; 1 = FAIL (приговор меняет rc — §10 п.7 протокола).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

SKILL = os.path.expanduser(
    "~/dotfiles/opencode-global/.config/opencode/skills/book-to-skill")
UPSTREAM_COMMIT = "9baabdea8d47218fd7041d11df57949bd5da656e"
# urllib.parse — stdlib-парсинг, не сеть; сеть — requests/socket/http.client/urllib.request
NET_RE = re.compile(r"^\s*(import|from)\s+(requests|socket|http\.client|urllib\.request)\b", re.M)

FIXTURE = """# Фикстура прибора book-to-skill

## Правило приёма

Прибор обязан извлечь полный текст и посчитать sha256 источника.

## Антипаттерн

Выдавать список страниц вместо ответа по главе — это не скилл, а навигация.
"""

rows: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    rows.append((bool(ok), name, detail))


def main() -> int:
    # 1. SKILL.md
    skill_md = os.path.join(SKILL, "SKILL.md")
    if not os.path.isfile(skill_md):
        check(False, "SKILL.md существует", f"нет: {skill_md}")
    else:
        head = open(skill_md, encoding="utf-8").read(400)
        check("name: book-to-skill" in head, "SKILL.md name: book-to-skill")

    # 2. UPSTREAM.sha — официальный коммит
    up = os.path.join(SKILL, "UPSTREAM.sha")
    if not os.path.isfile(up):
        check(False, "UPSTREAM.sha (пин upstream)", "нет файла")
    else:
        body = open(up, encoding="utf-8").read()
        check(UPSTREAM_COMMIT in body, "UPSTREAM.sha = официальный коммит",
              UPSTREAM_COMMIT[:12])
        check("Leutenegger" in body, "SECURITY-оговорка о подделке в пине")

    # 3. lockfile
    req = os.path.join(SKILL, "requirements.txt")
    if not os.path.isfile(req):
        check(False, "requirements.txt существует", "нет lockfile (Р-041)")
    else:
        lines = [l.strip() for l in open(req, encoding="utf-8")
                 if l.strip() and not l.strip().startswith("#")]
        bad = [l for l in lines if not re.match(r"^[A-Za-z0-9_.-]+==[0-9][^\s]*$", l)]
        check(bool(lines) and not bad, "requirements.txt — полный lockfile",
              f"{len(lines)} строк" + (f"; не-пины: {bad[:3]}" if bad else ""))

    # 4. без сети
    net_hits = []
    for root, dirs, files in os.walk(SKILL):
        dirs[:] = [d for d in dirs if d not in (".venv", "__pycache__")]
        for f in files:
            if not f.endswith(".py"):
                continue
            p = os.path.join(root, f)
            body = open(p, encoding="utf-8", errors="replace").read()
            if NET_RE.search(body):
                net_hits.append(os.path.relpath(p, SKILL))
    check(not net_hits, "в коде конвертера нет сетевых импортов",
          "чисто" if not net_hits else str(net_hits[:5]))

    # 5. лицензия
    lic = os.path.join(SKILL, "LICENSE.md")
    check(os.path.isfile(lic) and "MIT" in open(lic, encoding="utf-8", errors="replace").read(2000),
          "LICENSE.md = MIT")

    # 6. живой прогон экстрактора
    venv_py = os.path.expanduser("~/.local/share/book-to-skill/venv/bin/python")
    py = venv_py if os.path.isfile(venv_py) else sys.executable
    extract = os.path.join(SKILL, "scripts", "extract.py")
    check(os.path.isfile(extract), "scripts/extract.py существует")
    if os.path.isfile(extract):
        with tempfile.TemporaryDirectory(prefix="bts-verify-") as tmp:
            src = os.path.join(tmp, "fixture.md")
            open(src, "w", encoding="utf-8").write(FIXTURE)
            try:
                p = subprocess.run([py, extract, src], capture_output=True,
                                   text=True, timeout=120)
                workdirs = [l for l in (p.stdout or "").splitlines()
                            if l.strip().startswith("Meta")]
                meta_path = workdirs[-1].split("->", 1)[1].strip() if workdirs else ""
                ok = p.returncode == 0 and os.path.isfile(meta_path)
                meta = json.load(open(meta_path, encoding="utf-8")) if ok else {}
                txt_ok = ok and "Правило приёма" in open(
                    meta.get("output_text", ""), encoding="utf-8").read()
                sha_ok = ok and any(s.get("sha256") for s in meta.get("sources", []))
                check(bool(txt_ok and sha_ok),
                      "живой прогон: текст + sha256 источника",
                      f"chars={meta.get('chars')}, tokens~{meta.get('estimated_tokens_human')}")
            except Exception as exc:  # noqa: BLE001
                check(False, "живой прогон: текст + sha256 источника",
                      f"ошибка: {exc}")

    # итог
    bad = [r for r in rows if not r[0]]
    print("book-to-skill-verify — прибор кафедры")
    for ok, name, detail in rows:
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<48} {detail}")
    print(f"ИТОГ: {'PASS' if not bad else 'FAIL'} — {len(rows) - len(bad)}/{len(rows)}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
