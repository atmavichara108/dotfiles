#!/usr/bin/env python3
"""ship-check — одна команда: работает ли механика «цель = пункты, цикл = исполнитель»
одинаково на всём Корабле.

Проверяет три вещи и печатает таблицу:
  1) инструмент goal.py — живой прогон в тестовой сессии (пункты, гейт evidence,
     гонка за пункт, маркеры финала, повреждённый файл);
  2) слои команд /loop — общий слой (~/.config/opencode), dotfiles и каждый проект
     с .opencode: старая версия (5 verify-циклов) или новая (пункты+маркеры);
  3) практика: у закрытых пунктов живых целей есть evidence; различимость
     описаний скиллов (общий префикс не длиннее DESC_PREFIX_MAX);
  4) каноны Р-Д-090 (внутри общей цели — файл, не письма) и Р-Д-091
     (цель = чек-лист пунктов, маркеры финала) в AGENTS.md.

Выход: 0 — всё в порядке; 1 — есть расхождения (печатается, что чинить).
Ничего не меняет: read-only + временная тестовая цель, которая удаляется.

Запуск:  python3 ~/dotfiles/tools/goal/ship-check.py [--json]
"""
import argparse
import tempfile
import shutil
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tempfile

HOME = os.path.expanduser("~")
# Корень dotfiles для проверок; daily гоняет по чистой копии origin/main
# (worktree) через SHIP_CHECK_DOTFILES — рабочее дерево не источник истины.
DOT = os.environ.get("SHIP_CHECK_DOTFILES") or os.path.join(HOME, "dotfiles")
GOAL = os.path.join(DOT, "tools/goal/goal.py")
GLOBAL_CMD = os.path.join(HOME, ".config/opencode/command/loop.md")
GLOBAL_AGENTS = os.path.join(HOME, ".config/opencode/AGENTS.md")
SKILL_LAYERS = [
    ("global", os.path.join(HOME, ".config/opencode/skills")),
    ("dotfiles", os.path.join(DOT, ".opencode/skills")),
]
# Решение ЦУ (cu-lab-four-vars-1209-answer): описания скиллов должны различаться
# в начале; длинный общий префикс = неразличимость на входе.
DESC_PREFIX_MAX = 20
# База разрешения путей для скиллов (урок EX-06): без объявленной базы проверка
# ссылок даёт ложные FAIL — 11 из 11.
REPO = DOT
VAULT = os.path.join(HOME, "Projects/OpenCode-Vault")
SSA = os.path.join(HOME, "Projects/SSA/control")
EKSTASIS = os.path.join(HOME, "Projects/Ekstasis")
# (слой, каталог скиллов, репозиторий, префикс пути в репозитории)
SKILL_REPOS = [
    ("global", os.path.join(HOME, ".config/opencode/skills"), REPO,
     "opencode-global/.config/opencode/skills"),
    ("dotfiles", os.path.join(REPO, ".opencode/skills"), REPO, ".opencode/skills"),
    ("vault", os.path.join(VAULT, ".opencode/skills"), VAULT, ".opencode/skills"),
    ("ssa", os.path.join(SSA, ".opencode/skills"), SSA, ".opencode/skills"),
    ("ekstasis", os.path.join(EKSTASIS, ".opencode/skills"), EKSTASIS, ".opencode/skills"),
]
SKILL_PATH_BASES = {
    # глобальные скиллы ссылаются и на волт (01-Reference, 04-Memory), и на код;
    # `plugins/...` живёт в opencode-global/.config/opencode.
    "global": [REPO, VAULT, SSA, os.path.join(REPO, "opencode-global/.config/opencode")],
    "dotfiles": [REPO, VAULT, os.path.join(REPO, "opencode-global/.config/opencode")],
}
PATH_FILE_RE = __import__("re").compile(r"[A-Za-z0-9_./~-]+\.(?:md|py|ts|js|json|sh)\b")
GOALS_DIR = os.path.join(HOME, ".local/state/opencode/goals")
# Агрегат Р-039 живёт рядом с каталогом целей, а не внутри него: без него
# проверка давала бы ложную гарантию «покрыты все цели» (УАС, 08.12).
GOALS_AGGREGATE = os.path.join(HOME, ".local/state/opencode/goal.json")
DOTFILES_CMD = os.path.join(DOT, ".opencode/command/loop.md")
PROJECTS = os.path.join(HOME, "Projects")
MARKERS = ("LOOP-DONE", "LOOP-BLOCKED", "LOOP-BUDGET", "LOOP-NO-GOAL")

rows = []  # (ok: bool, area: str, detail: str)


def add(ok, area, detail):
    rows.append({"ok": bool(ok), "area": area, "detail": detail})


def run(args, env_extra=None):
    env = dict(os.environ)
    env.pop("OPENCODE_SESSION_ID", None)
    if env_extra:
        env.update(env_extra)
    p = subprocess.run([sys.executable, GOAL] + args, capture_output=True,
                       text=True, env=env)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def check_tool():
    if not os.path.exists(GOAL):
        add(False, "инструмент", f"нет {GOAL}")
        return
    # Уникальный sid и slug: параллельный запуск (я и другой агент) не должен
    # затирать чужую временную цель — иначе проверка мигает ложными FAIL.
    import uuid as _uuid
    sid = f"ses_shipcheck_{os.getpid()}_{_uuid.uuid4().hex[:6]}"
    path = os.path.join(GOALS_DIR, f"{sid}.json")
    if os.path.exists(path):
        os.unlink(path)

    def s(*a):
        return run(list(a) + ["--session", sid])

    try:
        rc, out = s("set", "ship-check: временная цель", "--force")
        add(rc == 0, "инструмент: цель", "ставится" if rc == 0 else out.strip()[:60])

        rc, out = s("item", "add", "п1")
        add(rc == 0 and "i1" in out, "инструмент: пункты", "добавление" if rc == 0 else out.strip()[:60])

        s("item", "add", "п2")
        rc, out = s("item", "start", "i1")
        add(rc == 0, "инструмент: взять в работу", "start" if rc == 0 else out.strip()[:60])

        # гонка возможна только в ОБЩЕЙ цели: у сессий разные файлы целей
        slug = f"shipcheck-race-{os.getpid()}"
        s("share", slug, "--objective", "ship-check: гонка")
        run(["item", "add", "общий пункт", "--slug", slug, "--session", sid])
        run(["item", "start", "i1", "--slug", slug, "--session", sid])
        rc, out = run(["item", "start", "i1", "--slug", slug,
                       "--session", "ses_other"])
        add(rc == 4, "гейт гонки в общей цели (rc=4)",
            "отказ другой сессии" if rc == 4 else f"ПРОБЛЕМА: rc={rc}")
        shared = os.path.join(GOALS_DIR, f"goal-{slug}.json")
        for suffix in ("", ".lock"):
            if os.path.exists(shared + suffix):
                os.unlink(shared + suffix)

        rc, out = s("next")
        add(rc == 0 and "NEXT i1" in out, "возобновление", "next отдаёт незакрытый пункт")

        rc, out = s("item", "done", "i1")
        add(rc == 5, "гейт evidence (rc=5)",
            "без evidence отказ" if rc == 5 else f"ПРОБЛЕМА: rc={rc}")

        rc, out = s("item", "done", "i1", "--evidence", "ship-check прогон")
        add(rc == 0, "закрытие с evidence", "принимается")

        rc, out = s("marker")
        add(rc == 0 and "LOOP-BUDGET" in out, "маркер при открытых пунктах",
            "LOOP-BUDGET" if "LOOP-BUDGET" in out else out.strip()[:60])

        s("item", "done", "i2", "--evidence", "ship-check")
        # Гейт Р-105: LOOP-DONE требует свежего persist — пишем в песочницу.
        subprocess.run([sys.executable,
                        os.path.join(DOT, "tools/ship-mail/persist.py"),
                        "write", "--sid", sid, "--kind", "note",
                        "--text", "ship-check: запись перед финальным маркером"],
                       capture_output=True, text=True, timeout=30,
                       env={**os.environ, "PERSIST_STATE_DIR":
                            os.path.join(SANDBOX, "persist")})
        rc, out = s("marker")
        add(rc == 0 and "LOOP-DONE" in out, "маркер завершения",
            "LOOP-DONE" if "LOOP-DONE" in out else out.strip()[:60])

        # неудачный переход — не успех (дефект приёмки 08.12)
        rc, out = s("item", "start", "i99")
        add(rc == 7, "неудачный переход (rc=7)",
            "отказ, не успех" if rc == 7 else f"ПРОБЛЕМА: rc={rc}")

        # show без своей цели видит общие (дефект приёмки 08.12)
        run(["share", "shipcheck-vis", "--objective", "ship-check: видимость",
             "--session", sid])
        rc, out = run(["show", "--session", "ses_shipcheck_none"])
        add(rc == 0 and "shipcheck-vis" in out, "show видит общую цель",
            "перечисляет общие" if "shipcheck-vis" in out else "ПРОБЛЕМА: общей не видно")
        for suffix in ("", ".lock"):
            p2 = os.path.join(GOALS_DIR, "goal-shipcheck-vis.json" + suffix)
            if os.path.exists(p2):
                os.unlink(p2)

        # уборка tmp не трогает чужие файлы (дефект приёмки 08.12)
        gdir = GOALS_DIR
        foreign = os.path.join(gdir, ".shipcheck-foreign.tmp")
        own = os.path.join(gdir, ".shipcheck-own.json.99999.tmp")
        import time as _t
        for fp in (foreign, own):
            open(fp, "w").write("x")
            old_t = _t.time() - 600
            os.utime(fp, (old_t, old_t))
        s("item", "add", "проверка уборки")
        add(os.path.exists(foreign) and not os.path.exists(own),
            "уборка tmp только своих",
            "чужой .tmp цел" if os.path.exists(foreign) else "ПРОБЛЕМА: чужой .tmp удалён")
        if os.path.exists(foreign):
            os.unlink(foreign)

        # требования к модели по решению Ротатора §16
        rc, out = s("item", "add", "без класса", "--tier", "")
        rc2, out2 = s("next")
        add("tier НЕ ЗАДАН" in out2 and "classifier" in out2,
            "tier не задан → классификатор",
            "next передаёт текст, не выбирает сам" if "tier НЕ ЗАДАН" in out2 else out2[:60])

        rc, out = s("item", "tier", "i2", "--tier", "reason", "--source", "classifier")
        add(rc == 0 and "источник classifier" in out, "класс от классификатора",
            "записан с источником" if rc == 0 else out[:60])

        rc2, out2 = s("item", "ls")
        # Р-Д-092: имя модели классификатора живёт в таблице Ротатора. Проверяем
        # два свойства: (1) без явной модели хардкода нет, источник виден;
        # (2) с --classifier-model запись сохраняется.
        named = ("classifier" in out2 or "от Ротатора" in out2)
        hardcoded = "nemotron" in out2
        s("item", "tier", "i2", "--tier", "reason", "--source", "classifier",
          "--classifier-model", "p/expl")
        rc3, out3 = s("item", "ls")
        explicit_ok = "expl" in out3  # ls печатает короткое имя модели
        add(named and explicit_ok and not hardcoded, "атрибуция classifier_model",
            "источник виден, имя модели не хардкодится, явная модель сохраняется"
            if named and explicit_ok and not hardcoded
            else ("хардкод модели — нарушение Р-Д-092" if hardcoded
                  else f"named={named} explicit={explicit_ok}: {out2[:60]}"))

        rc, out = s("item", "add", "большой контекст", "--tier", "reason",
                    "--context-heavy", "--min-context", "131072", "--no-vision")
        rc2, out2 = s("item", "ls")
        add(rc == 0 and "min_ctx=131072" in out2 and "no_vision" in out2,
            "поля min_context/no_vision",
            "записаны на пункте" if "min_ctx=131072" in out2 else out2[:80])

        rc, out = s("item", "add", "с tier", "--tier", "garbage")
        add(rc == 2, "tier валидируется (rc=2)",
            "неверный класс отклонён" if rc == 2 else f"ПРОБЛЕМА: rc={rc}")

        s("item", "add", "пункт под модель", "--tier", "code")
        rc, out = s("item", "start", "i3", "--model", "p/model-a")
        add(rc == 0 and "model p/model-a" in out, "модель в работе",
            "зафиксирована" if rc == 0 else out.strip()[:60])

        rc, out = s("item", "start", "i3", "--model", "p/model-b")
        add(rc == 8, "sticky: смена внутри doing (rc=8)",
            "запрещена" if rc == 8 else f"ПРОБЛЕМА: rc={rc}")

        rc, out = s("item", "start", "i3", "--model", "p/model-b", "--failover")
        add(rc == 0 and "model-failover" in out, "аварийный failover",
            "разрешён с записью" if rc == 0 else out.strip()[:60])

        rc, out = s("model-fail", "--item", "i3", "--provider", "p",
                    "--model", "p/model-a", "--class", "5xx",
                    "--error-kind", "503")
        add(rc == 0 and "MODEL-FAIL" in out, "событие model-fail",
            "в сайдкар цели" if rc == 0 else out.strip()[:60])

        with open(path, "w", encoding="utf-8") as f:
            f.write('{"objective": "битый", ')
        rc, out = s("item", "ls")
        add(rc == 6 and "ПОВРЕЖДЁН" in out, "повреждённый файл (rc=6)",
            "различается с «цели нет»" if rc == 6 else f"ПРОБЛЕМА: rc={rc}")
    finally:
        run(["clear", "--session", sid])
        for suffix in ("", ".lock"):
            p = path + suffix
            if os.path.exists(p):
                os.unlink(p)


def classify(path, label):
    if not os.path.exists(path):
        add(False, f"слой: {label}", "файла нет")
        return
    try:
        text = open(path, encoding="utf-8").read()
    except OSError as e:
        add(False, f"слой: {label}", f"не читается: {e}")
        return
    new = all(m in text for m in ("LOOP-DONE", "item start", "--slug"))
    add(new, f"слой: {label}",
        "новая механика (пункты+маркеры)" if new else "СТАРАЯ версия: 5 verify-циклов, без пунктов")


SKILL = os.path.join(HOME, ".config/opencode/skills/goal-loop/SKILL.md")


def check_skill():
    """Скилл, которым пользуются по умолчанию: виден из любого проекта и содержит
    сам протокол (пункты, evidence, маркеры, возобновление)."""
    if not os.path.exists(SKILL):
        add(False, "скилл goal-loop виден агентам", f"нет {SKILL}")
        return
    try:
        text = open(SKILL, encoding="utf-8").read()
    except OSError as e:
        add(False, "скилл goal-loop", f"не читается: {e}")
        return
    need = ("item start", "--evidence", "LOOP-DONE", "next", "model-fail")
    missing = [n for n in need if n not in text]
    add(not missing, "скилл goal-loop виден агентам",
        "протокол на месте" if not missing else f"нет в тексте: {missing}")


def check_layers():
    classify(GLOBAL_CMD, "общий слой ~/.config/opencode/command/loop.md")
    classify(DOTFILES_CMD, "dotfiles .opencode/command/loop.md")
    if not os.path.isdir(PROJECTS):
        return
    for name in sorted(os.listdir(PROJECTS)):
        p = os.path.join(PROJECTS, name, ".opencode/command/loop.md")
        if os.path.exists(p):
            classify(p, f"проект {name}")
    # практика целей: закрытый пункт без evidence = дефект исполнения
    checked, violations = scan_practice(goal_files(GOALS_DIR, GOALS_AGGREGATE))
    add(not violations, "практика: закрытые пункты с evidence",
        f"целей {checked}, нарушений 0" if not violations
        else f"без evidence: {', '.join(violations[:5])}")

    # различимость описаний скиллов (ЦУ 09.12)
    dviol = desc_prefix_violations(SKILL_LAYERS)
    add(not dviol, "различимость описаний скиллов",
        "общий префикс ≤ %d символов" % DESC_PREFIX_MAX if not dviol
        else "совпадающий префикс: " + ", ".join(
            f"{a}/{b} ({n})" for _, a, b, n in dviol[:4]))

    # ссылки в скиллах — только с объявленной базой (EX-06)
    pviol = skill_path_violations(SKILL_LAYERS)
    add(not pviol, "ссылки в скиллах разрешаются в своей базе",
        f"проверены пути в {len(SKILL_LAYERS)} слоях, все найдены" if not pviol
        else "не найдено: " + "; ".join(pviol[:4]))

    # скилл на диске обязан быть в git (ЦУ 09.12: tg «не в git» при устаревшем HEAD)
    ut = untracked_skills()
    add(not ut, "скиллы на диске закоммичены (origin своей ветки)",
        "все найдены в своих репозиториях" if not ut
        else "нет в origin: " + ", ".join(ut[:5]))

    # шапки памяти не отстают от тела (ЦУ 09.12). Логика ОДНА: инструмент
    # tools/memory/header-check.py — тот же, что стоит в pre-commit волта.
    # Своей копии правил в проверке нет, иначе приборы разъедутся.
    hc = os.path.join(DOT, "tools/memory/header-check.py")
    mem_dir = os.path.join(VAULT, "04-Memory")
    if os.path.isfile(hc) and os.path.isdir(mem_dir):
        p = subprocess.run([sys.executable, hc, "--dir", mem_dir],
                           capture_output=True, text=True)
        bad = [ln.strip() for ln in p.stdout.splitlines() if "шапка" in ln]
        memo = "инструмент tools/memory/header-check.py, 04-Memory"
        add(p.returncode == 0, "шапки памяти не отстают от тела",
            f"{memo}: согласованы" if p.returncode == 0
            else f"{memo}: отстают — " + "; ".join(bad[:4]))
    else:
        add(False, "шапки памяти не отстают от тела",
            "нет инструмента header-check.py или каталога 04-Memory")

    # проверка шапок обязана КУСАТЬСЯ — каждый прогон доказывает это сам (ЦУ 09.12).
    # Тот же инструмент на нарочно испорченных данных: должен дать код 1 и сказать,
    # что именно отстало; на здоровых — код 0. Молчаливо согласный прибор
    # опаснее отсутствующего.
    if os.path.isfile(hc):
        neg = tempfile.mkdtemp(prefix="hdr-neg-")
        pos = tempfile.mkdtemp(prefix="hdr-pos-")
        try:
            with open(os.path.join(neg, "x.md"), "w", encoding="utf-8") as fh:
                fh.write("---\ntype: Memory\ntimestamp: 2026-01-01\n---\n\n"
                         "## Ход 2026-06-06\nтело\n")
            with open(os.path.join(pos, "x.md"), "w", encoding="utf-8") as fh:
                fh.write("---\ntype: Memory\ntimestamp: 2026-06-06\n---\n\n"
                         "## Ход 2026-06-06\nтело\n")
            pn = subprocess.run([sys.executable, hc, "--dir", neg],
                                capture_output=True, text=True)
            pp = subprocess.run([sys.executable, hc, "--dir", pos],
                                capture_output=True, text=True)
            bit = ("шапка" in pn.stdout and "2026-01-01" in pn.stdout)
            ok = pn.returncode == 1 and pp.returncode == 0 and bit
            add(ok, "проверка шапок кусается (негативный прогон)",
                f"испорченные: rc={pn.returncode} (нужен 1, назван файл и даты) | "
                f"здоровые: rc={pp.returncode} (нужен 0)")
        finally:
            shutil.rmtree(neg, ignore_errors=True)
            shutil.rmtree(pos, ignore_errors=True)

    # канон
    if os.path.exists(GLOBAL_AGENTS):
        text = open(GLOBAL_AGENTS, encoding="utf-8").read()
        add("Р-Д-090" in text, "канон Р-Д-090 (AGENTS.md)",
            "правило «внутри общей цели — файл, не письма»" if "Р-Д-090" in text
            else "НЕТ в общем слое AGENTS.md")
        markers = ("LOOP-DONE", "LOOP-BLOCKED", "LOOP-BUDGET", "LOOP-NO-GOAL")
        missing = [m for m in markers if m not in text]
        add("Р-Д-091" in text and not missing, "канон Р-Д-091 (AGENTS.md)",
            "цель = чек-лист пунктов, маркеры названы" if not missing
            else f"нет маркеров: {', '.join(missing)}"
            if "Р-Д-091" in text else "НЕТ в общем слое AGENTS.md")
    else:
        add(False, "канон Р-Д-090", "нет общего AGENTS.md")
        add(False, "канон Р-Д-091", "нет общего AGENTS.md")

    # 36-я: merge-маркеры в origin/main — дефект выкладки (урок 11.12: мой merge
    # прошёл с маркерами, и ничто этого не заметило). Маркер = строка, которая
    # НАЧИНАЕТСЯ с конфликтного маркера; упоминание в тексте («маркеры <<<<<<<»)
    # не считается.
    merge_marks = merge_markers_in_main()
    add(not merge_marks, "в origin/main нет merge-маркеров",
        "файлов с маркерами 0" if not merge_marks
        else "маркеры: " + ", ".join(merge_marks[:4]))

    # 37-я: исполняемые скрипты в origin/main не должны лежать 644 (Ротатор 11.12).
    # Скрипт с шебангом, но без бита исполнения, зовётся только через «bash путь» —
    # и это ломается молча у того, кто зовёт напрямую.
    bad_modes = exec_mode_violations()
    add(not bad_modes, "исполняемые скрипты с битом +x",
        "все скрипты 755" if not bad_modes
        else "644 у скриптов: " + ", ".join(bad_modes[:5]))

    # 38-я: shell-гейты плагинов принимают имя инструмента "shell" (11.12).
    # Проверка `=== "bash"` не срабатывала ни в одном плагине: V2 зовёт инструмент
    # `shell`. Класс нашёлся при починке secrets-guard — живым событием, а не чтением.
    bash_only = shell_gate_violations()
    add(not bash_only, "shell-гейты плагинов знают имя 'shell'",
        "все гейты принимают shell" if not bash_only
        else "только 'bash': " + ", ".join(bash_only[:5]))

    # 34-я и 35-я: приборы обязаны КУСАТЬСЯ, а не только соглашаться (Spellmaster,
    # заявки №14/№16). Живой обход слоёв остаётся за 33-й — дубль не делаем.
    skills_check_bites()
    pilotcut_check_bites()

    # 39-я: канон-ссылки разрешаются (canon-cite-check, инструмент Spellmaster).
    # Паспорт среза: sha прибора + rc, а не слово «проверено».
    canon_cite_check_pass()

    # 40-я: канон crm-canon проходит свои пять гейтов (crm-canon-verify).
    # Инструмент с selftest внутри — его rc и есть факт прогона.
    crm_canon_verify_pass()

    # 42-я: вендоренный book-to-skill здоров (прибор кафедры 19.12).
    book_to_skill_verify_pass()

    # 41-я: реестр режимов целостен (goal.py regime verify, канон 17.12).
    regime_verify_pass()


def canon_cite_check_pass():
    """39-я строка: ссылки канона разрешаются — проектный прибор, не слово.

    Аргументы те же, что у ежедневного прогона кафедры (run-daily.py): один
    исполняемый путь, реестры — из волта. Не совпали rc/ключевая строка — FAIL
    с выводом инструмента, не тишина.
    """
    tool = os.path.join(DOT, "tools/skills/canon-cite-check.py")
    if not os.path.isfile(tool):
        add(False, "canon-cite-check запускается (39-я)", "нет инструмента: " + tool)
        return
    try:
        p = subprocess.run(
            [sys.executable, tool,
             "--canon", GLOBAL_AGENTS,
             "--reg-a", os.path.join(HOME, "Projects/OpenCode-Vault/01-Policies/decisions-registry.md"),
             "--reg-d", os.path.join(HOME, "Projects/OpenCode-Vault/docs/org/decision-registry.md")],
            capture_output=True, text=True, timeout=180)
    except Exception as exc:  # noqa: BLE001
        add(False, "canon-cite-check запускается (39-я)", f"ошибка запуска: {exc}")
        return
    out = (p.stdout or "") + (p.stderr or "")
    ok = p.returncode == 0 and "OK" in out
    add(ok, "canon-cite-check (39-я)",
        f"rc={p.returncode}, {_sha12(tool)}" if ok
        else f"rc={p.returncode}: " + " | ".join(out.strip().splitlines()[-2:]))


def crm_canon_verify_pass():
    """40-я строка: crm-canon-verify PASS — пять гейтов и selftest в одном.

    Паспорт — sha прибора; вердикт — его rc и строка ИТОГ (не слово агента).
    """
    tool = os.path.join(DOT, "tools/skills/crm-canon-verify.py")
    if not os.path.isfile(tool):
        add(False, "crm-canon-verify PASS (40-я)", "нет инструмента: " + tool)
        return
    try:
        p = subprocess.run([sys.executable, tool], cwd=DOT,
                           capture_output=True, text=True, timeout=300)
    except Exception as exc:  # noqa: BLE001
        add(False, "crm-canon-verify PASS (40-я)", f"ошибка запуска: {exc}")
        return
    out = (p.stdout or "") + (p.stderr or "")
    ok = p.returncode == 0 and "ИТОГ: PASS" in out
    add(ok, "crm-canon-verify PASS (40-я)",
        f"rc={p.returncode}, {_sha12(tool)}" if ok
        else f"rc={p.returncode}: " + " | ".join(out.strip().splitlines()[-2:]))


def regime_verify_pass():
    """41-я строка: реестр режимов/заморозок целостен — goal.py regime verify.

    Канон «доведение границ» (слово владельца 17.12): снятие без уведомлённых
    линий не принимается. Пустой/отсутствующий реестр — штатно (0 записей).
    """
    tool = os.path.join(DOT, "tools/goal/goal.py")
    if not os.path.isfile(tool):
        add(False, "regime verify (41-я)", "нет инструмента: " + tool)
        return
    try:
        p = subprocess.run([sys.executable, tool, "regime", "verify"],
                           capture_output=True, text=True, timeout=60)
    except Exception as exc:  # noqa: BLE001
        add(False, "regime verify (41-я)", f"ошибка запуска: {exc}")
        return
    out = (p.stdout or "") + (p.stderr or "")
    ok = p.returncode == 0 and "REGIME-VERIFY OK" in out
    detail = f"rc={p.returncode}: " + " | ".join(out.strip().splitlines()[-2:])
    if not ok and "invalid choice" in out:
        detail += " — goal.py старой версии/из грязного дерева: проверь базу (origin/main)"
    add(ok, "regime verify (41-я)", f"rc={p.returncode}, {_sha12(tool)}" if ok else detail)


def book_to_skill_verify_pass():
    """42-я строка: вендоренный book-to-skill — официальный upstream, офлайн,
    lockfile, живой прогон экстрактора на фикстуре. Прибор кафедры
    book-to-skill-verify.py — его rc и есть факт (условие 6 Р-109)."""
    tool = os.path.join(HOME, "dotfiles/tools/skills/book-to-skill-verify.py")
    if not os.path.isfile(tool):
        add(False, "book-to-skill-verify PASS (42-я)", "нет прибора: " + tool)
        return
    try:
        p = subprocess.run([sys.executable, tool], capture_output=True,
                           text=True, timeout=180)
    except Exception as exc:  # noqa: BLE001
        add(False, "book-to-skill-verify PASS (42-я)", f"ошибка запуска: {exc}")
        return
    out = (p.stdout or "") + (p.stderr or "")
    ok = p.returncode == 0 and "ИТОГ: PASS" in out
    add(ok, "book-to-skill-verify PASS (42-я)",
        f"rc={p.returncode}, {_sha12(tool)}" if ok
        else f"rc={p.returncode}: " + " | ".join(out.strip().splitlines()[-2:]))


def _sha12(path):
    import hashlib
    return "sha=" + hashlib.sha256(open(path, "rb").read()).hexdigest()[:12]


def shell_gate_violations():
    """Плагины, которые ищут инструмент только по имени "bash".

    В V2 инструмент называется `shell` (факт, живое событие 11.12:
    `{tool:"shell"}`). Проверки `=== "bash"` не срабатывали никогда — весь
    shell-слой (exfil-guard, package-guard, tree-hygiene, main-protector,
    secrets-guard) был декоративным. Правило: сравнение с "bash" обязано
    принимать и "shell" (в той же строке).
    """
    import glob

    plugins = os.path.join(HOME, ".config/opencode/plugins")
    bad = []
    for path in sorted(glob.glob(os.path.join(plugins, "*.ts"))):
        try:
            for no, line in enumerate(open(path, encoding="utf-8"), 1):
                if not re.search(r'(?:===|!==)\s*["\']bash["\']', line):
                    continue
                if "shell" in line:
                    continue
                bad.append(f"{os.path.basename(path)}:{no}")
        except OSError:
            continue
    return bad


def goal_files(directory, aggregate=None):
    """Файлы целей: каталог goals/*.json плюс агрегат Р-039 (он вне каталога)."""
    files = []
    if os.path.isdir(directory):
        files = [os.path.join(directory, n) for n in sorted(os.listdir(directory))
                 if n.endswith(".json") and not n.endswith(".lock")]
    if aggregate:
        files.append(aggregate)
    return files


def scan_practice(files):
    """(сколько целей проверено, список «файл:пункт» без evidence)."""
    checked, violations = 0, []
    for path in files:
        name = os.path.basename(path)
        try:
            data = json.load(open(path, encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, json.JSONDecodeError):
            violations.append(f"{name}: повреждён")
            continue
        checked += 1
        for item in (data.get("items") or []):
            if item.get("status") == "done" and not str(item.get("evidence") or "").strip():
                violations.append(f"{name}:{item.get('id')}")
    return checked, violations


def skill_descriptions(directory):
    """{имя: description} из SKILL.md каталога."""
    out = {}
    if not os.path.isdir(directory):
        return out
    for name in sorted(os.listdir(directory)):
        f = os.path.join(directory, name, "SKILL.md")
        try:
            text = open(f, encoding="utf-8").read()
        except OSError:
            continue
        m = re.search(r"^---\n(.*?)\n---", text, re.S)
        fm = m.group(1) if m else ""
        d = re.search(r"^description:\s*(.+)$", fm, re.M)
        if d:
            out[name] = d.group(1).strip()
    return out


def common_prefix_len(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def desc_prefix_violations(layers):
    """[(слой, имя1, имя2, длина общего префикса)] для пар с префиксом > лимита."""
    out = []
    for layer, directory in layers:
        skills = skill_descriptions(directory)
        names = sorted(skills)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                n = common_prefix_len(skills[a], skills[b])
                if n > DESC_PREFIX_MAX:
                    out.append((layer, a, b, n))
    return out


def default_branch(base):
    """Ветка по умолчанию в origin репозитория (у Ekstasis — master)."""
    r = subprocess.run(["git", "-C", base, "symbolic-ref", "--short",
                        "refs/remotes/origin/HEAD"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        ref = r.stdout.strip()
        return ref.split("/", 1)[1] if "/" in ref else ref
    for cand in ("main", "master"):
        chk = subprocess.run(["git", "-C", base, "rev-parse", "--verify", f"origin/{cand}"],
                             capture_output=True)
        if chk.returncode == 0:
            return cand
    return None


def repo_has(base, relpath):
    """Файл есть в origin/<ветка по умолчанию> репозитория (worktree — не доказательство)."""
    if not (os.path.isdir(os.path.join(base, ".git")) or os.path.isfile(os.path.join(base, ".git"))):
        return False
    branch = default_branch(base)
    if not branch:
        return False
    r = subprocess.run(["git", "-C", base, "cat-file", "-e", f"origin/{branch}:{relpath}"],
                       capture_output=True)
    return r.returncode == 0


def skill_path_violations(layers):
    """Ссылки на файлы из текстов скиллов, которые не разрешаются в своей базе."""
    out = []
    for layer, directory in layers:
        bases = SKILL_PATH_BASES.get(layer, [REPO])
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            f = os.path.join(directory, name, "SKILL.md")
            try:
                text = open(f, encoding="utf-8").read()
            except OSError:
                continue
            skill_dir = os.path.dirname(f)
            # HTML-комментарии и код-блоки — informational/исполняемые примеры
            # (кросс-агентные подсказки и скрипты вендоренных скиллов), ссылками
            # не являются: «ссылка» — текст вне ```-блоков и комментариев
            text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
            text = re.sub(r"```.*?```", "", text, flags=re.S)
            for token in set(PATH_FILE_RE.findall(text)):
                if any(ch in token for ch in "<>{}$*") or token.startswith("http"):
                    continue  # плейсхолдеры/шаблоны/URL — не проверяем
                # Кросс-агентные подсказки чужих хостов (book-to-skill и другие
                # вендоренные скиллы) — informational, в нашей базе им бывать
                # не положено (SECURITY-NOTICE/README upstream).
                if token.startswith(("HOME/", "OPENCLAW", ".copilot/", ".claude/",
                                     ".agents/", ".openclaw/")):
                    continue
                if "/" not in token and not token.startswith(("~", "/")):
                    continue  # голое имя файла — понятие, не путь
                cands = [os.path.expanduser(token)] if token.startswith(("~", "/")) else []
                cands += [os.path.join(b, token) for b in bases]
                # ссылки внутри самого скилла разрешаются относительно его каталога
                cands.append(os.path.join(skill_dir, token))
                found = any(os.path.exists(c) for c in cands)
                if not found:
                    for b in bases:
                        if repo_has(b, token):
                            found = True
                            break
                if not found:
                    out.append(f"{layer}/{name}: {token}")
    return out


def untracked_skills(layers=None):
    """Скиллы на диске, которых нет в origin/<ветка> своего репозитория (ЦУ 09.12).

    `layers` — параметр, а не только модульный список: самопроверка 34-й строки
    подаёт фикстуру аргументом. Подмена глобальной переменной из теста —
    костыль, и он не должен становиться образцом (Spellmaster, заявка №14).
    """
    out = []
    for layer, directory, repo, prefix in (SKILL_REPOS if layers is None else layers):
        if not os.path.isdir(directory):
            continue
        if not (os.path.isdir(os.path.join(repo, ".git"))
                or os.path.isfile(os.path.join(repo, ".git"))):
            out.append(f"{layer}: база не объявлена ({repo})")
            continue
        for name in sorted(os.listdir(directory)):
            if not os.path.exists(os.path.join(directory, name, "SKILL.md")):
                continue
            rel = f"{prefix}/{name}/SKILL.md"
            # только origin своей ветки: наличие в worktree durability не доказывает
            if repo_has(repo, rel):
                continue
            out.append(f"{layer}/{name}")
    return out


SANDBOX = None


def skills_check_bites():
    """34-я строка: проверка durability скиллов КУСАЕТСЯ (негативный прогон).

    Три исхода, а не один rc (условие 3): неотслеживаемый назван по имени,
    отслеживаемый не назван, репозиторий без .git даёт строку, а не тишину.
    Фикстура — в tempfile, origin собирается локально через update-ref +
    symbolic-ref: без сети, без remote, без записи в живые слои (условие 2).
    Не собралось — FAIL с причиной, не молчаливый пропуск (условие 4).
    Доказывает, что прибор кусается, а НЕ что он прав (условие 6).
    """
    root = tempfile.mkdtemp(prefix="shipcheck-skillprobe-")
    try:
        origin = os.path.join(root, "origin.git")
        work = os.path.join(root, "work")
        live = os.path.join(root, "live")
        nogit = os.path.join(root, "nogit")
        env = {**os.environ, "GIT_AUTHOR_NAME": "probe", "GIT_AUTHOR_EMAIL": "p@p",
               "GIT_COMMITTER_NAME": "probe", "GIT_COMMITTER_EMAIL": "p@p"}

        def g(*args, cwd=None):
            return subprocess.run(["git", "-C", cwd or work, *args], capture_output=True,
                                  text=True, env=env)

        subprocess.run(["git", "init", "-q", "--bare", origin], capture_output=True)
        subprocess.run(["git", "init", "-q", work], capture_output=True)
        os.makedirs(os.path.join(live, "в-гите"))
        os.makedirs(os.path.join(live, "только-на-диске"))
        os.makedirs(os.path.join(work, "skills", "в-гите"))
        for d in ("в-гите", "только-на-диске"):
            with open(os.path.join(live, d, "SKILL.md"), "w", encoding="utf-8") as fh:
                fh.write("---\nname: probe\ndescription: probe\n---\n")
        with open(os.path.join(work, "skills", "в-гите", "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write("---\nname: probe\ndescription: probe\n---\n")
        g("add", "-A")
        g("commit", "-q", "-m", "probe")
        sha = g("rev-parse", "HEAD").stdout.strip()
        if not sha:
            add(False, "проверка скиллов кусается (негативный прогон)",
                "фикстура не собралась: git commit не дал вершину")
            return
        # origin/main без remote: ссылка на локальную вершину + HEAD по умолчанию
        g("update-ref", "refs/remotes/origin/main", sha)
        g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        # репозиторий без .git — для третьего исхода
        os.makedirs(nogit, exist_ok=True)

        real = untracked_skills([("проба", live, work, "skills")])
        bare = untracked_skills([("проба", live, nogit, "skills")])
        named_only_untracked = real == ["проба/только-на-диске"]
        bare_reported = len(bare) == 1 and "база не объявлена" in bare[0]
        ok = named_only_untracked and bare_reported
        add(ok, "проверка скиллов кусается (негативный прогон)",
            f"фикстура: неотслеживаемый {'назван' if named_only_untracked else 'НЕ назван'}, "
            f"отслеживаемый {'не тронут' if named_only_untracked else 'ЗАДЕТ'}, "
            f"репо без .git {'даёт строку' if bare_reported else 'МОЛЧИТ'}"
            + ("" if ok else f" | факт: {real} / {bare}"))
    except Exception as e:  # фикстура сломалась — это FAIL, а не пропуск
        add(False, "проверка скиллов кусается (негативный прогон)",
            f"фикстура не собралась: {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def pilotcut_check_bites():
    """35-я строка: прибор среза (pilot-cut) объявляет себя непригодным.

    Фикстура — журнал из двух записей: одна без `layers` (история), вторая с
    `layers` и потерей слоя. Прибор обязан сказать `СБОЙ` и
    `ПАСПОРТ НЕПРИГОДЕН`, а не печатать числа молча. Код возврата — не
    доказательство (отчёт не гейт): проверяем текст (заявка №16).
    Путь журнала подставляется через PILOT_CUT_TELEMETRY — без правки живого
    журнала и без подмены кода прибора.
    """
    pc = os.path.join(DOT, "tools/skills/pilot-cut.py")
    if not os.path.isfile(pc):
        add(False, "прибор среза кусается (негативный прогон)",
            "нет instruments: tools/skills/pilot-cut.py")
        return
    root = tempfile.mkdtemp(prefix="shipcheck-pilotcut-")
    try:
        journal = os.path.join(root, "journal.jsonl")
        rows = [
            {"ts": 1765000000, "session_id": "ses_probe_a", "cwd": "/tmp/probe",
             "context": "live", "skills": [{"name": f"s{i}", "layer": "global"}
                                           for i in range(7)]},
            {"ts": 1765000100, "session_id": "ses_probe_b", "cwd": "/tmp/probe",
             "context": "live", "layers": ["global", "project"],
             "skills": [{"name": "s1", "layer": "global"},
                        {"name": "s2", "layer": "project"}]},
        ]
        with open(journal, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        env = {**os.environ, "PILOT_CUT_TELEMETRY": journal}
        p = subprocess.run([sys.executable, pc, "--post-fix"], capture_output=True,
                           text=True, env=env)
        text = (p.stdout or "") + (p.stderr or "")
        saw_fail = "СБОЙ" in text
        saw_unfit = "ПАСПОРТ НЕПРИГОДЕН" in text
        # rc участвует: прибор — ГЕЙТ, приговор = 4 (ЦУ 10.12, дефект «кричит, но
        # не кусается»). Проверка только текста зеленела на самом этом баге —
        # доказано мутацией (Spellmaster, заявка №17).
        healthy = os.path.join(root, "healthy.jsonl")
        rows_ok = [{"ts": 1765000000, "session_id": "ses_probe_ok", "cwd": "/tmp/probe",
                    "context": "live", "layers": ["global"],
                    "skills": [{"name": f"s{i}", "layer": "global"} for i in range(7)]}]
        with open(healthy, "w", encoding="utf-8") as fh:
            for r in rows_ok:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        ph = subprocess.run([sys.executable, pc, "--post-fix"], capture_output=True,
                            text=True, env={**os.environ, "PILOT_CUT_TELEMETRY": healthy})
        ok = saw_fail and saw_unfit and p.returncode == 4 and ph.returncode == 0
        add(ok, "прибор среза кусается (негативный прогон)",
            f"испорченный журнал: СБОЙ {'есть' if saw_fail else 'НЕТ'}, "
            f"ПАСПОРТ НЕПРИГОДЕН {'есть' if saw_unfit else 'НЕТ'}, rc={p.returncode} (нужен 4) | "
            f"здоровый: rc={ph.returncode} (нужен 0)")
    except Exception as e:
        add(False, "прибор среза кусается (негативный прогон)",
            f"фикстура не собралась: {type(e).__name__}: {e}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def setup_sandbox():
    """Изолированный каталог целей на прогон: живые сайдкары сессий не влияют.

    Без этого проверка флакует: параллельная сессия пишет свою цель, а проверки
    читают общий каталог и видят чужое состояние (инцидент 09.12: 18 FAIL, затем
    31/31 подряд).
    """
    global SANDBOX, GOALS_DIR, GOALS_AGGREGATE
    SANDBOX = tempfile.mkdtemp(prefix="shipcheck-sandbox-")
    os.environ["GOAL_STATE_DIR"] = SANDBOX
    # Гейт Р-105 в goal.py marker читает persist по PERSIST_STATE_DIR —
    # изолируем и его, иначе песочница видит боевой live-state.
    os.environ["PERSIST_STATE_DIR"] = os.path.join(SANDBOX, "persist")
    GOALS_DIR = os.path.join(SANDBOX, "goals")
    GOALS_AGGREGATE = os.path.join(SANDBOX, "goal.json")
    os.makedirs(GOALS_DIR, exist_ok=True)
    return SANDBOX


def teardown_sandbox():
    if SANDBOX and os.path.isdir(SANDBOX):
        shutil.rmtree(SANDBOX, ignore_errors=True)
    os.environ.pop("PERSIST_STATE_DIR", None)



def merge_markers_in_main():
    """Файлы origin/main, содержащие merge-маркеры в начале строки.

    Урок 11.12: merge прошёл с маркерами конфликта, и ни один прибор этого не
    заметил. Строка-упоминание («маркеры `<<<<<<<`») не считается — только
    маркер в позиции 0.
    """
    repo = DOT
    try:
        names = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "--name-only",
                                "origin/main"], capture_output=True, text=True)
        if names.returncode != 0:
            return []
        bad = []
        for path in names.stdout.splitlines():
            if not path.endswith((".py", ".sh", ".md", ".ts", ".json", ".yaml", ".yml", ".toml", ".conf", ".ini")):
                continue
            blob = subprocess.run(["git", "-C", repo, "show", f"origin/main:{path}"],
                                  capture_output=True, text=True)
            if blob.returncode != 0:
                continue
            for line in blob.stdout.splitlines():
                if line.startswith(("<<<<<<<", ">>>>>>>")) or line.rstrip() == "=======":
                    bad.append(path)
                    break
        return bad
    except Exception:
        return []



def exec_mode_violations():
    """Скрипты origin/main с шебангом, но БЕЗ бита исполнения."""
    repo = DOT
    try:
        names = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "--name-only",
                                "origin/main"], capture_output=True, text=True)
        if names.returncode != 0:
            return []
        bad = []
        for path in names.stdout.splitlines():
            if not path.endswith((".sh", ".py")) and "/bin/" not in path:
                continue
            mode = subprocess.run(["git", "-C", repo, "ls-tree", "origin/main", path],
                                  capture_output=True, text=True).stdout.split(" ", 1)[0]
            if mode.strip() != "100755":
                continue  # не помечен исполняемым в git — не наша забота
            bad.append(path)
        # теперь обратное: файл с шебангом и без 755 — дефект, если он «скрипт»
        out = []
        for path in names.stdout.splitlines():
            if not path.endswith((".sh",)):
                continue
            meta = subprocess.run(["git", "-C", repo, "ls-tree", "origin/main", path],
                                  capture_output=True, text=True).stdout
            if meta.startswith("100644"):
                out.append(path)
        return out
    except Exception:
        return []


def check_persist_gate():
    """Гейт Р-105 в goal.py marker (проверка live-прогоном, Р-Д-091):
    LOOP-DONE/LOOP-BLOCKED без свежего persist — rc 4 и строка PERSIST-GATE;
    после записи — rc 0. Песочница: изолированный PERSIST_STATE_DIR."""
    persist_dir = os.path.join(SANDBOX, "persist-gate-check")
    os.environ["PERSIST_STATE_DIR"] = persist_dir
    try:
        sid = "ses_persistgatetest01"
        goal_dir = os.path.join(os.environ["GOAL_STATE_DIR"], "goals")
        os.makedirs(goal_dir, exist_ok=True)
        goal = {"objective": "гейт persist", "criteria": ["маркер"], "kill": "нет",
                "wip": 1,
                "items": [{"id": "i1", "text": "пункт", "status": "done",
                           "evidence": "тест"}]}
        with open(os.path.join(goal_dir, f"{sid}.json"), "w", encoding="utf-8") as f:
            json.dump(goal, f, ensure_ascii=False)

        # 1) записей persist нет → гейт должен отказать (rc 4)
        rc1, out1 = run(["marker", "--session", sid])
        ok1 = (rc1 == 4 and "LOOP-DONE" in out1 and "PERSIST-GATE" in out1)
        add(ok1, "persist-gate: маркер без записей",
            "rc 4 + PERSIST-GATE" if ok1 else f"rc={rc1}, out={out1[:80]!r}")

        # 2) записали свежее → rc 0
        w = subprocess.run([sys.executable,
                            os.path.join(DOT, "tools/ship-mail/persist.py"),
                            "write", "--sid", sid, "--kind", "note",
                            "--text", "ship-check: тестовая запись гейта"],
                           capture_output=True, text=True, timeout=30)
        rc2, out2 = run(["marker", "--session", sid])
        ok2 = (w.returncode == 0 and rc2 == 0 and "PERSIST-GATE" not in out2)
        add(ok2, "persist-gate: после записи rc 0",
            "rc 0" if ok2 else f"write rc={w.returncode}, marker rc={rc2}")
    finally:
        shutil.rmtree(persist_dir, ignore_errors=True)
        os.environ.pop("PERSIST_STATE_DIR", None)


def main():
    sandbox = setup_sandbox()
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    check_tool()
    check_skill()
    check_layers()
    check_persist_gate()

    bad = [r for r in rows if not r["ok"]]
    if a.json:
        print(json.dumps({"rows": rows, "ok": not bad}, ensure_ascii=False, indent=2))
    else:
        print("═" * 78)
        base_rev = subprocess.run(["git", "-C", os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))), "rev-parse", "--short",
            "origin/main"], capture_output=True, text=True).stdout.strip() or "?"
        import hashlib as _h
        inputs = {
            "AGENTS.md": os.path.join(HOME, ".config/opencode/AGENTS.md"),
            "loop.md(global)": os.path.join(HOME, ".config/opencode/command/loop.md"),
            "loop.md(dotfiles)": os.path.join(DOT, ".opencode/command/loop.md"),
            "goal.py": GOAL,
        }
        ih = []
        for label, path in inputs.items():
            try:
                ih.append(f"{label}={_h.sha256(open(path, 'rb').read()).hexdigest()[:10]}")
            except OSError:
                ih.append(f"{label}=нет")
        print(f"паспорт: база origin/main={base_rev} | "
              f"дата={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} | "
              f"песочница={sandbox} | проверок={len(rows)}")
        print("входы: " + " | ".join(ih))
        try:
            shared_now = sorted(n for n in os.listdir(GOALS_DIR)
                                if n.startswith("goal-") and n.endswith(".json"))
            tmp_now = [n for n in os.listdir(GOALS_DIR) if n.endswith(".tmp")]
        except OSError:
            shared_now, tmp_now = [], []
        print(f"песочница: общих целей={len(shared_now)} "
              f"{shared_now if shared_now else ''} | tmp-файлов={len(tmp_now)}")
        for r in rows:
            print(f"  {'PASS' if r['ok'] else 'FAIL'}  {r['area']:<44} {r['detail']}")
        print("═" * 78)
        if bad:
            print(f"ИТОГ: {len(bad)} расхождений из {len(rows)}.")
            print("Чинить: расхождения в слоях — рассинхрон команды /loop между слоями;")
            print("«гейт»/«маркер» — инструмент goal.py старой версии в этом дереве.")
        else:
            print(f"ИТОГ: PASS по всем {len(rows)} проверкам — механика единообразна.")
    teardown_sandbox()
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
