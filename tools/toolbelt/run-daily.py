#!/usr/bin/env python3
"""run-daily — инструменты кафедры работают сами, без «когда вспомню».

Запускает приборы и пишет единый отчёт:
  1. ship-check            — механика дерева/канона/реестров (38+ проверок);
  2. crm-canon-verify      — гейты скилла crm-canon + встроенная самопроверка;
  3. canon-cite-check      — ссылки канона разрешаются в своём слое;
  4. waits overdue         — просроченные ожидания (пинок, не дефект);
  5. L9 journal            — состояние журнала (строки, scores, event=cap).

Выход: 0 — все приборы PASS; 4 — есть FAIL (детали в отчёте);
3 — отсутствует прибор или журнал (это тоже FAIL, а не «пропуск»: молчание
прибора — дефект, протокол §9).

Отчёт: ~/.local/state/opencode/toolbelt/<дата>.log и last.json.
Паспорт в отчёте: sha12 каждого прибора — чтобы «зелёное» было привязано к версии.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import subprocess
import sys

HOME = os.path.expanduser("~")
DOT = os.path.join(HOME, "dotfiles")
OUT = os.path.join(HOME, ".local", "state", "opencode", "toolbelt")


def sha12(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:12]
    except OSError:
        return "нет"


def run(name: str, cmd: list, cwd: str | None = None) -> dict:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=180)
        rc = p.returncode
        out = (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        rc, out = 3, "инструмент не найден"
    except subprocess.TimeoutExpired:
        rc, out = 4, "таймаут 180с — прибор не ответил"
    tail = [ln for ln in out.strip().splitlines() if ln.strip()][-6:]
    return {"name": name, "rc": rc, "tail": tail}


def l9_state() -> dict:
    p = os.path.join(HOME, "Projects", "ability-lab", ".cache", "lab-l9", "query-log.jsonl")
    if not os.path.isfile(p):
        return {"name": "L9 journal", "rc": 3, "tail": ["журнал L9 не найден"]}
    n = sc = cap = 0
    try:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                n += 1
                if '"scores"' in line:
                    sc += 1
                if '"event": "cap"' in line or '"event":"cap"' in line:
                    cap += 1
    except OSError:
        return {"name": "L9 journal", "rc": 3, "tail": ["журнал L9 не читается"]}
    return {"name": "L9 journal", "rc": 0, "tail": [f"строк={n} scores={sc} event_cap={cap}"]}


def waits_overdue() -> dict:
    try:
        p = subprocess.run([sys.executable, os.path.join(DOT, "tools/ship-mail/waits.py"),
                            "overdue"], capture_output=True, text=True, timeout=60)
        lines = [ln for ln in (p.stdout or "").splitlines() if "ПРОСРОЧЕНО" in ln]
        return {"name": "waits overdue", "rc": 0, "tail": [f"просрочено: {len(lines)}"] + lines[:3]}
    except Exception as exc:  # noqa: BLE001
        return {"name": "waits overdue", "rc": 3, "tail": [f"waits.py: {exc}"]}


def send_fail_letter(report: dict, log: str, kind: str = "real") -> str:
    """Письмо ЦУ при FAIL. kind="test" — приёмочное, с меткой и своим ref.

    Требование ЦУ 12.12: тест не должен выглядеть как боевая авария и не должен
    съедать ref дневного сбоя (ship-mail блокирует повторный ref).
    """
    import tempfile
    ts = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    epoch = int(datetime.datetime.now().timestamp())
    failed_checks = [c for c in report["checks"] if c["rc"] != 0]
    names = ", ".join(c["name"] for c in failed_checks) or "симуляция"
    if kind == "test":
        title = "[ТЕСТ] daily FAIL — симуляция"
        ref = f"toolbelt-selftest-{epoch}"
        head = "test: true\n"
    else:
        title = f"Кафедра (автомат): daily FAIL — {names}"
        ref = f"toolbelt-daily-fail-{ts[:10]}-{epoch}"
        head = ""
    body = (
        "---\ntype: Letter\nto: ses_eceb23a71ffeJO9QnFou8VngZC\n"
        "from: ses_spe11s2026no7Chair01\n"
        f'title: "{title}"\nref: "{ref}"\nts: "{ts}+03:00"\n---\n'
        f"{head}\nСДЕЛАНО\n\n"
        f"Автоматический прогон приборов: FAIL ({'приёмочный тест' if kind == 'test' else 'боевой'}).\n\n"
        f"паспорт: {report['ts']} | приборов {len(report['checks'])} | упало {len(failed_checks)}\n"
        f"fail_count: {len(failed_checks)}\n"
        f"лог: {log}\n\n" +
        ("\n".join(f"- {c['name']}: rc={c['rc']} | " + " | ".join(c["tail"][:2]) for c in failed_checks)
         or "- симуляция: приборы не падали, письмо проверяет канал") +
        "\n\nЗАБЛОКИРОВАНО\n- Нет.\n\nЖДЁТ-ЗАБОТЫ\n- Разбор и патч/заявка ИЦ.\n\n"
        "После выполнения — продолжаю прогон.\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(body)
        path = fh.name
    env = os.environ.copy()
    snap = "/tmp/toolbelt-registry.snapshot.md"
    try:
        v = subprocess.run(["git", "-C", os.path.join(HOME, "Projects/OpenCode-Vault"), "show",
                            "HEAD:04-Memory/peer-registry.md"], capture_output=True, text=True)
        if v.returncode == 0 and v.stdout.strip():
            with open(snap, "w", encoding="utf-8") as fh2:
                fh2.write(v.stdout)
            env["SHIP_MAIL_REGISTRY"] = snap
            env["SHIP_MAIL_REGISTRY_SNAPSHOT"] = snap
    except Exception:  # noqa: BLE001
        pass
    try:
        r = subprocess.run([os.path.join(DOT, "tools/ship-mail/ship-mail.sh"), "send",
                            "--to", "ses_eceb23a71ffeJO9QnFou8VngZC",
                            "--from", "ses_spe11s2026no7Chair01",
                            "--title", title, "--ref", ref, "--file", path],
                           capture_output=True, text=True, env=env, timeout=90)
        out = (r.stdout or "") + (r.stderr or "")
        return "письмо ЦУ: " + ("DELIVERED" if "DELIVERED" in out else f"не ушло (rc={r.returncode})")
    except Exception as exc:  # noqa: BLE001
        return f"письмо ЦУ: ошибка ({exc})"


def dotfiles_main_root() -> str:
    """Чистая копия origin/main (git worktree) — рабочее дерево не источник истины.

    Дефект 20.12: daily-прогон шёл из рабочего дерева ~/dotfiles (ветка отстала,
    goal.py без regime) — 41-я проверка падала на старом файле. Теперь проверки
    читают origin/main в отдельном worktree; при сбое — fallback на DOT.
    """
    snap = os.path.join(OUT, "dotfiles-main")
    try:
        subprocess.run(["git", "-C", DOT, "fetch", "-q", "origin"],
                       capture_output=True, timeout=90)
    except Exception:  # noqa: BLE001
        pass
    try:
        if os.path.isfile(os.path.join(snap, ".git")):
            subprocess.run(["git", "-C", snap, "checkout", "--detach", "--force", "origin/main"],
                           capture_output=True, timeout=120)
        else:
            subprocess.run(["git", "-C", DOT, "worktree", "add", "--detach", "--force",
                            snap, "origin/main"], capture_output=True, timeout=180)
        if os.path.isfile(os.path.join(snap, ".git")):
            return snap
    except Exception:  # noqa: BLE001
        pass
    return DOT


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Единый прогон приборов кафедры")
    ap.add_argument("--notify-fail", action="store_true",
                    help="при FAIL отправить письмо ЦУ через ship-mail")
    ap.add_argument("--simulate-fail", action="store_true",
                    help="приёмочный тест: одно письмо с меткой [ТЕСТ] и ref selftest")
    ap.add_argument("--verify-refs", action="store_true",
                    help="офлайн: показать, что ref теста и боевой ref различны (письмо не шлётся)")
    ap.add_argument("--no-notify", action="store_true",
                    help="не отправлять письмо даже при FAIL (промежуточные прогоны — в лог)")
    ap.add_argument("--name", default=os.environ.get("AUTOMATION_NAME", "manual"),
                    help="кто звал: daily | manual | …")
    a = ap.parse_args()
    if a.verify_refs:
        now0 = datetime.datetime.now()
        epoch0 = int(now0.timestamp())
        test_ref = f"toolbelt-selftest-{epoch0}"
        real_ref = f"toolbelt-daily-fail-{now0:%Y-%m-%d}-{epoch0}"
        ok = test_ref != real_ref and real_ref.endswith(str(epoch0)) and test_ref.startswith("toolbelt-selftest-")
        print(json.dumps({"test_ref": test_ref, "real_ref": real_ref,
                          "distinct": ok, "letter_sent": False}, ensure_ascii=False))
        return 0 if ok else 4
    os.makedirs(OUT, exist_ok=True)
    now = datetime.datetime.now()
    root = dotfiles_main_root()
    os.environ["SHIP_CHECK_DOTFILES"] = root
    checks = [
        run("ship-check", [sys.executable, os.path.join(root, "tools/goal/ship-check.py")], root),
        run("crm-canon-verify", [sys.executable, os.path.join(root, "tools/skills/crm-canon-verify.py")], root),
        run("canon-cite-check", [sys.executable, os.path.join(root, "tools/skills/canon-cite-check.py"),
                                  "--canon", os.path.join(root, "opencode-global/.config/opencode/AGENTS.md"),
                                  "--reg-a", os.path.join(HOME, "Projects/OpenCode-Vault/01-Policies/decisions-registry.md"),
                                  "--reg-d", os.path.join(HOME, "Projects/OpenCode-Vault/docs/org/decision-registry.md")], root),
        run("funnel-check", [sys.executable, os.path.join(root, "tools/net/funnel-check.py")], root),
        waits_overdue(),
        l9_state(),
    ]
    tools = {
        "ship-check": os.path.join(root, "tools/goal/ship-check.py"),
        "crm-canon-verify": os.path.join(root, "tools/skills/crm-canon-verify.py"),
        "canon-cite-check": os.path.join(root, "tools/skills/canon-cite-check.py"),
        "funnel-check": os.path.join(root, "tools/net/funnel-check.py"),
    }
    failed = [c for c in checks if c["rc"] not in (0,)]
    if a.simulate_fail:
        sim = {"name": "СИМУЛЯЦИЯ СБОЯ", "rc": 4, "tail": ["искусственный FAIL для приёмки письма"]}
        checks.append(sim)          # честный счёт в письме и паспорте: упало 1
        failed = [sim]
    report = {
        "ts": now.isoformat(timespec="seconds"),
        "invoked_by": a.name,
        "verdict": "PASS" if not failed else "FAIL",
        "fail_count": len(failed),
        "checks": checks,
        "tools": {k: sha12(v) for k, v in tools.items()},
    }
    log = os.path.join(OUT, f"{now:%Y-%m-%d}.log")
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n=== {now:%H:%M:%S} {report['verdict']} ===\n")
        for c in checks:
            fh.write(f"[{c['rc']}] {c['name']}: " + " | ".join(c["tail"]) + "\n")
        fh.write("паспорт: " + ", ".join(f"{k}={v}" for k, v in report["tools"].items()) + "\n")
        fh.write(f"automation: {a.name}\n")
    with open(os.path.join(OUT, "last.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    notice = ""
    if failed and a.notify_fail and not a.no_notify:
        kind = "test" if a.simulate_fail else "real"
        notice = send_fail_letter(report, log, kind=kind)
        report["notify"] = notice
    print(json.dumps({"verdict": report["verdict"], "fail_count": report["fail_count"],
                      "failed": [c["name"] for c in failed], "log": log,
                      "ts": report["ts"], "notify": notice}, ensure_ascii=False))
    return 0 if not failed else 4


if __name__ == "__main__":
    raise SystemExit(main())
