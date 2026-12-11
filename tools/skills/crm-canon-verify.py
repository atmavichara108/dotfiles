#!/usr/bin/env python3
"""crm-canon-verify — гейты скилла crm-canon (G1–G5) + самопроверка (--selftest).

Скилл фиксирует ПОВЕДЕНИЕ контура, а не цифры конкретной установки.

G1 секреты: в файлах скилла нет значений ключей/паролей/токенов.
G2 состояние→действие: у каждой рутины раздела 5 три шага.
G3 ссылки: каждая ссылка на справочник разрешается (оба порядка слов).
G4 версия: source.sha256 скилла = фактический sha256 справочника.
G5 границы инстанса: адресов/портов/имён конкретного инстанса нет.

Самопроверка (мандат ЦУ 11.12): КАЖДЫЙ негатив и позитив прогоняются внутри
прибора. `rc=0` печатается только после успешной самопроверки; иначе `rc=4` и
строка, какой негатив не кусается. «Гейт кусается» не должно быть мнением
проверяющего.

Коды: 0 — гейты PASS и самопроверка PASS; 4 — гейт FAIL или самопроверка FAIL;
3 — нет файла скилла/справочника.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import tempfile

# --- секреты ---------------------------------------------------------------
SECRET_PAT = [
    re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*['\"]?[A-Za-z0-9/+_\-]{8,}"),
    re.compile(r"\b(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                                    # AWS key id
    re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),                              # Google API key
    re.compile(r"\bAQVN[A-Za-z0-9_\-]{30,}\b"),                             # Yandex Cloud
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),  # JWT
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b"),
]
HEX40 = re.compile(r"\b[0-9a-f]{40,}\b")
# Hex считается секретом ТОЛЬКО рядом со словом-ключевиком (вариант Б мандата ЦУ
# 11.12). Голый 40/64-hex — это git-хеш или версия источника, а не ключ; ловить
# их «на всякий случай» значит краснеть на норме.
HEX_KEYWORD = re.compile(r"(?i)(key|token|secret|password|passwd|пароль|ключ)")
# Законный текст канона: git-хеши, версии-хеши, даты, номера пунктов. Строка с
# такой меткой не считается секретом, даже если в ней 40/64 hex (мандат ЦУ 11.12:
# без этого коммит-хеш в цитате даёт ложный FAIL).
LEGIT_HASH_CONTEXT = re.compile(
    r"(?i)\b(sha256|sha-256|sha1|commit|коммит|хеш|hash|digest|version|версия)\b")
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".zip", ".gz", ".tar", ".pdf"}
MAX_BYTES = 1_000_000


def secret_hits(root: str) -> list:
    """Значения секретов в каталоге скилла (файл:строка)."""
    hits = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(dirpath, name)
            if os.path.splitext(name)[1].lower() in SKIP_EXT:
                continue
            try:
                if os.path.getsize(p) > MAX_BYTES:
                    continue
                body = open(p, encoding="utf-8").read()
            except (OSError, UnicodeDecodeError):
                continue
            for ln, line in enumerate(body.splitlines(), 1):
                if LEGIT_HASH_CONTEXT.search(line):
                    continue          # строка уже помечена как хеш/версия/коммит
                for pat in SECRET_PAT:
                    if pat.search(line):
                        hits.append(f"{os.path.relpath(p, root)}:{ln}")
                        break
                else:
                    if HEX40.search(line) and HEX_KEYWORD.search(line):
                        hits.append(f"{os.path.relpath(p, root)}:{ln}")
    return hits


# --- ссылки ----------------------------------------------------------------
# Оба порядка: «справочник §N» и «§N справочника» (замечание УАС 11.12).
REF = re.compile(r"(?:справочник\s*§\s*(\d+)|§\s*(\d+)\s+справочника)")
HEADING = re.compile(r"^##\s+(\d+)\.", re.M)


def ref_numbers(text: str) -> set:
    return {int(a or b) for a, b in REF.findall(text)}


def ref_missing(text: str, handbook: str) -> list:
    have = {int(n) for n in HEADING.findall(handbook)}
    return sorted(n for n in ref_numbers(text) if n not in have)


# --- рутины ----------------------------------------------------------------
ROUTINE = re.compile(r"^\*\*5\.\d+ .+?\*\*$", re.M)
STEP_STATE = re.compile(r"(?i)проверка состояния")
STEP_ACTION = re.compile(r"(?i)действие")
STEP_VERIFY = re.compile(r"(?i)сверка")

INSTANCE = [
    re.compile(r"127\.0\.0\.1"),
    re.compile(r"localhost:\d+"),
    re.compile(r":\b(8099|8090|8088|18099)\b"),
    re.compile(r"recruiting-crm|permapark-crm"),
]


def sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


# --- самопроверка ----------------------------------------------------------
NEG_KEYS = [
    ("AWS", 'AWS_ACCESS_KEY_ID = "AKIAABCDEFGHIJKLMNOP"'),
    ("Google", 'KEY="AIza' + "A" * 35 + '"'),
    ("Yandex", 'KEY="AQVN' + "a" * 34 + '"'),
    ("JWT", 'AUTH="eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"'),
    ("GitHub", 'PAT="github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz"'),
    ("GitLab", 'PAT="glpat-abcdefghij0123456789"'),
    ("key=value", 'secret: "abcdefgh12345678"'),
]
POS_LINES = [
    "sha256: 937e8219e4e254e7e916f4b660720dbfbfca90cc31b28b7c840abec28eb764d6",
    "коммит 15a89dc369cedbc2e403fb507100feb2e8259b0d — исследование",
    "sha256 <937e8219e4e254e7e916f4b660720dbfbfca90cc31b28b7c840abec28eb764d6> inline",
    "Р-Д-094 · 2026-12-11 · Р-122",
    "| Р-Д-094 | 937e8219e4e254e7e916f4b660720dbfbfca90cc31b28b7c840abec28eb764d6 |",
    # Честная граница: hex БЕЗ метки и БЕЗ слова-ключевика не флагуем намеренно
    # (иначе краснеем на git-хешах). Записано как позитив, чтобы граница была
    # проверяемой, а не «так вышло».
    "937e8219e4e254e7e916f4b660720dbfbfca90cc31b28b7c840abec28eb764d6",
]


def selftest(verbose: bool = True) -> bool:
    """Негативы обязаны кусаться, позитивы — молчать. Возвращает True/False."""
    ok = True
    rows = []
    root = tempfile.mkdtemp(prefix="crm-selftest-")
    try:
        for name, line in NEG_KEYS:
            p = os.path.join(root, f"neg-{name}.md")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("---\nname: probe\n---\n\n" + line + "\n")
            hits = secret_hits(root)
            hit = any(os.path.basename(p) in h for h in hits)
            rows.append((f"негатив {name}", hit, "кусается" if hit else "НЕ КУСАЕТСЯ"))
            ok = ok and hit
        # позитивы: каждая законная строка — отдельная проба (иначе «4 позитива»
        # превращаются в одну строку и счёт не проверяем).
        for idx, line in enumerate(POS_LINES, 1):
            pos_root = tempfile.mkdtemp(prefix="crm-selftest-pos-")
            try:
                p = os.path.join(pos_root, "pos.md")
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write("---\nname: probe\n---\n\n" + line + "\n")
                hits = secret_hits(pos_root)
                clean = not hits
                label = line[:34] + ("…" if len(line) > 34 else "")
                rows.append((f"позитив {idx}: {label}", clean,
                             "молчит" if clean else f"ЛОЖНО: {hits[:2]}"))
                ok = ok and clean
            finally:
                _rmtree(pos_root)
        # G3: оба порядка ссылок
        hb = "## 1. A\n## 9. B\n"
        miss = ref_missing("справочник §99 плюс §9 справочника", hb)
        g3_ok = miss == [99]
        rows.append(("G3 оба порядка", g3_ok, f"не найдено: {miss}" if g3_ok else f"криво: {miss}"))
        ok = ok and g3_ok
    finally:
        _rmtree(root)
    if verbose:
        print("  САМОПРОВЕРКА (--selftest):")
        for name, passed, detail in rows:
            print(f"    {'OK  ' if passed else 'СБОЙ'} {name}: {detail}")
        neg = sum(1 for n, *_ in rows if n.startswith("негатив"))
        pos = len(rows) - neg
        print(f"    итог: негативов {neg}, позитивов {pos}, "
              f"{'все кусаются/молчат' if ok else 'ЕСТЬ ПРОВАЛ'}")
    return ok


def _rmtree(path: str) -> None:
    import shutil
    shutil.rmtree(path, ignore_errors=True)


# --- основной прогон -------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="Гейты скилла crm-canon")
    ap.add_argument("--skill", default=os.path.expanduser(
        "~/dotfiles/opencode-global/.config/opencode/skills/crm-canon/SKILL.md"))
    ap.add_argument("--handbook", default=os.path.expanduser(
        "~/Projects/recruiting-hr/docs/dev/crm-handbook.md"))
    ap.add_argument("--selftest-only", action="store_true",
                    help="выполнить только самопроверку прибора")
    a = ap.parse_args()

    if a.selftest_only:
        return 0 if selftest() else 4

    # rc=0 возможен только после успешной самопроверки (мандат ЦУ 11.12).
    if not selftest():
        print("  ИТОГ: FAIL — самопроверка прибора не прошла; гейтам верить нельзя")
        return 4

    for p in (a.skill, a.handbook):
        if not os.path.isfile(p):
            print(f"нет файла: {p}", file=sys.stderr)
            return 3

    text = open(a.skill, encoding="utf-8").read()
    hb = open(a.handbook, encoding="utf-8").read()
    hb_sha = sha256(a.handbook)
    results = []

    hits = secret_hits(os.path.dirname(a.skill))
    results.append(("G1 секреты", not hits,
                    "значений нет" if not hits else "найдено: " + ", ".join(hits[:5])))

    marks = list(ROUTINE.finditer(text))
    broken = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        block = text[m.start():end]
        miss = [n for n, pat in (("проверка", STEP_STATE), ("действие", STEP_ACTION),
                                 ("сверка", STEP_VERIFY)) if not pat.search(block)]
        if miss:
            broken.append(f"{m.group(0)[:40]} — нет: {', '.join(miss)}")
    ok2 = bool(marks) and not broken
    results.append(("G2 состояние→действие", ok2,
                    f"рутин {len(marks)}, все трёхшаговые" if ok2 else
                    (f"рутин {len(marks)}; " + "; ".join(broken[:4]) if marks else "рутин не найдено")))

    missing = ref_missing(text, hb)
    results.append(("G3 ссылки", not missing,
                    f"ссылок {len(ref_numbers(text))}, все разрешаются" if not missing
                    else f"нет разделов: {missing}"))

    m_pin = re.search(r"^\s+sha256:\s*([0-9a-f]{64})\s*$", text[:2000], re.M)
    pin = m_pin.group(1) if m_pin else ""
    results.append(("G4 версия", pin == hb_sha,
                    f"пин совпал: {hb_sha[:12]}…" if pin == hb_sha
                    else f"пин {pin[:12] or 'НЕТ'} ≠ факт {hb_sha[:12]}"))

    inst = []
    for pat in INSTANCE:
        for m in pat.finditer(text):
            inst.append(f"стр.{text[: m.start()].count(chr(10)) + 1}: {m.group(0)}")
    results.append(("G5 границы", not inst,
                    "адресов/портов инстанса нет" if not inst else "найдено: " + ", ".join(inst[:5])))

    print("ГЕЙТЫ СКИЛЛА crm-canon")
    print(f"  скилл:      {a.skill} sha256={sha256(a.skill)[:12]}")
    print(f"  справочник: {a.handbook} sha256={hb_sha[:12]}")
    failed = 0
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'} {name:26} {detail}")
        failed += 0 if ok else 1
    print(f"  ИТОГ: {'PASS — скилл укреплён, прибор проверен самопроверкой' if not failed else f'FAIL — {failed} из {len(results)} гейтов'}")
    return 4 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
