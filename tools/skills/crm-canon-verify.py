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
# ИНВЕРСИЯ (со-ревью УАС 12.12): чёрный список префиксов всегда отстаёт на одного
# провайдера. Ловим сам признак секрета — длинный ASCII-токен высокой энтропии,
# а законные контексты (git-хеш, sha256, дата, номера канонов) выносим в белый список.
TOKEN = re.compile(r"[A-Za-z0-9+/=_-]{20,}")
PURE_HEX = re.compile(r"^[0-9a-f]+$")


def shannon(s: str) -> float:
    from collections import Counter
    from math import log2
    n = len(s)
    return -sum((c / n) * log2(c / n) for c in Counter(s).values())


def entropy_secret(line: str) -> bool:
    for m in TOKEN.finditer(line):
        tok = m.group(0)
        if PURE_HEX.match(tok):
            continue                      # принятая граница: голый hex не ловим
        if tok.count("/") or tok.count("-") > 8:
            continue                      # похоже на путь/slug, не ключ
        if shannon(tok) >= 4.0:
            return True
    return False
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
                    if (HEX40.search(line) and HEX_KEYWORD.search(line)) or entropy_secret(line):
                        hits.append(f"{os.path.relpath(p, root)}:{ln}")
    return hits


# --- ссылки ----------------------------------------------------------------
# Оба порядка: «справочник §N» и «§N справочника» (замечание УАС 11.12).
# Практичность G3: ссылка обязана НАЗВАТЬ раздел — иначе номер не доказывает адрес.
REF = re.compile(r"(?:справочник\s*§\s*(\d+)|§\s*(\d+)\s+справочника)\s*«([^»]+)»")
HEADING = re.compile(r"^##\s+(\d+)\.\s*(.+)$", re.M)


def ref_issues(text: str, handbook: str) -> list:
    heads = {int(n): t.strip().lower() for n, t in HEADING.findall(handbook)}
    issues = []
    for a, b, title in REF.findall(text):
        n = int(a or b)
        if n not in heads:
            issues.append(f"§{n}: раздела нет в справочнике")
        elif title.strip().lower() not in heads[n]:
            issues.append(f"§{n}: название «{title}» ≠ заголовку «{heads[n][:40]}»")
    # ссылка без названия — тоже дефект: «справочник §4» не доказывает адрес
    loose = re.findall(r"(?:справочник\s*§\s*(\d+)|§\s*(\d+)\s+справочника)(?!\s*«)", text)
    for a, b in loose:
        issues.append(f"§{a or b}: ссылка без названия раздела")
    return issues


# --- рутины ----------------------------------------------------------------
ROUTINE = re.compile(r"^\*\*5\.\d+ .+?\*\*$", re.M)
STEP_STATE = re.compile(r"(?i)проверка состояния")
# Практичность G2: «проверка состояния» без измеряемого объекта — надпись.
MEASURABLE = re.compile(r"(?i)счёт|срез|статус|журнал|время|хеш|sha|список|очередь|pass|fail")
# И «сверка» без фальсифицируемого критерия — тоже надпись.
CRITERION = re.compile(r"(?i)счёт|хеш|sha|равн|совпад|совпал|совпали|\b0\b|pass|fail|до и после|числ")
STEP_ACTION = re.compile(r"(?i)действие")
STEP_VERIFY = re.compile(r"(?i)сверка")

INSTANCE = [
    re.compile(r"127\.0\.0\.1"),
    re.compile(r"localhost:\d+"),
    re.compile(r":\b(8099|8090|8088|18099)\b"),
    re.compile(r"recruiting-crm|permapark-crm"),
]


def routine_problems(text: str) -> list:
    marks = list(ROUTINE.finditer(text))
    broken = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        block = text[m.start():end]
        miss = [n for n, pat in (("проверка", STEP_STATE), ("действие", STEP_ACTION),
                                 ("сверка", STEP_VERIFY)) if not pat.search(block)]
        if miss:
            broken.append(f"{m.group(0)[:40]} — нет: {', '.join(miss)}")
            continue
        # Практичность: у проверки — измеряемое, у сверки — критерий.
        state_part = block.split("Действие")[0] if "Действие" in block else block
        verify_part = block.split("Сверка")[-1] if "Сверка" in block else ""
        if not MEASURABLE.search(state_part):
            broken.append(f"{m.group(0)[:40]} — проверка без измеряемого (счёт/срез/статус/хеш)")
        if not CRITERION.search(verify_part):
            broken.append(f"{m.group(0)[:40]} — сверка без критерия (число/равенство/0/PASS)")
    return broken


def instance_hits(text: str) -> list:
    hits = []
    for pat in INSTANCE:
        for m in pat.finditer(text):
            hits.append(f"стр.{text[: m.start()].count(chr(10)) + 1}: {m.group(0)}")
    return hits


def pin_matches(text: str, hb_sha: str) -> bool:
    m = re.search(r"^\s+sha256:\s*([0-9a-f]{64})\s*$", text[:2000], re.M)
    return bool(m) and m.group(1) == hb_sha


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
        # мета-проба B3: префикс, которого нет ни в одном списке, обязан ловиться
        import secrets as _s
        exotic = "ZZQ" + _s.token_hex(16)   # 32+ символа, высокой энтропии
        p_ex = os.path.join(root, "neg-exotic.md")
        with open(p_ex, "w", encoding="utf-8") as fh:
            fh.write("---\nname: probe\n---\n\nTOKEN = \"" + exotic + "\"\n")
        hits_ex = secret_hits(root)
        ex_ok = any("neg-exotic" in h for h in hits_ex)
        rows.append(("мета-проба неизвестного префикса", ex_ok,
                     "кусается" if ex_ok else "НЕ КУСАЕТСЯ — список снова отстал"))
        ok = ok and ex_ok
        # G2: рутина без шага обязана ломаться; полная — нет
        bad2 = routine_problems("**5.1 Проба**\n1. *Действие:* сделать.\n")
        good2 = routine_problems("**5.1 Проба**\n1. *Проверка состояния:* снять счёт и статус.\n"
                                 "2. *Действие:* сделать.\n3. *Сверка:* счёт совпал.\n")
        ok2 = bool(bad2) and not good2
        rows.append(("проба G2", ok2,
                     f"ломается: {len(bad2)}, полная: {len(good2)}"))
        ok = ok and ok2
        # G4: чужой пин обязан не совпасть, свой — совпасть
        hb = "937e8219e4e254e7e916f4b660720dbfbfca90cc31b28b7c840abec28eb764d6"
        ok4 = (not pin_matches("source:\n  sha256: " + "0" * 64 + "\n", hb)) and \
              pin_matches("source:\n  sha256: " + hb + "\n", hb)
        rows.append(("проба G4", ok4, "чужой не совпал, свой совпал" if ok4 else "криво"))
        ok = ok and ok4
        # G5: адрес инстанса обязан ловиться, чистый текст — молчать
        bad5 = instance_hits("сервис на 127.0.0.1:8099 и том recruiting-crm")
        good5 = instance_hits("адреса и порты — в справочнике, не здесь")
        ok5 = bool(bad5) and not good5
        rows.append(("проба G5", ok5,
                     f"ловится: {len(bad5)}, чистый: {len(good5)}"))
        ok = ok and ok5
        # G3: оба порядка ссылок
        hb = "## 1. Архитектура контура\n## 9. Риски\n"
        ok_ref = ref_issues("справочник §1 «Архитектура контура»", hb) == []
        bad_num = ref_issues("справочник §99 «Чужое»", hb)
        bad_title = ref_issues("справочник §1 «Не то название»", hb)
        loose = ref_issues("справочник §1 без названия", hb)
        g3_ok = ok_ref and bool(bad_num) and bool(bad_title) and bool(loose)
        rows.append(("проба G3", g3_ok,
                     f"верная ок, чужая цифра {len(bad_num)}, чужое имя {len(bad_title)}, без имени {len(loose)}"))
        ok = ok and g3_ok
    finally:
        _rmtree(root)
    if verbose:
        print("  САМОПРОВЕРКА (--selftest):")
        for name, passed, detail in rows:
            print(f"    {'OK  ' if passed else 'СБОЙ'} {name}: {detail}")
        neg = sum(1 for n, *_ in rows if n.startswith("негатив") or n.startswith("мета-проба"))
        probe = sum(1 for n, *_ in rows if n.startswith("проба"))
        pos = len(rows) - neg - probe
        print(f"    итог: негативов {neg}, проб гейтов {probe} (негатив+позитив каждая), позитивов {pos}, "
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
    broken = routine_problems(text)
    ok2 = bool(marks) and not broken
    results.append(("G2 состояние→действие", ok2,
                    f"рутин {len(marks)}, все трёхшаговые" if ok2 else
                    (f"рутин {len(marks)}; " + "; ".join(broken[:4]) if marks else "рутин не найдено")))

    issues = ref_issues(text, hb)
    results.append(("G3 ссылки", not issues,
                    f"ссылок {len(REF.findall(text))}, все с названием и разрешаются" if not issues
                    else "; ".join(issues[:4])))

    results.append(("G4 версия", pin_matches(text, hb_sha),
                    f"пин совпал: {hb_sha[:12]}…" if pin_matches(text, hb_sha)
                    else f"пин {hb_sha[:0] or 'НЕ СОВПАЛ'} ≠ факт {hb_sha[:12]}"))

    inst = instance_hits(text)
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
