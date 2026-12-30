#!/usr/bin/env python3
"""dirt-reminder — программная напоминалка про брошенную грязь (слово владельца
30.12: «у чужой грязи всегда есть владелец… напоминать программно, дёшево, без
LLM, привлекая git и копа»).

Обход общих git-деревьев (git-команды, без LLM):
- залежавшиеся stash (по возрасту записи);
- грязные tracked-изменения и untracked-файлы (порог возраста файла);
- слитые/заброшенные ветки (ahead=0, старая);
- прочие worktree (git worktree list) с грязью.
Атрибуция: ветка/сообщение stash → sid из `ses_<...>`-вхождения или
peer-registry по словам; иначе — адресат ЦУ. Напоминание — ship-mail письмом
владельцу (сводка ЦУ), не чаще раза в сутки на объект (журнал), без спама.

    dirt-reminder.py            # dry-run: показать находки
    dirt-reminder.py --apply    # письма + журнал
    dirt-reminder.py --json
Журнал: ~/.local/state/opencode/dirt-reminder/journal.jsonl
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
TREES = [os.path.join(HOME, "dotfiles"),
         os.path.join(HOME, "Projects", "OpenCode-Vault")]
STATE = os.path.join(HOME, ".local", "state", "opencode", "dirt-reminder")
JOURNAL = os.path.join(STATE, "journal.jsonl")
REGISTRY = os.path.join(HOME, "Projects", "OpenCode-Vault",
                        "04-Memory", "peer-registry.md")
SEND = os.path.join(HOME, "dotfiles", "tools", "ship-mail", "ship-mail.sh")
SENDER = "ses_ece7b76c8ffeOkYZqZe38QbTVx"   # ИЦ — авто-отправитель механизма
CU = "ses_eceb23a71ffeJO9QnFou8VngZC"
STASH_MIN_DAYS = 3      # stash старше N дней — напоминать
DIRTY_MIN_MIN = 45      # грязные файлы старше N минут (не трогаем живое!)
BRANCH_MIN_DAYS = 7     # слитая ветка старше N дней
SITE = os.path.basename


def git(repo, *args, timeout=30):
    try:
        r = subprocess.run(["git", "-C", repo] + list(args),
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired):
        return 1, "", "timeout"


def registry_sids():
    """[(sid, label)] из peer-registry: sid → человеческое имя (для адресации)."""
    out = []
    try:
        for line in open(REGISTRY, encoding="utf-8"):
            m = re.search(r"(ses_[A-Za-z0-9]+)", line)
            if m:
                label = line.split("|")[1].strip() if "|" in line else ""
                out.append((m.group(1), label))
    except OSError:
        pass
    return out


def attribute(text, branch=""):
    """Владелец объекта по тексту (stash msg/ветка/файл): sid из ses_* или
    по словам peer-registry; иначе None (→ ЦУ)."""
    for m in re.finditer(r"ses_[A-Za-z0-9]{8,}", text + " " + branch):
        return m.group(0)
    low = (text + " " + branch).lower()
    for sid, label in registry_sids():
        words = [w for w in re.findall(r"[A-Za-zА-Яа-яЁё]{4,}", label.lower())
                 if w not in ("сектор", "отдел")]
        if words and any(w in low for w in words):
            return sid
    return None


def stash_items(repo, now):
    rc, out, _ = git(repo, "stash", "list", "--format=%gd|%ct|%s")
    if rc != 0:
        return []
    items = []
    for line in out.splitlines():
        try:
            gd, ts, msg = line.split("|", 2)
        except ValueError:
            continue
        age_d = (now - int(ts)) / 86400.0
        if age_d < STASH_MIN_DAYS:
            continue
        items.append({"kind": "stash", "repo": repo, "ref": gd,
                      "age_days": round(age_d, 1), "msg": msg.strip(),
                      "owner": attribute(msg)})
    return items


def dirty_items(repo, now):
    rc, out, _ = git(repo, "status", "--porcelain")
    if rc != 0:
        return []
    items = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2].strip(), line[3:]
        full = os.path.join(repo, path)
        try:
            age_min = (now - os.path.getmtime(full)) / 60.0
        except OSError:
            continue
        if age_min < DIRTY_MIN_MIN:
            continue
        items.append({"kind": "dirty", "repo": repo, "ref": path,
                      "age_days": round(age_min / 1440.0, 1),
                      "msg": f"грязный ({code})", "owner": None})
    return items


def branch_items(repo, now):
    rc, cur, _ = git(repo, "branch", "--show-current")
    cur = cur.strip()
    rc, out, _ = git(repo, "for-each-ref", "--format=%(refname:short)|%(committerdate:unix)|%(upstream:track)",
                     "refs/heads/task/*")
    if rc != 0:
        return []
    items = []
    for line in out.splitlines():
        try:
            name, ts, track = line.split("|", 2)
        except ValueError:
            continue
        if name == cur:
            continue  # текущая ветка — рабочая
        age_d = (now - int(ts)) / 86400.0
        if age_d < BRANCH_MIN_DAYS:
            continue
        merged = "ahead 0" in track or "gone" in track or track == ""
        if not merged:
            continue
        items.append({"kind": "branch", "repo": repo, "ref": name,
                      "age_days": round(age_d, 1), "msg": f"ветка {name} ({track.strip() or 'без upstream'})",
                      "owner": attribute(name)})
    return items


def scan(now):
    items = []
    for repo in TREES:
        if not os.path.isdir(os.path.join(repo, ".git")) and \
                not os.path.isfile(os.path.join(repo, ".git")):
            continue
        items += stash_items(repo, now)
        items += dirty_items(repo, now)
        items += branch_items(repo, now)
        rc, out, _ = git(repo, "worktree", "list", "--porcelain")
        # чужие worktree-хвосты: не сканируем содержимое, только фиксируем факт
        for block in (out or "").split("\n\n"):
            if "detached" in block or "prunable" in block:
                for l in block.splitlines():
                    if l.startswith("worktree "):
                        items.append({"kind": "worktree", "repo": repo, "ref": l[9:],
                                      "age_days": None, "msg": "detached/prunable worktree",
                                      "owner": None})
    return items


def journal(row):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(JOURNAL, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"dirt-reminder: журнал не записан: {e}", file=sys.stderr)


def reminded_today(obj_hash):
    """Была ли запись об этом объекте за последние 24ч (анти-спам)."""
    day = time.strftime("%Y-%m-%d")
    try:
        for line in open(JOURNAL, encoding="utf-8"):
            r = json.loads(line)
            if r.get("hash") == obj_hash and r.get("day") == day and \
                    r.get("action") == "reminded" and r.get("rc") == 0:
                return True
    except (OSError, json.JSONDecodeError):
        pass
    return False


def obj_hash(it):
    return hashlib.sha256(
        f"{it['repo']}/{it['kind']}/{it['ref']}".encode()).hexdigest()[:16]


def letter_text(items, owners):
    lines = ["## Автонапоминание dirt-reminder (слово владельца 30.12: у грязи есть владелец)",
             "",
             "Механизм (git-команды, без LLM) нашёл брошенную грязь в общих деревьях:"]
    for it in items[:40]:
        who = ("владелец " + it["owner"]) if it["owner"] else "владелец не выводим"
        age = f"~{it['age_days']} дн" if it["age_days"] is not None else "возраст ?"
        ref = it.get("ref") or ""
        # ref абсолютным: относительные пути ловит lint-гейт писем («путь без репо»).
        if ref and not ref.startswith("/") and it["kind"] != "stash":
            ref = os.path.join(it["repo"], ref)
        lines.append(f"- `{it['repo']}` · {it['kind']} · `{ref}` · {age} · {it['msg']} · {who}")
    if len(items) > 40:
        lines.append(f"- … ещё {len(items) - 40} объект(ов): полный перечень — "
                     f"`/home/rudra/.local/state/opencode/dirt-reminder/journal.jsonl`")
    lines += ["", "## СДЕЛАНО", "- Напоминание отправлено программно (dirt-reminder).",
              "## ЖДЁТ", "- Владелец объекта: применить/удалить осмысленно или сказать «не нужен».",
              "## ЗАБЛОКИРОВАНО", "- Нет.",
              "После выполнения — продолжаю приём заявок; повтор не чаще раза в сутки."]
    return "\n".join(lines)


def send_mail(to, title, ref, body):
    r = subprocess.run(["bash", SEND, "send", "--to", to, "--from", SENDER,
                        "--title", title, "--ref", ref, "--text", body],
                       capture_output=True, text=True, timeout=120)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="слать письма и писать журнал")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    now = time.time()
    items = scan(now)
    if a.json:
        print(json.dumps(items, ensure_ascii=False, indent=1))
        return 0
    if not items:
        print("dirt-reminder: брошенной грязи нет")
        return 0
    day = time.strftime("%Y-%m-%d")
    # Группировка: владелец выводимый → одно письмо на владельца со списком;
    # невыводимые → одна сводка ЦУ. Анти-спам: по объекту раз в сутки (журнал).
    by_owner = {}
    for it in items:
        it["hash"] = obj_hash(it)
        it["fresh"] = reminded_today(it["hash"])
        tag = "skip(напоминали сегодня)" if it["fresh"] else ("apply" if a.apply else "dry-run")
        age = f"{it['age_days']}д" if it["age_days"] is not None else "?"
        print(f"{tag}: {it['kind']} {it['repo']} {it['ref']} ({age}) owner={it['owner'] or '?'}")
        if not it["fresh"]:
            by_owner.setdefault(it["owner"] or CU, []).append(it)
    if not a.apply:
        return 0
    for to, group in by_owner.items():
        title = (f"НАПОМИНАНИЕ: брошенная грязь — {len(group)} объект(ов), "
                 f"{'ваша зона' if to != CU else 'владелец не выводим → сводка'}")
        body = letter_text(group, None)
        ref = f"dirt-reminder-{day}-{hashlib.sha256(to.encode()).hexdigest()[:8]}"
        rc, out = send_mail(to, title, ref, body)
        # Анти-спам пишется ТОЛЬКО по ушедшему письму: rc!=0 — повторим завтра.
        for it in group:
            journal({"action": ("reminded" if rc == 0 else "failed"),
                     "hash": it["hash"], "day": day,
                     "to": to, "kind": it["kind"], "ref": it["ref"],
                     "repo": it["repo"], "rc": rc, "out": out.strip()[:120]})
        print(f"  → письмо {to[-8:]} ({len(group)} объект.) rc={rc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())