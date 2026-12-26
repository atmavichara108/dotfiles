#!/usr/bin/env python3
"""wake — зов сессии с предпроверкой (Р-031).

Зов = POST /api/session/<id>/prompt с текстом о письме. Без слепых
повторов: перед зовом предпроверка —
  1. сессия жива (GET /api/session/<id> — 200);
  2. агент резолвится в проекте сессии (.opencode/agent/<agent>.md);
  3. нет активного хода (time.busy > time.idle — ход открыт; поле updated не
     годится: финальный исход пишется после idle, дефект cu-fix-wake-busy-1226);
  4. rate-limit: один зов на SID за 900 секунд (state на диске).
Не прошёл предпроверку → отказ + инцидент в журнал (НЕ слепой повтор).
Журнал меты-only: ~/.local/state/opencode/wake/journal.jsonl
(ts, sid, ok/skip-refuse, причина, длина текста — без тела и секретов).

Использование:
  python3 wake.py <sessionID> --text "..."   # зов с явным текстом
  python3 wake.py <sessionID> --file PATH    # текст из файла
  python3 wake.py --status                   # rate-limit состояние

Коды: 0 отправлен · 1 отказ (предпроверка/лимит) · 2 usage/API.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

ENDPOINT = os.environ.get("OPENCODE_ENDPOINT", "http://127.0.0.1:49374")
SERVICE_JSON = os.path.expanduser("~/.config/opencode/service.json")
GLOBAL_AGENT_DIR = os.path.expanduser("~/.config/opencode/agent")
PEER_REGISTRY = os.path.expanduser(
    "~/Projects/OpenCode-Vault/04-Memory/peer-registry.md")
WAKE_DIR = os.path.expanduser("~/.local/state/opencode/wake")
JOURNAL = os.path.join(WAKE_DIR, "journal.jsonl")
RATELIMIT = int(os.environ.get("WAKE_RATELIMIT_SEC", "900"))
RATELIMIT_MAX = int(os.environ.get("WAKE_RATELIMIT_MAX_SEC", "21600"))


def _backoff(n):
    """Экспоненциальный бэкофф повторов одного и того же набора писем:
    15м → 30м → 1ч → 2ч → 4ч → 6ч (потолок). Сессия, которая не читает
    ящик, получает редкие напоминания, а не спам каждые 15 минут."""
    return min(RATELIMIT * (2 ** max(0, n - 1)), RATELIMIT_MAX)
# Реестр ожиданий: путь задаётся явно — wake.py не зависит от cwd сессии.
WAITS_PY = os.environ.get("SHIP_MAIL_WAITS_PY") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "waits.py")


def die(msg, code=2):
    print(f"wake: {msg}", file=sys.stderr)
    sys.exit(code)


def journal(row):
    row = dict(row)
    row.setdefault("ts", int(time.time()))
    import fcntl
    path = os.path.join(WAKE_DIR, "journal.jsonl")  # путь от WAKE_DIR (тесты)
    os.makedirs(WAKE_DIR, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:  # NUL-байт от concurrent-write
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    return


def consuming(sid, box, fresh_min=120):
    """Линия проверяемо потребляет канал? (канон Р-116: пинг только потребляющей).
    Свежесть — по последнему прочитанному письму; если прочитанного никогда,
    линия не потребляет (безголевая сессия)."""
    rd = os.path.join(box, "read")
    if not os.path.isdir(rd):
        return False
    newest = 0
    for name in os.listdir(rd):
        path = os.path.join(rd, name)
        if os.path.isfile(path):
            newest = max(newest, int(os.path.getmtime(path)))
    return newest > 0 and (time.time() - newest) < fresh_min * 60


def headers():
    try:
        tok = json.load(open(SERVICE_JSON, encoding="utf-8")).get("password", "")
    except Exception:  # noqa: BLE001
        die("нет service.json — токен недоступен")
    return {"Authorization":
            "Basic " + base64.b64encode(f"opencode:{tok}".encode()).decode(),
            "Content-Type": "application/json"}


def projects_index():
    req = urllib.request.Request(ENDPOINT + "/api/project", headers=headers())
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read().decode())
    d = d.get("data", d) if isinstance(d, dict) else d
    return {p.get("id"): p.get("canonical") for p in d if isinstance(p, dict)}


def _registry_agent(sid):
    """Соглашение имени агента из peer-registry (мягкий fallback, не истина)."""
    try:
        for line in open(PEER_REGISTRY, encoding="utf-8"):
            if sid not in line:
                continue
            cells = [c.strip() for c in line.split("|")]
            if len(cells) < 3:
                return None
            agent = re.sub(r"\*\*|\[\[|\]\]", "", cells[2] or "")
            return agent.strip() or None
    except OSError:
        return None
    return None


INBOX_DIR = os.path.expanduser("~/.local/share/ship-mail/inbox")
FORWARD_ARCHIVE = os.path.expanduser("~/.local/state/ship-mail/forward-archive")


def find_successor(sid):
    """Преемник мёртвого адреса из peer-registry (УАС 03.12): строка, где
    упомянут sid, содержит и другой ses_ (новая сессия после 404)."""
    try:
        for line in open(PEER_REGISTRY, encoding="utf-8"):
            if sid not in line:
                continue
            others = [s for s in re.findall(r"ses_[A-Za-z0-9]+", line)
                      if s != sid]
            if others:
                return others[0]
    except OSError:
        return None
    return None


def _und_path():
    return os.path.join(WAKE_DIR, "undeliverable.json")


def _und_load():
    try:
        return json.load(open(_und_path(), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _und_save(state):
    os.makedirs(WAKE_DIR, exist_ok=True)
    path = _und_path()
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def _sweep_state():
    path = os.path.join(WAKE_DIR, "sweep-state.json")
    try:
        return json.load(open(path, encoding="utf-8")), path
    except Exception:  # noqa: BLE001
        return {}, path


def _read_count(box):
    rd = os.path.join(box, "read")
    try:
        return len([f for f in os.listdir(rd) if f.endswith(".md")])
    except OSError:
        return 0


def check_deleted_without_ack(sid, box, n_now):
    """Дефект 03.12 (УАС): получатель удалял письма rm вместо ack —
    ящик таял молча, ack-записей нет. Признак: писем стало меньше, а
    read/ не вырос. Одна строка в журнал делает дефект видимым сразу."""
    state, path = _sweep_state()
    e = state.get(sid) or {}
    prev_n = e.get("last_n")
    prev_read = int(e.get("last_read", 0))
    read_now = _read_count(box)
    if prev_n is not None and n_now < prev_n and read_now <= prev_read:
        journal({"ts": int(time.time()), "sid": sid,
                 "result": "deleted-without-ack", "unread": n_now,
                 "prev_unread": prev_n, "read_now": read_now,
                 "read_prev": prev_read})
        print(f"wake-sweep: {sid} — писем {n_now} из {prev_n}, read не вырос "
              f"({prev_read}→{read_now}): УДАЛЕНИЕ БЕЗ ACK")
    state[sid] = {"last_n": n_now, "last_read": read_now}
    os.makedirs(WAKE_DIR, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(path + ".tmp", path)


def handle_undeliverable(sid, box, reason):
    """404-ящик: после 3 отказов — переадресация преемнику по реестру
    (копия в его ящик, оригиналы в box/forwarded/) или метка orphan.
    НИЧЕГО не удаляется; отчёт — один раз (notified)."""
    state = _und_load()
    e = state.get(sid) or {"refusals": 0}
    e["refusals"] = int(e.get("refusals", 0)) + 1
    if e["refusals"] >= 3 and not e.get("handled"):
        letters = sorted(f for f in os.listdir(box)
                         if f.endswith(".md") and os.path.isfile(
                             os.path.join(box, f)))
        succ = find_successor(sid)
        if succ:
            dst = os.path.join(INBOX_DIR, succ)
            os.makedirs(dst, mode=0o700, exist_ok=True)
            fwd_dir = os.path.join(box, "forwarded")
            os.makedirs(fwd_dir, mode=0o700, exist_ok=True)
            archive = os.path.join(FORWARD_ARCHIVE, sid)
            os.makedirs(archive, mode=0o700, exist_ok=True)
            for f in letters:
                shutil.copy2(os.path.join(box, f), os.path.join(dst, f))
                shutil.copy2(os.path.join(box, f), os.path.join(archive, f))
                os.replace(os.path.join(box, f), os.path.join(fwd_dir, f))
            e["successor"] = succ
            e["forwarded"] = len(letters)
            journal({"ts": int(time.time()), "sid": sid,
                     "result": "forwarded", "successor": succ,
                     "count": len(letters), "reason": reason[:120]})
            print(f"wake-sweep: {sid} — {len(letters)} писем переадресовано "
                  f"преемнику {succ} (оригиналы в forwarded/)")
        else:
            e["orphan"] = True
            e["notified"] = True
            journal({"ts": int(time.time()), "sid": sid,
                     "result": "orphan", "unread": len(letters),
                     "reason": reason[:120]})
            print(f"wake-sweep: {sid} — преемника нет, {len(letters)} писем "
                  f"помечены orphan (не удаляются)")
        e["handled"] = True
    state[sid] = e
    _und_save(state)


def dead_addrs():
    """Адреса, помеченные мёртвыми в peer-registry (СЛОВО ВЛАДЕЛЬЦА 18.11).

    КОРЕНЬ (inc. meta-wake-loop-20261116 + «почему письмо не пришло» 18.11):
    API не видит смерти — сессия с исчерпанной квотой модели отвечает 200 и
    preflight её пропускает, тогда как она не может прочитать письмо. Петля
    «непрочитано → зов → квота → опять непрочитано» шла 2016 раз за 6 дней.
    Реестр — единственный источник, который об этом знает: строка
    «Мёртвый адрес: <sid>» (блок peer-registry, см. строки 53-57).
    НЕ будим такие адреса — письмо остаётся в ящике, зов в журнал не идёт.
    """
    dead = set()
    try:
        text = open(PEER_REGISTRY, encoding="utf-8").read()
    except OSError:
        return dead
    for line in text.splitlines():
        # Формат строки: «2. **Мёртвый адрес:** <sid> — ...» (markdown-жирный).
        m = re.search(r"[Мм]ёртв\w*\s+адрес[^\s:]*\**\s*:\**\s*(ses_[A-Za-z0-9]+)",
                      line)
        if m:
            dead.add(m.group(1))
    return dead


def busy_gate(t):
    """Гейт занятости сессии по time-полям (дефект cu-fix-wake-busy-1226).

    Занята ⇔ ход открылся после последнего завершённого: busy > idle.
    Поле updated НЕ годится как критерий: финальный исход пишется ПОСЛЕ idle,
    поэтому старая логика (upd > idl) читала любую завершившуюся сессию
    «занятой» — сессии переставали будиться. Запасной критерий (busy/idl
    недоступны): updated новее idle и свежее 90с — ход ещё пишет исход.
    """
    t = t or {}
    busy, idl = t.get("busy") or 0, t.get("idle") or 0
    upd = t.get("updated") or t.get("created") or 0
    if busy and idl and busy > idl:
        return False, "session busy (active turn) — не зовём"
    if not (busy and idl) and upd and idl and upd > idl and \
            (time.time() * 1000 - upd) < 90_000:
        return False, "session busy (по updated, запасной критерий) — не зовём"
    return True, ""


def preflight(sid):
    """-> (ok: bool, reason: str, session_data)"""
    req = urllib.request.Request(f"{ENDPOINT}/api/session/{sid}",
                                 headers=headers())
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return False, f"session not alive (HTTP {e.code})", None
    except Exception as e:  # noqa: BLE001
        return False, f"api fail: {type(e).__name__}", None
    d = d.get("data", d) if isinstance(d, dict) else d
    agent = d.get("agent")
    pid = d.get("projectID", "")
    canonical = projects_index().get(pid)
    agent_note = ""
    if agent:
        # Два слоя адресации: сначала агент проекта, потом общий слой.
        # Не нашли — НЕ отказываем сессии: письмо остаётся в ящике, метка идёт
        # в журнал (инцидент «молчащие отделы» 2026-11-05).
        layers = []
        if canonical:
            layers.append(os.path.join(canonical, ".opencode/agent", f"{agent}.md"))
        layers.append(os.path.join(GLOBAL_AGENT_DIR, f"{agent}.md"))
        reg_agent = _registry_agent(sid)
        if reg_agent and reg_agent != agent:
            # Соглашения имён из реестра адресов — мягкий fallback, не тихий отказ.
            if canonical:
                layers.append(os.path.join(canonical, ".opencode/agent",
                                           f"{reg_agent}.md"))
            layers.append(os.path.join(GLOBAL_AGENT_DIR, f"{reg_agent}.md"))
        if not any(os.path.exists(p) for p in layers):
            agent_note = (f"agent {agent} not resolvable in project/common/registry "
                          f"— письмо оставлено в ящике")
            if reg_agent and reg_agent != agent:
                agent_note += f"; registry suggests {reg_agent}"
            d["agent_note"] = agent_note
        else:
            d["agent_layer"] = ("project" if canonical and os.path.exists(
                os.path.join(canonical, ".opencode/agent", f"{agent}.md"))
                else "common")
    ok, why = busy_gate(d.get("time") or {})
    if not ok:
        return False, why, d
    return True, "", d


def _ratelimit_state():
    state_file = os.path.join(WAKE_DIR, "ratelimit.json")
    try:
        state = json.load(open(state_file, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        state = {}
    return state, state_file


def rate_limited(sid, unread_set=""):
    """Лимит повтора ТОГО ЖЕ состояния ящика, не слепая пауза SID.

    Дефект 03.12 (владелец: «сессии простаивают»): слепой 900с на SID
    глушил уведомление о НОВОМ письме (ЦУ ждал 589с). Теперь: если набор
    писем изменился — зов идёт сразу; пауза действует только на повтор
    того же набора. Отметка ставится ТОЛЬКО после успешного зова
    (mark_wake) — неудача не съедает окно.
    """
    state, _ = _ratelimit_state()
    entry = state.get(sid)
    if isinstance(entry, dict):
        last = int(entry.get("ts", 0))
        prev_set = entry.get("set", "")
        n = int(entry.get("n", 1))
    else:  # совместимость со старым форматом (int ts)
        last, prev_set, n = int(entry or 0), "", 1
    if unread_set and unread_set != prev_set:
        return False, 0  # новое письмо — пауза не действует
    wait = _backoff(n) - (time.time() - last)
    if wait > 0:
        return True, int(wait)
    return False, 0


def mark_wake(sid, unread_set=""):
    """Зафиксировать успешный зов: ts + набор писем (для rate_limited)."""
    state, state_file = _ratelimit_state()
    prev = state.get(sid)
    if isinstance(prev, dict) and unread_set and prev.get("set") == unread_set:
        n = int(prev.get("n", 1)) + 1  # тот же набор — следующий бэкофф
    else:
        n = 1
    state[sid] = {"ts": int(time.time()), "set": unread_set, "n": n}
    os.makedirs(WAKE_DIR, exist_ok=True)
    with open(state_file + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(state_file + ".tmp", state_file)


def autoping_step():
    """Шаг пробуждения: просроченные ожидания сами пингуют адресатов.

    Механизм, не дисциплина (спека Бизнес-школы ic-waits-in-wake-cycle-20261107,
    слово владельца: «корабль должен работать как часы»). Письмо шлёт
    waits.py autoping через ship-mail (единственный транспорт, Р-028),
    кулдаун — один пинг на строку за цикл ТТЛ. В журнал — только счётчики.
    """
    try:
        r = subprocess.run(
            [sys.executable, WAITS_PY, "autoping"],
            capture_output=True, text=True, timeout=120)
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("AUTOPING")]
        summary = next((ln for ln in reversed(lines) if ln.startswith("AUTOPING:")), "")
        if summary:
            print(f"wake-sweep: {summary}")
        if r.returncode != 0:
            journal({"ts": int(time.time()), "result": "autoping-fail",
                     "reason": f"rc={r.returncode}"})
            return
        if summary:
            journal({"ts": int(time.time()), "result": "autoping",
                     "summary": summary})
    except Exception as e:  # noqa: BLE001
        journal({"ts": int(time.time()), "result": "autoping-error",
                 "reason": type(e).__name__})


def main(argv):
    if "--status" in argv:
        state_file = os.path.join(WAKE_DIR, "ratelimit.json")
        try:
            state = json.load(open(state_file, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            state = {}
        now = time.time()
        for sid, entry in sorted(state.items()):
            ts = entry.get("ts", 0) if isinstance(entry, dict) else entry
            left = int(RATELIMIT - (now - ts))
            print(f"{sid}: {'готов' if left <= 0 else f'пауза {left}с'}")
        und = _und_load()
        if und:
            print("-- недоставленные ящики (видимы, не теряются) --")
            for sid, e in sorted(und.items()):
                tail = ""
                if e.get("successor"):
                    tail = f" → переадресовано {e.get('forwarded', 0)} писем {e['successor']}"
                elif e.get("orphan"):
                    tail = " → orphan (преемника нет, письма в ящике)"
                print(f"{sid}: отказов {e.get('refusals', 0)}{tail}")
        return 0
    if "--sweep" in argv:
        # Шаг 0 — ожидания: просроченная строка сама пингует адресата письмом
        # (механизм, не дисциплина; спека ic-waits-in-wake-cycle-20261107).
        # В журнал идут только счётчики: тело письма в журнал не попадает.
        autoping_step()
        # Слаженность без человека: у кого в ящике непрочитанные письма —
        # тех зовём (те же предпроверки и лимит), текст нейтральный.
        home = INBOX_DIR
        woken = 0
        dead = dead_addrs()  # реестр говорит «мёртв» → письмо в ящике, зова нет
        if os.path.isdir(home):
            for sid in sorted(os.listdir(home)):
                box = os.path.join(home, sid)
                if not os.path.isdir(box):
                    continue
                if sid in dead:
                    n = len([f for f in os.listdir(box)
                             if f.endswith(".md") and os.path.isfile(
                                 os.path.join(box, f))])
                    if n:
                        journal({"ts": int(time.time()), "sid": sid,
                                 "result": "refused",
                                 "reason": "адрес мёртв по peer-registry — "
                                           "письмо в ящике, зов не будит",
                                 "unread": n})
                        print(f"wake-sweep: {sid} {n} писем, адрес мёртв по "
                              f"реестру — пропуск (письмо в ящике)")
                    continue
                n = len([f for f in os.listdir(box)
                         if f.endswith(".md") and os.path.isfile(
                             os.path.join(box, f))])
                check_deleted_without_ack(sid, box, n)
                if n == 0:
                    continue
                ok, reason, sess = preflight(sid)
                if not ok:
                    journal({"ts": int(time.time()), "sid": sid,
                             "result": "refused", "reason": reason,
                             "unread": n})
                    print(f"wake-sweep: {sid} {n} писем, но ОТКАЗ: {reason}")
                    if "not alive" in reason or "404" in reason:
                        handle_undeliverable(sid, box, reason)
                    continue
                # Р-116 уточнена словом владельца 2026-11-11 (завал 61 письмо
                # у живой линии, зов был удержан — канал встал): consuming()
                # больше не отсекает зов живой линии. Порядок: сначала
                # preflight (мёртвую не зовём), затем зов живой линии
                # независимо от свежести read — живая обязана разгрести
                # ящик; consuming() остаётся телеметрией в журнале.
                if not consuming(sid, box):
                    journal({"ts": int(time.time()), "sid": sid,
                             "result": "stale-consumer", "reason": "read несвежий, зов всё равно идёт (Р-116/Р-122)",
                             "unread": n})
                first = sorted(f for f in os.listdir(box)
                               if f.endswith(".md") and os.path.isfile(
                                   os.path.join(box, f)))
                set_key = "\n".join(first)
                limited, left = rate_limited(sid, set_key)
                if limited:
                    journal({"ts": int(time.time()), "sid": sid,
                             "result": "limited", "reason": f"пауза {left}с",
                             "unread": n})
                    print(f"wake-sweep: {sid} {n} писем, лимит ({left}с)")
                    continue
                letter = first[0] if first else ""
                tail = (f" Первое письмо: {letter}." if letter else "")
                text = (f"ship-mail: у тебя {n} непрочитанных писем в ящике."
                        f" Прочти первым шагом хода (ship-mail.sh inbox), "
                        f"обработай и ack.{tail}"
                        f" Письма НЕ удаляй: снятие — только "
                        f"ship-mail.sh ack {sid} <файл> (перемещает в read/), "
                        f"не rm.")
                rc = _send(sid, text, agent_note=(sess or {}).get("agent_note", ""))
                journal({"ts": int(time.time()), "sid": sid,
                         "result": "ok" if rc == 0 else "failed",
                         "reason": f"rc={rc}", "unread": n})
                if rc == 0:
                    mark_wake(sid, set_key)  # окно тратит только успех
                    woken += 1
        print(f"wake-sweep: разбужено {woken}")
        return 0
    args = [a for a in argv if not a.startswith("--")]
    if len(args) < 1:
        die("usage: wake.py <sessionID> --text ... | --file ... | --status")
    sid = args[0]
    if not sid.startswith("ses_"):
        die("sessionID должен начинаться с ses_")
    text = ""
    if "--text" in argv:
        i = argv.index("--text")
        text = argv[i + 1] if i + 1 < len(argv) else ""
    elif "--file" in argv:
        i = argv.index("--file")
        text = open(argv[i + 1], encoding="utf-8").read()
    else:
        die("нужен --text или --file")
    if not text.strip():
        die("пустой текст — зов нечего")

    ok, reason, d = preflight(sid)
    if not ok:
        journal({"ts": int(time.time()), "sid": sid, "result": "refused",
                 "reason": reason, "text_len": len(text)})
        print(f"wake: ОТКАЗ (не слепой повтор): {reason}")
        return 1
    limited, left = rate_limited(sid, "")
    if limited:
        journal({"ts": int(time.time()), "sid": sid,
                 "result": "rate-limited", "wait": left, "text_len": len(text)})
        print(f"wake: лимит — один зов на SID за {RATELIMIT}с, осталось {left}с")
        return 1
    rc = _send(sid, text, agent_note=d.get("agent_note", ""))
    if rc == 0:
        mark_wake(sid, "")
    return rc


def _send(sid, text, agent_note=""):
    req = urllib.request.Request(
        f"{ENDPOINT}/api/session/{sid}/prompt",
        data=json.dumps({"text": text}).encode(),
        headers=headers(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
    except Exception as e:  # noqa: BLE001
        journal({"ts": int(time.time()), "sid": sid, "result": "failed",
                 "reason": f"{type(e).__name__}", "text_len": len(text),
                 "agent_note": agent_note})
        print(f"wake: зов не ушёл ({type(e).__name__}) — осталось в журнале")
        return 1
    journal({"ts": int(time.time()), "sid": sid, "result": "ok",
             "text_len": len(text), "agent_note": agent_note})
    ok_line = f"wake: OK — зов ушёл {sid} (длина {len(text)})"
    if agent_note:
        ok_line += f" · {agent_note}"
    print(ok_line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
