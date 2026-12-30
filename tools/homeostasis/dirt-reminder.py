#!/usr/bin/env python3
"""dirt-reminder — программная напоминалка про брошенную грязь (слово владельца
30.12: «у чужой грязи всегда есть владелец… напоминать программно, дёшево, без
LLM, привлекая git и копа»); доработка по cu-ic-dirt-feedback-1230.

Обход общих git-деревьев (git-команды, без LLM):
- залежавшиеся stash (по возрасту записи);
- грязные tracked-изменения и untracked-файлы (порог возраста файла);
- слитые/заброшенные ветки (ahead=0, старые) — в --apply удаляются
  `git branch -d` после проверки merged; неслитые — напоминание владельцу;
- detached/prunable worktree.

Атрибуция владельца (пока не выводимо, по порядку):
1) ses_* в тексте/имени ветки;
2) письма ship-mail (inbox/*/*.md заголовок/ref) — substring ветки/файла → from;
3) cmdlog/commands.jsonl — sid + команда с веткой/файлом;
4) словарь префиксов имён (rotator*→Ротатор/УАС, bf-*→Мастерская, hr-*→HR,
   skolar*/spells-*→Кафедра, lab-*→Лаборатория, tg-*/secrets*/dirt*→ИЦ, …);
5) слова peer-registry по названию.
Невыводимое → сводка ЦУ. Группировка: одно письмо на владельца (его список по
категориям) + короткая шапка ЦУ (сколько кому, сколько неразрешённых).
Анти-спам: раз в сутки на (объект, получатель); reminded — только при rc=0.

    dirt-reminder.py            # dry-run
    dirt-reminder.py --apply    # письма + удаление слитых + журнал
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
SENT = os.path.join(HOME, ".local", "share", "ship-mail", "sent.jsonl")
INBOX = os.path.join(HOME, ".local", "share", "ship-mail", "inbox")
CMDLOG = os.path.join(HOME, ".local", "state", "opencode", "cmdlog",
                      "commands.jsonl")
SEND = os.path.join(HOME, "dotfiles", "tools", "ship-mail", "ship-mail.sh")
SENDER = "ses_ece7b76c8ffeOkYZqZe38QbTVx"   # ИЦ — авто-отправитель механизма
CU = "ses_eceb23a71ffeJO9QnFou8VngZC"
STASH_MIN_DAYS = 3
DIRTY_MIN_MIN = 45
BRANCH_MIN_DAYS = 7
SITE = os.path.basename

# Словарь префиксов имён (конвенции веток/файлов; cu-ic-dirt-feedback-1230).
PREFIX_OWNERS = [
    (r"^rotator|rotator", "ses_e9884e4aeffe7okjn4f7RtavmG"),      # Ротатор/УАС
    (r"^bf-|\bbf-\d", "ses_eda56e1d3ffeyC6AIk1mwgxw1L"),          # Мастерская
    (r"^hr-", "ses_f0861c5c8ffeLEiG4jYqG1ij3z"),                   # Смотритель HR
    (r"^skolar|spells-|^bench", "ses_spe11s2026no7Chair01"),       # Кафедра/Школа
    (r"^lab-", "ses_ecaf0b603ffezygMvp7QG3Iq8h"),                 # Лаборатория
    (r"^tg-|^secrets|^dirt|^release-watch", SENDER),               # ИЦ
    (r"^aquilum|^owner-gate|^exfil|^session-clean|^daily-clean|^header-check",
     SENDER),                                                       # ИЦ
    (r"^qtile|^om-|^dunst|^rofi|^alacritty|^tmux|^bat($|-)|^btop|^nvim|^gtk",
     SENDER),                                                       # ИЦ (контуры)
    (r"^obsidian|servant", "ses_ea02cc0d8ffeFXUsAX9UeQWs2D"),     # Служитель
    (r"^mcode|^m-code", "ses_euCJx9F9ZX2JXm9SxwMKBfG"),           # Движки (M Code)
    (r"^tuios|^apps-", "ses_eKDfprGN0tGPmzJnQChkmOT"),            # Отдел приложений
    (r"^med|^sbornik|^permapark", "ses_d9a6c0283ffeIGjnK9sUkFdr7o"),  # ПП
]

_PREFIX_RX = [(re.compile(p), sid) for p, sid in PREFIX_OWNERS]


def git(repo, *args, timeout=30):
    try:
        r = subprocess.run(["git", "-C", repo] + list(args),
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired):
        return 1, "", "timeout"


def registry_sids():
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


def _owner_by_letters(needle, cutoff):
    """Владелец по письмам: substring в заголовке/ref → from (последние 60д)."""
    if not needle or not os.path.isdir(INBOX):
        return None
    try:
        for box in os.listdir(INBOX):
            bdir = os.path.join(INBOX, box)
            if not os.path.isdir(bdir):
                continue
            for name in os.listdir(bdir):
                p = os.path.join(bdir, name)
                try:
                    if os.path.getmtime(p) < cutoff or not name.endswith(".md"):
                        continue
                    head = open(p, encoding="utf-8", errors="ignore").read(2000)
                except OSError:
                    continue
                # Только заголовок+ref (шапка письма), НЕ тело: мои отчёты
                # перечисляют чужие пути и ложно делали владельцем ИЦ
                # (cu-ic-dirt-feedback-1230: Control-top «routing»).
                header = "\n".join(head.splitlines()[:14])
                if needle not in header:
                    continue
                m = re.search(r"^from:\s*(ses_[A-Za-z0-9]+)", header, re.M)
                if m and m.group(1) != SENDER:
                    return m.group(1)
                m = re.search(r"(ses_[A-Za-z0-9]{8,})", guard_ref(head))
                if m:
                    return m.group(1)
    except OSError:
        pass
    return None


def guard_ref(head):
    m = re.search(r"^to:\s*.*$", head, re.M)
    return head


def _owner_by_sent(needle):
    """Владелец по sent.jsonl: ref содержит substring → from (быстро, без inbox)."""
    if not needle or not os.path.exists(SENT):
        return None
    try:
        with open(SENT, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 2_500_000))
            blob = f.read().decode("utf-8", errors="ignore")
        for line in blob.splitlines():
            if needle in line:
                try:
                    r = json.loads(line)
                    if r.get("from"):
                        return r["from"]
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return None


def _owner_by_cmdlog(needle):
    """Владелец по cmdlog: sid + команда, содержащая ветку/файл."""
    if not needle or not os.path.exists(CMDLOG):
        return None
    try:
        with open(CMDLOG, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 2_500_000))
            blob = f.read().decode("utf-8", errors="ignore")
        for line in blob.splitlines():
            if needle in line:
                try:
                    r = json.loads(line)
                    if r.get("sid"):
                        return r["sid"]
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return None


def branch_owner_by_git(repo, branch):
    """Владелец ветки по git-истории: автор коммитов из ses_*-почты/имени
    (git config пользователя не различает сессий; ищем в сообщениях коммитов
    имя ветки/ref в переписке — иначе None)."""
    rc, out, _ = git(repo, "log", f"origin/main..{branch}", "--format=%s%n%b",
                     "-20")
    if rc != 0 or not out:
        return None
    m = re.search(r"ses_[A-Za-z0-9]{8,}", out)
    return m.group(0) if m else None


def attribute(text, branch=""):
    """Владелец объекта: ses_* → письма → cmdlog → префиксы → peer-registry."""
    blob = f"{text} {branch}"
    m = re.search(r"ses_[A-Za-z0-9]{8,}", blob)
    if m:
        return m.group(0)
    # кандидат-«игла» — имя ветки или путь
    needles = [x for x in re.findall(r"task/[\w.-]+|[\w./-]+\.\w{1,6}", blob)
               if len(x) > 4][:3]
    cutoff = time.time() - 60 * 86400
    for nd in needles:
        sid = _owner_by_letters(nd, cutoff) or _owner_by_sent(nd) or \
            _owner_by_cmdlog(nd)
        # Самопривязка запрещена: ИЦ (SENDER) — тот, кто СКАНИРУЕТ и цитирует
        # refs в своих отчётах/командах; его присутствие в письмах/cmdlog —
        # не владение (дефект 30.12: 3 объекта ложно ушли ИЦ).
        if sid and sid == SENDER and "ses_" not in nd:
            continue
        if sid:
            return sid
    for rx, sid in _PREFIX_RX:
        if rx.search(branch or text):
            return sid
    # stash-сообщения: «SB: …» → СБ; «tree-cop: …»/«vendor-amd» → Ротатор/УАС;
    # «mcode»/«shiny-wolf» → Движки; «custodian» → Смотритель ДВ-Хаб
    # (cu-ack-ic-dirt-v2-1230: stash волта — по сообщениям).
    low0 = (branch or text).lower()
    if re.search(r"\bsb\s*[:—-]|служба безопасности", low0):
        return "ses_e8UjUKqF812mPjPYs0AfEoo"
    if "tree-cop" in low0 or "vendor-amd" in low0:
        return "ses_e9884e4aeffe7okjn4f7RtavmG"
    if re.search(r"\bmcode\b|shiny-wolf|shiny wolf", low0):
        return "ses_euCJx9F9ZX2JXm9SxwMKBfG"
    if "custodian" in low0:
        return "ses_ea5bee799ffes5WDriyP61xyB5"
    low = blob.lower()
    STOP = {"control", "routing", "session", "manifest", "security", "project",
            "review", "check", "health", "model", "vault", "agent", "agents",
            "сектор", "отдел", "служба", "центр", "сессия", "координатор",
            "открытый", "проект", "файл", "таск", "мастер", "ворк", "область"}
    for sid, label in registry_sids():
        words = [w for w in re.findall(r"[A-Za-zА-Яа-яЁё]{5,}", label.lower())
                 if w not in STOP]
        if words and any(w in low for w in words):
            return sid
    return None


# --- сканирование --------------------------------------------------------------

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
                      "msg": f"грязный ({code})",
                      "owner": attribute(path, path)})
    return items


def branch_items(repo, now):
    rc, cur, _ = git(repo, "branch", "--show-current")
    cur = cur.strip()
    rc, out, _ = git(repo, "for-each-ref",
                     "--format=%(refname:short)|%(committerdate:unix)|%(upstream:track)",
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
            continue
        age_d = (now - int(ts)) / 86400.0
        if age_d < BRANCH_MIN_DAYS:
            continue
        # Слитая = все коммиты ветки — предки origin/main (надёжнее track:
        # «ahead 0/gone» лгал при squash-мержах и отсутствии upstream).
        rc2, cnt, _ = git(repo, "rev-list", "--count", f"origin/main..{name}")
        merged = rc2 == 0 and cnt.strip() == "0"
        owner = attribute("", name) or branch_owner_by_git(repo, name)
        items.append({"kind": "branch", "repo": repo, "ref": name,
                      "age_days": round(age_d, 1), "merged": bool(merged),
                      "msg": ("слитая ветка" if merged else "неслитая ветка") +
                             f" ({track.strip() or 'без upstream'})",
                      "owner": owner})
    return items


def _shared_checkout_stale(repo):
    """Общий checkout на старой ветке (своя ветка != main, далеко позади,
    чужая грязь) — тот же класс, что был у dotfiles до main-sync."""
    rc, cur, _ = git(repo, "branch", "--show-current")
    cur = cur.strip()
    if not cur or cur in ("main", "master"):
        return False
    rc, behind, _ = git(repo, "rev-list", "--count", f"HEAD..origin/main")
    return rc == 0 and behind.strip().isdigit() and int(behind) > 30


def scan(now):
    items = []
    for repo in TREES:
        if not os.path.isdir(os.path.join(repo, ".git")) and \
                not os.path.isfile(os.path.join(repo, ".git")):
            continue
        shared_stale = _shared_checkout_stale(repo)
        items += stash_items(repo, now)
        items += dirty_items(repo, now)
        if shared_stale:
            # Весь dirty репо — один класс «общий checkout на старой ветке»:
            # не адресуем 80 файлов владельцам по одному (решение ЦУ
            # cu-ack-ic-dirt-v2-1230), одна строка ЦУ.
            for it in items:
                if it["kind"] == "dirty" and it["repo"] == repo:
                    it["kind"] = "shared-checkout-stale"
                    it["owner"] = None
        items += branch_items(repo, now)
        rc, out, _ = git(repo, "worktree", "list", "--porcelain")
        for block in (out or "").split("\n\n"):
            if "detached" in block or "prunable" in block:
                for l in block.splitlines():
                    if l.startswith("worktree "):
                        items.append({"kind": "worktree", "repo": repo,
                                      "ref": l[9:], "age_days": None,
                                      "msg": "detached/prunable worktree",
                                      "owner": None})
    return items


def journal(row):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(JOURNAL, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"dirt-reminder: журнал не записан: {e}", file=sys.stderr)


def reminded_today(obj_hash, to):
    day = time.strftime("%Y-%m-%d")
    try:
        for line in open(JOURNAL, encoding="utf-8"):
            r = json.loads(line)
            if r.get("hash") == obj_hash and r.get("day") == day and \
                    r.get("to") == to and r.get("action") == "reminded" and \
                    r.get("rc") == 0:
                return True
    except (OSError, json.JSONDecodeError):
        pass
    return False


def obj_hash(it):
    return hashlib.sha256(
        f"{it['repo']}/{it['kind']}/{it['ref']}".encode()).hexdigest()[:16]


KIND_TITLES = {"stash": "stash", "dirty": "грязные файлы",
               "branch": "ветки", "worktree": "worktree"}


def rows_for(items):
    lines = []
    for it in items[:40]:
        who = ("владелец " + it["owner"]) if it["owner"] else "владелец не выводим"
        age = f"~{it['age_days']} дн" if it["age_days"] is not None else "возраст ?"
        ref = it.get("ref") or ""
        if ref and not ref.startswith("/") and it["kind"] != "stash":
            ref = os.path.join(it["repo"], ref)
        lines.append(f"- `{it['repo']}` · {it['kind']} · `{ref}` · {age} · "
                     f"{it.get('msg', '')} · {who}")
    if len(items) > 40:
        lines.append(f"- … ещё {len(items) - 40} объект(ов): полный перечень — "
                     f"`/home/rudra/.local/state/opencode/dirt-reminder/journal.jsonl`")
    return lines


def letter_owner(items):
    lines = ["## Автонапоминание dirt-reminder (слово владельца 30.12: у грязи есть владелец)",
             "", "Механизм (git-команды, без LLM) нашёл брошенную грязь в вашей зоне:"]
    for kind in ("stash", "dirty", "branch", "worktree"):
        grp = [it for it in items if it["kind"] == kind]
        if grp:
            lines.append(f"### {KIND_TITLES[kind]} ({len(grp)})")
            lines += rows_for(grp)
    lines += ["", "## СДЕЛАНО", "- Напоминание отправлено программно (dirt-reminder).",
              "## ЖДЁТ", "- Владелец: применить/удалить осмысленно или сказать «не нужен».",
              "## ЗАБЛОКИРОВАНО", "- Нет.",
              "После выполнения — продолжаю приём заявок; повтор не чаще раза в сутки."]
    return "\n".join(lines)


def letter_cu(unresolved, per_owner, deleted, old_to_krk, owned_report):
    """Короткая сводка ЦУ (cu-ic-dirt-feedback-1230): агрегат по репо/виду +
    топ-10 по возрасту; полный список — в журнале; >30д без владельца → КРК
    (строка «N старых объектов ушло в КРК»)."""
    lines = ["## Сводка dirt-reminder для ЦУ (слово владельца 30.12)",
             "",
             f"Удалено слитых веток: {deleted}. Написано владельцам: "
             f"{sum(owned_report.values())} объект(ов) → {len(owned_report)} сессий "
             f"({' · '.join(f'{sid[-8:]}—{n}' for sid, n in sorted(owned_report.items(), key=lambda x: -x[1]))}).",
             f"В КРК (старше 30 дн, без владельца): {old_to_krk} объект(ов) — список в "
             f"`/home/rudra/.local/state/opencode/dirt-reminder/krk-old.jsonl`.",
             f"Неразрешённых (в возрасте ≤30 дн): {len(unresolved)}."]
    # агрегат по репо/виду
    agg = {}
    for it in unresolved:
        key = (SITE(it["repo"]), it["kind"])
        a = agg.setdefault(key, [0, 0.0])
        a[0] += 1
        a[1] = max(a[1], it.get("age_days") or 0)
    if agg:
        lines.append("### Агрегат по репо/виду (старш. возраст)")
        for (repo, kind), (cnt, mx) in sorted(agg.items(), key=lambda x: -x[1][1]):
            lines.append(f"- {repo} · {kind}: {cnt} объект(ов), старш. {mx:.0f} дн")
    # топ-10 по возрасту
    top = sorted(unresolved, key=lambda it: -(it.get("age_days") or 0))[:10]
    if top:
        lines.append("### Топ-10 по возрасту (полный список — журнал)")
        for it in top:
            ref = it.get("ref") or ""
            if ref and not ref.startswith("/") and it["kind"] != "stash":
                ref = os.path.join(it["repo"], ref)
            lines.append(f"- `{it['repo']}` · {it['kind']} · `{ref}` · "
                         f"~{it.get('age_days') or 0:.0f} дн")
    lines += ["", "## СДЕЛАНО", "- Обход и рассылка выполнены программно (dirt-reminder).",
              "## ЖДЁТ", "- ЦУ/КРК: разбор по спискам (журнал, krk-old).",
              "## ЗАБЛОКИРОВАНО", "- Нет.",
              "После выполнения — продолжаю приём заявок."]
    return "\n".join(lines)


def send_mail(to, title, ref, body):
    """Через --file (не --text): бэктики/`$(…)` в теле оболочка бы вырезала
    (дефект 30.12: сводка rc=2 из-за искажённого --text)."""
    import tempfile
    fd, path = tempfile.mkstemp(prefix="dirt-", suffix=".md",
                                dir="/tmp/opencode")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        r = subprocess.run(["bash", SEND, "send", "--to", to, "--from", SENDER,
                            "--title", title, "--ref", ref, "--file", path],
                           capture_output=True, text=True, timeout=120)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="слать письма, удалять слитые")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    now = time.time()
    items = scan(now)
    for it in items:
        it["hash"] = obj_hash(it)
    if a.json:
        print(json.dumps(items, ensure_ascii=False, indent=1))
        return 0
    if not items:
        print("dirt-reminder: брошенной грязи нет")
        return 0

    day = time.strftime("%Y-%m-%d")
    deleted = 0
    # 3) слитые ветки старше порога — удалить (после проверки merged).
    for it in [x for x in items if x["kind"] == "branch" and x.get("merged")]:
        if not a.apply:
            print(f"dry-run: удалить слитую ветку {it['ref']} — проверится при apply")
            continue
        rc, out, err = git(it["repo"], "branch", "-d", it["ref"])
        if rc == 0:
            deleted += 1
            journal({"action": "branch-deleted", "hash": it["hash"],
                     "day": day, "repo": it["repo"], "ref": it["ref"],
                     "owner": it["owner"], "rc": 0})
            print(f"apply: слитая ветка {it['ref']} — удалена")
        else:
            # Занята worktree/не полностью слита — не наша: пометить, не спорить.
            journal({"action": "branch-delete-skipped",
                     "hash": it["hash"], "day": day, "repo": it["repo"],
                     "ref": it["ref"], "rc": rc,
                     "out": (err or out).strip().splitlines()[0][:160]})
            it["merged"] = False  # остаётся в живом списке (напоминание)
            print(f"apply: {it['ref']} — пропуск: "
                  f"{(err or out).strip().splitlines()[0][:90] if (err or out).strip() else 'нет вывода'}")

    live = [it for it in items
            if not (it["kind"] == "branch" and it.get("merged"))]
    # >30 дн и без владельца — в КРК (weekly hygiene-trash), не в шум ЦУ
    old_cut = [it for it in live
               if not it["owner"] and (it.get("age_days") or 0) > 30
               and it["kind"] != "shared-checkout-stale"]
    old_hashes = {it["hash"] for it in old_cut}
    live = [it for it in live if it["hash"] not in old_hashes]
    if a.apply and old_cut:
        os.makedirs(STATE, exist_ok=True)
        with open(os.path.join(STATE, "krk-old.jsonl"), "w", encoding="utf-8") as f:
            for it in old_cut:
                f.write(json.dumps({"repo": it["repo"], "kind": it["kind"],
                                    "ref": it["ref"], "age_days": it["age_days"]},
                                   ensure_ascii=False) + "\n")
    unresolved = [it for it in live if not it["owner"]]
    per_owner = {}
    for it in live:
        if it["owner"]:
            per_owner.setdefault(it["owner"], []).append(it)

    # 2) письма по владельцам + короткая сводка ЦУ.
    for sid, group in per_owner.items():
        fresh = [it for it in group if not reminded_today(it["hash"], sid)]
        tag = "apply" if a.apply else "dry-run"
        print(f"{tag}: владелец {sid[-8:]} — объектов {len(group)}, к напоминанию {len(fresh)}")
        if not a.apply or not fresh:
            continue
        title = f"НАПОМИНАНИЕ: брошенная грязь в вашей зоне ({len(fresh)} объект.)"
        hh = time.strftime("%H%M")
        ref = (f"dirt-reminder-{day}-{hh}-"
               f"{hashlib.sha256(sid.encode()).hexdigest()[:8]}")
        rc, out = send_mail(sid, title, ref, letter_owner(fresh))
        for it in fresh:
            journal({"action": ("reminded" if rc == 0 else "failed"),
                     "hash": it["hash"], "day": day, "to": sid,
                     "kind": it["kind"], "ref": it["ref"], "repo": it["repo"],
                     "rc": rc, "out": out.strip()[:120]})
        print(f"  → письмо {sid[-8:]} rc={rc}")

    cu_fresh = [it for it in unresolved if not reminded_today(it["hash"], CU)]
    owned_n = sum(len(g) for g in per_owner.values())
    print(f"{'apply' if a.apply else 'dry-run'}: ЦУ сводка — неразрешённых "
          f"{len(unresolved)}, к отправке {len(cu_fresh)}; по владельцам "
          f"{owned_n}")
    if a.apply and (cu_fresh or per_owner or deleted):
        title = (f"dirt-reminder сводка: владельцам {owned_n} "
                 f"объект(ов), неразрешённых {len(unresolved)}, удалено веток {deleted}")
        ref = f"dirt-reminder-cu-{day}-{time.strftime('%H%M')}"
        owned_report = {k: len(v) for k, v in per_owner.items()}
        body = letter_cu(unresolved, owned_report, deleted, len(old_cut),
                         owned_report)
        rc, out = send_mail(CU, title, ref, body)
        print(f"  → сводка ЦУ rc={rc}")
        for it in unresolved:
            journal({"action": ("reminded" if rc == 0 else "failed"),
                     "hash": it["hash"], "day": day, "to": CU,
                     "kind": it["kind"], "ref": it["ref"], "repo": it["repo"],
                     "rc": rc, "out": out.strip()[:120]})
    return 0


if __name__ == "__main__":
    sys.exit(main())