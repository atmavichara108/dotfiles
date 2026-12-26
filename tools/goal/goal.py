#!/usr/bin/env python3
"""goal — cmdline-инвокатор для /goal (OpenCode 2.2.1+).

Позволяет ставить/смотреть/закрывать цель из headless-вызовов (opencode run),
где slash-команда /goal недоступна. Хранилище общее с /goal: ~/.local/state/opencode/goal.json.

Использование:
  goal set "objective" [--criteria "c1" "c2"] [--kill "условие"]
  goal show
  goal done [--evidence "факт"]
  goal drop [--reason "причина"]
  goal pause | goal resume
  goal clear  # удалить цель полностью (осторожно)

Общая цель на несколько ведомств (Р-044, слово владельца 2026-10-31):
  goal share <slug> [--objective ...] [--criteria ...] [--kill ...] [--session SID]
  goal join <slug> --session SID [--role "роль"]
  goal contrib <slug> --session SID --status working|blocked|done [--evidence "факт"]
  goal shared [<slug>]   # сводка: участники, их статусы, молчащие (TTL 24ч)

Принцип: цель — объект, агрегат — производное. Каждый пишет ТОЛЬКО свой вклад
(участник + сайдкар сессии), общий файл цели не перезаписывается целиком.
"""
import argparse, fcntl, json, os, subprocess, sys, time
from contextlib import contextmanager
from datetime import datetime, timezone

# Каталог состояния можно подменить (GOAL_STATE_DIR) — нужно изолированной
# песочнице проверок: живые сайдкары сессий не должны влиять на прогон.
STATE_DIR = os.environ.get("GOAL_STATE_DIR") or os.path.expanduser(
    "~/.local/state/opencode")
GOAL_FILE = os.path.join(STATE_DIR, "goal.json")
GOALS_DIR = os.path.join(STATE_DIR, "goals")  # сайдкары Р-042
os.makedirs(GOALS_DIR, exist_ok=True)


def _atomic_write(path, data):
    """Запись через временный файл в том же каталоге + fsync + os.replace:
    падение посреди записи не рвёт цель (WP-1 мандата loop-goal-merge, 08.12)."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".{os.path.basename(path)}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _sweep_tmp(d)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


_OWN_TMP_RE = __import__("re").compile(r"^\..+\.json\.\d+\.tmp$")


def _is_own_tmp(name):
    """Свой временный файл: .<цель>.json.<pid>.tmp. Чужие *.tmp не трогаем —
    в каталоге целей могут лежать файлы других инструментов (дефект ЦУ 08.12)."""
    return bool(_OWN_TMP_RE.match(name))


def _sweep_tmp(d, age_s=60):
    """Остатки временных файлов после жёсткого обрыва (SIGKILL): убираем только
    свои по формату и старше age_s — живую запись не трогаем."""
    try:
        now = time.time()
        for name in os.listdir(d):
            if (name.startswith(".") and name.endswith(".tmp")
                    and _is_own_tmp(name)):
                fp = os.path.join(d, name)
                try:
                    if now - os.path.getmtime(fp) > age_s:
                        os.unlink(fp)
                except OSError:
                    pass
    except OSError:
        pass


@contextmanager
def _goal_lock(path):
    """Эксклюзивная блокировка на чтение-изменение-запись: две сессии в общей
    цели не затирают пункты друг друга (WP-1). Таймаута нет: ждём столько,
    сколько держит другой процесс — иначе рискуем потерять пункт."""
    lock_path = path + ".lock"
    os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


SHARED_DIR = GOALS_DIR
PARTICIPANT_SILENT_HOURS = 24


def shared_path(slug):
    return os.path.join(SHARED_DIR, f"goal-{slug}.json")


def shared_load(slug):
    p = shared_path(slug)
    if not os.path.exists(p):
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None


def shared_save(g):
    p = shared_path(g["slug"])
    _atomic_write(p, g)
    return p


def _now_s():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hours_since(ts):
    try:
        t = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


def shared_participants(slug, session_id, role=""):
    g = shared_load(slug)
    if g is None:
        return None, None
    parts = g.setdefault("participants", [])
    found = None
    for p in parts:
        if p.get("session") == session_id:
            found = p
            break
    if found is None:
        found = {"session": session_id, "role": role or "", "status": "working",
                 "evidence": [], "joined_at": _now_s()}
        parts.append(found)
    if role:
        found["role"] = role
    found["updated_at"] = _now_s()
    return g, found


def sidebar_list(g, session_id, ref=None):
    g.setdefault("timeline", []).append(
        {"at": _now_s(), "session": session_id, "ref": ref})
    return g


def cmd_share(a):
    g = shared_load(a.slug)
    if g is None:
        g = {"slug": a.slug, "created_at": _now_s(), "participants": [], "timeline": []}
    if a.objective:
        g["objective"] = a.objective
    if a.criteria:
        g["criteria"] = a.criteria
    if a.kill:
        g["kill"] = a.kill
        g["kill_author"] = a.session or ""
    g.setdefault("status", "active")
    if a.session:
        parts = g.setdefault("participants", [])
        found = next((x for x in parts if x.get("session") == a.session), None)
        if found is None:
            found = {"session": a.session, "role": a.role or "", "status": "working",
                     "evidence": [], "joined_at": _now_s()}
            parts.append(found)
        if a.role:
            found["role"] = a.role
        found["updated_at"] = _now_s()
    shared_save(g)
    print(f"Общая цель '{a.slug}': {g.get('objective', '(без названия)')}")
    print(f"Участников: {len(g.get('participants', []))}")
    if g.get("criteria"):
        print(f"Критерии: {g['criteria']}")


def cmd_join(a):
    g, me = shared_participants(a.slug, a.session, a.role)
    if g is None:
        print(f"Общей цели '{a.slug}' нет — сначала goal share {a.slug}")
        sys.exit(1)
    shared_save(g)
    print(f"Присоединился к '{a.slug}': {me['session']} (роль: {me.get('role') or '—'}) "
          f"· участников: {len(g['participants'])}")


def cmd_contrib(a):
    g, me = shared_participants(a.slug, a.session, a.role)
    if g is None:
        print(f"Общей цели '{a.slug}' нет — сначала goal share {a.slug}")
        sys.exit(1)
    me["status"] = a.status
    if a.evidence:
        me.setdefault("evidence", []).append({"at": _now_s(), "fact": a.evidence})
    sidebar_list(g, a.session, ref=a.evidence or a.status)
    shared_save(g)
    print(f"Вклад '{a.slug}': {a.session} → {a.status}"
          + (f" · evidence: {a.evidence}" if a.evidence else ""))


def cmd_shared(a):
    slugs = [a.slug] if a.slug else [
        n[5:-5] for n in sorted(os.listdir(SHARED_DIR))
        if n.startswith("goal-") and n.endswith(".json")]
    if not slugs:
        print("Общих целей нет.")
        return
    for slug in slugs:
        g = shared_load(slug)
        if not g:
            print(f"— {slug}: файл нечитаем")
            continue
        print(f"═══ {slug} · {g.get('status')} ═══")
        print(f"Цель: {g.get('objective', '(без названия)')}")
        if g.get("criteria"):
            print(f"Критерии: {g['criteria']}")
        if g.get("kill"):
            print(f"Останов: {g['kill']} (автор: {g.get('kill_author') or '—'})")
        for p in g.get("participants", []):
            h = _hours_since(p.get("updated_at") or p.get("joined_at") or "")
            flag = ""
            if h is not None and h > PARTICIPANT_SILENT_HOURS and p.get("status") == "working":
                flag = f"  ← МОЛЧИТ {round(h)}ч (TTL {PARTICIPANT_SILENT_HOURS}ч)"
            ev = p.get("evidence") or []
            last = ev[-1]["fact"] if ev else "—"
            print(f"  · {p.get('session')} [{p.get('status')}] роль: {p.get('role') or '—'}"
                  f" · evidence: {str(last)[:70]}{flag}")


def sidecar_path(session_id):
    return os.path.join(GOALS_DIR, f"{session_id}.json")


def save_sidecar(g, session_id):
    """Свой вклад сессии — отдельным файлом: одна сессия не затирает другую (Р-042)."""
    if not session_id:
        return None
    p = sidecar_path(session_id)
    data = dict(g)
    data["wip_session"] = session_id
    data["previous"] = []
    if os.path.exists(p):
        try:
            old = json.load(open(p, encoding="utf-8"))
            data["previous"] = (old.get("previous") or []) + [{
                "objective": old.get("objective"), "status": old.get("status"),
                "close": old.get("close_reason"), "at": old.get("updated_at"),
            }]
        except Exception:
            pass
    _atomic_write(p, data)
    return p


def goal_path(session_id):
    """Файл цели: свой на сессию (Р-039/Р-042: общий goal.json затирали цели
    друг друга — Лаба 2026-11-01); без sid — прежний общий слот (headless)."""
    if session_id:
        return os.path.join(GOALS_DIR, f"{session_id}.json")
    return GOAL_FILE


def load(session_id=None):
    p = goal_path(session_id)
    if not os.path.exists(p):
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None


def save(g, session_id=None):
    g["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = goal_path(session_id)
    _atomic_write(p, g)


ITEM_STATUSES = ("todo", "doing", "done", "blocked")
# Классы моделей — решение Ротатора 08.12 (спека rotator-v2 §16). Цикл передаёт
# требование, модель выбирает Ротатор; сам цикл модель не подбирает.
TIERS = ("code", "build", "reason", "fast", "vision", "general")
ITEM_MARKS = {"todo": "[ ]", "doing": "[>]", "done": "[x]", "blocked": "[!]"}


REGIME_FILE = os.path.join(STATE_DIR, "regimes.json")


def regime_load():
    if not os.path.exists(REGIME_FILE):
        return {"regimes": {}}
    try:
        d = json.load(open(REGIME_FILE, encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("regimes"), dict):
            return d
    except Exception:
        pass
    return {"regimes": {}}


def regime_save(d):
    with _goal_lock(REGIME_FILE):
        _atomic_write(REGIME_FILE, d)
    return REGIME_FILE


def cmd_regime_add(a):
    if not a.id.strip() or not (a.source or "").strip():
        sys.exit("regime add: нужны <id> и --source")
    with _goal_lock(REGIME_FILE):
        d = regime_load()
        old = d["regimes"].get(a.id)
        if old and not old.get("lifted"):
            print(f"REGIME {a.id}: уже активен с {old.get('declared')} "
                  f"(источник {old.get('source')}) — повторной записи нет")
            return
        d["regimes"][a.id] = {
            "declared": _now_s(),
            "source": a.source.strip(),
            "freeze_boundaries": (a.boundaries or "").strip(),
            "notified": [x.strip() for x in (a.notify or "").split(",") if x.strip()],
            "lifted": None,
            "lift_source": "",
        }
        _atomic_write(REGIME_FILE, d)
    print(f"REGIME {a.id}: введён, источник {a.source.strip()}, "
          f"затронутые линии: {d['regimes'][a.id]['notified'] or 'не названы'}")
    return


def cmd_regime_lift(a):
    notified = [x.strip() for x in (a.notified or "").split(",") if x.strip()]
    if not (a.source or "").strip() or not notified:
        # Канон: снятие без уведомлённых линий не принимается — rc≠0.
        sys.exit("regime lift: нужны --source и --notified <sid,sid,…> — "
                 "снятие без уведомлённых линий не принимается")
    with _goal_lock(REGIME_FILE):
        d = regime_load()
        r = d["regimes"].get(a.id)
        if not r:
            sys.exit(f"regime lift: режим {a.id} не найден")
        if r.get("lifted"):
            print(f"REGIME {a.id}: уже снят {r['lifted']} — повторной записи нет")
            return
        r["lifted"] = _now_s()
        r["lift_source"] = a.source.strip()
        r["lift_notified"] = notified
        _atomic_write(REGIME_FILE, d)
    print(f"REGIME {a.id}: снят, источник {a.source.strip()}, уведомлены: {', '.join(notified)}")
    return


def cmd_regime_list(a):
    d = regime_load()
    if not d["regimes"]:
        print("РЕЕСТР РЕЖИМОВ: пуст")
        return
    for rid, r in sorted(d["regimes"].items()):
        state = "АКТИВЕН" if not r.get("lifted") else f"СНЯТ {r['lifted']}"
        print(f"  {rid}: {state}")
        print(f"    введён {r.get('declared')} источник {r.get('source')}")
        if r.get("freeze_boundaries"):
            print(f"    границы: {r['freeze_boundaries']}")
        if r.get("notified"):
            print(f"    уведомлены при вводе: {', '.join(r['notified'])}")
        if r.get("lifted"):
            print(f"    снятие: {r.get('lift_source')}; уведомлены: "
                  f"{', '.join(r.get('lift_notified') or [])}")
    return


def cmd_regime_verify(a):
    d = regime_load()
    bad = []
    for rid, r in d["regimes"].items():
        if not r.get("declared") or not r.get("source"):
            bad.append(f"{rid}: нет даты/источника ввода")
        if r.get("lifted"):
            if not r.get("lift_source") or not r.get("lift_notified"):
                bad.append(f"{rid}: снятие без источника/уведомлённых линий")
        elif r.get("lift_notified"):
            bad.append(f"{rid}: уведомление о снятии у активного режима")
    if bad:
        for line in bad:
            print("REGIME-VERIFY FAIL: " + line)
        sys.exit(2)
    print(f"REGIME-VERIFY OK: {len(d['regimes'])} записей, целостность соблюдена")
    return


ITEM_STATUSES = ("todo", "doing", "done", "blocked")
# Классы моделей — решение Ротатора 08.12 (спека rotator-v2 §16). Цикл передаёт
# требование, модель выбирает Ротатор; сам цикл модель не подбирает.
TIERS = ("code", "build", "reason", "fast", "vision", "general")
ITEM_MARKS = {"todo": "[ ]", "doing": "[>]", "done": "[x]", "blocked": "[!]"}


def _ensure_items(g):
    items = g.get("items")
    if not isinstance(items, list):
        items = []
        g["items"] = items
    return items


def _find_item(g, iid):
    for it in _ensure_items(g):
        if it.get("id") == iid:
            return it
    return None


def _progress_line(items):
    total = len(items)
    done = sum(1 for it in items if it.get("status") == "done")
    doing = sum(1 for it in items if it.get("status") == "doing")
    blocked = sum(1 for it in items if it.get("status") == "blocked")
    todo = sum(1 for it in items if it.get("status") == "todo")
    return (f"{done}/{total} done · doing {doing} · blocked {blocked} · "
            f"todo {todo}")


def _goal_path_for(a):
    slug = getattr(a, "slug", "") or ""
    if slug:
        return shared_path(slug)
    return goal_path(getattr(a, "session", "") or "")


def _load_file(path):
    """(данные, ошибка). Ошибка не None — файл есть, но повреждён: это не «цели
    нет», диагностика обязана различать (дефект 3 приёмки ЦУ, 08.12)."""
    if not os.path.exists(path):
        return None, None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), None
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def _read_goal(a):
    """Цель для команд: общая (--slug) или своя (--session). Повреждённый файл —
    отдельный код 6 и прямое сообщение, а не «цели нет»."""
    path = _goal_path_for(a)
    g, err = _load_file(path)
    if err:
        print(f"ПОВРЕЖДЁН: файл цели {path} — {err}")
        print("  файл не перезаписываю; разбор вручную (рядом .lock/.tmp)")
        sys.exit(6)
    return g


def _write_goal(a, g):
    slug = getattr(a, "slug", "") or ""
    if slug:
        shared_save(g)
    else:
        save(g, getattr(a, "session", "") or "")


def _mutate(a, fn):
    """Чтение-изменение-запись под блокировкой, атомарно.

    fn(g) возвращает False (ошибка — запись не нужна) либо строку-сообщение.
    Сообщение печатается ПОСЛЕ записи: вывод не врёт о том, что уже на диске
    (дефект 3 приёмки ЦУ, 08.12)."""
    slug = getattr(a, "slug", "") or ""
    path = _goal_path_for(a)
    if not os.path.exists(path):
        where = f"общей цели {slug}" if slug else "активной цели"
        print(f"NO-GOAL: {where} нет — сначала /goal, goal set или goal share")
        sys.exit(3)
    with _goal_lock(path):
        g = _read_goal(a)
        if not g:
            print("NO-GOAL: цель пуста или не читается")
            sys.exit(3)
        rc = fn(g)
        if rc is False:
            # «нет пункта»/«уже закрыт» — это НЕ успех: цикл не должен крутиться
            # вхолостую (дефект приёмки ЦУ 08.12).
            sys.exit(7)
        _write_goal(a, g)
        if isinstance(rc, str) and rc:
            print(rc)
        return rc


def cmd_item_add(a):
    def fn(g):
        tier = (getattr(a, "tier", "") or "").strip()
        if tier and tier not in TIERS:
            print(f"НЕВЕРНЫЙ tier '{tier}': допустимо {', '.join(TIERS)}")
            sys.exit(2)
        items = _ensure_items(g)
        used = {it.get("id") for it in items}
        n = 1
        while f"i{n}" in used:
            n += 1
        item = {"id": f"i{n}", "text": a.text, "status": "todo",
                "owner": a.session or "", "evidence": "", "reason": "",
                "tier": tier,
                "tier_source": "explicit" if tier else "",
                "needs_tools": bool(getattr(a, "needs_tools", False)),
                "context_heavy": bool(getattr(a, "context_heavy", False)),
                "min_context": int(getattr(a, "min_context", 0) or 0),
                "no_vision": bool(getattr(a, "no_vision", False)),
                "model": "", "model_history": [],
                "created_at": _now_s(), "updated_at": _now_s()}
        items.append(item)
        flags = [tier or "tier:?"] + (["tools"] if item["needs_tools"] else []) + \
                (["ctx"] if item["context_heavy"] else []) + \
                ([f"min_ctx={item['min_context']}"] if item["min_context"] else []) + \
                (["no_vision"] if item["no_vision"] else [])
        return f"ITEM {item['id']} → todo (записано): {a.text}  [{' '.join(flags)}]"
    return _mutate(a, fn)


def cmd_item_start(a):
    """Взять пункт в работу. Гонка двух сессий: если пункт уже doing у другого
    владельца — отказ (rc=4), перехват только осознанно через --force."""
    def fn(g):
        it = _find_item(g, a.item_id)
        if it is None:
            print(f"НЕТ ПУНКТА {a.item_id} — список: goal item ls")
            return False
        me = a.session or ""
        owner = it.get("owner") or ""
        status = it.get("status")
        if status == "done":
            print(f"ПУНКТ {a.item_id} уже done — брать в работу нечего")
            return False
        if status == "doing" and owner and owner != me and not a.force:
            print(f"ЗАНЯТ: пункт {a.item_id} уже в работе у {owner} — отказ (rc=4)")
            print("  перехват осознанно: goal item start %s --force" % a.item_id)
            sys.exit(4)
        # Смена модели внутри doing запрещена (решение Ротатора §16): модель
        # sticky; исключение — аварийный failover, он виден в model_history.
        model = (getattr(a, "model", "") or "").strip()
        cur = it.get("model") or ""
        failover = bool(getattr(a, "failover", False))
        if cur and model and cur != model and not failover:
            print(f"ЗАПРЕТ: пункт {a.item_id} в работе на {cur} — смена модели "
                  f"внутри doing не допускается (rc=8)")
            print("  аварийный отказ провайдера: item start %s --model %s --failover"
                  % (a.item_id, model))
            sys.exit(8)
        if failover and cur and model and cur != model:
            it.setdefault("model_history", []).append(
                {"from": cur, "to": model, "at": _now_s(),
                 "reason": "model-failover"})
        if model:
            it["model"] = model
        it["status"] = "doing"
        it["owner"] = me or owner
        it["updated_at"] = _now_s()
        extra = f" (перехват у {owner})" if status == "doing" and owner and owner != me else ""
        if model:
            extra += f" [model {model}]"
        if failover and cur and model and cur != model:
            extra += f" [model-failover с {cur}]"
        return f"ITEM {it['id']} → doing (записано): {it.get('text')}{extra}"
    return _mutate(a, fn)


def cmd_item_done(a):
    """Гейт в коде: пункт закрывается только с evidence (дефект 2 приёмки ЦУ).
    Осознанно без доказательства — только --force, и это видно в записи."""
    def fn(g):
        it = _find_item(g, a.item_id)
        if it is None:
            print(f"НЕТ ПУНКТА {a.item_id} — список: goal item ls")
            return False
        if it.get("status") == "done":
            print(f"ПУНКТ {a.item_id} уже done")
            return False
        ev = (a.evidence or "").strip()
        if not ev and not getattr(a, "force", False):
            print(f"ОТКАЗ: пункт {a.item_id} закрывается только с evidence (rc=5)")
            print('  укажите: goal item done %s --evidence "команда, rc, результат"' % a.item_id)
            print("  осознанно без доказательства: --force")
            sys.exit(5)
        if not ev:
            ev = "закрыто без evidence осознанно (--force)"
        it["status"] = "done"
        it["owner"] = a.session or it.get("owner", "")
        it["evidence"] = ev
        it["updated_at"] = _now_s()
        return f"ITEM {it['id']} → done (записано): {it.get('text')} — {ev}"
    return _mutate(a, fn)


def cmd_item_tier(a):
    """Записать класс пункта, определённый классификатором Ротатора (§16).
    Источник виден в записи: explicit | classifier | fallback."""
    def fn(g):
        it = _find_item(g, a.item_id)
        if it is None:
            print(f"НЕТ ПУНКТА {a.item_id} — список: goal item ls")
            return False
        tier = (a.tier or "").strip()
        if tier not in TIERS:
            print(f"НЕВЕРНЫЙ tier '{tier}': допустимо {', '.join(TIERS)}")
            sys.exit(2)
        src = (getattr(a, "source", "") or "classifier").strip()
        if src not in ("explicit", "classifier", "fallback"):
            print(f"НЕВЕРНЫЙ source '{src}': explicit|classifier|fallback")
            sys.exit(2)
        it["tier"] = tier
        it["tier_source"] = src
        # Атрибуция классификатора: при смене nano → локальный deepseek видно,
        # какая модель дала класс (решение Ротатора 08.12).
        # Имя модели классификатора живёт в таблице решений Ротатора (Р-Д-092):
        # здесь записываем его только если передали явно (--classifier-model).
        cm = (getattr(a, "classifier_model", "") or "").strip()
        it["classifier_model"] = cm if src == "classifier" else ""
        it["updated_at"] = _now_s()
        extra = (f", классификатор {it['classifier_model']}"
                 if it.get("classifier_model")
                 else (", классификатор Ротатора" if src == "classifier" else ""))
        return f"ITEM {it['id']} → tier {tier} (записано, источник {src}{extra}): {it.get('text')}"
    return _mutate(a, fn)


def cmd_item_block(a):
    def fn(g):
        it = _find_item(g, a.item_id)
        if it is None:
            print(f"НЕТ ПУНКТА {a.item_id} — список: goal item ls")
            return False
        if it.get("status") == "done":
            print(f"ПУНКТ {a.item_id} уже done — блокировать нечего")
            return False
        reason = (a.reason or "").strip() or "без причины"
        it["status"] = "blocked"
        it["owner"] = a.session or it.get("owner", "")
        it["reason"] = reason
        it["updated_at"] = _now_s()
        return f"ITEM {it['id']} → blocked (записано): {it.get('text')} — {reason}"
    return _mutate(a, fn)


def cmd_model_fail(a):
    """Событие сбоя модели — в сайдкар цели, формат Ротатора (§16):
    {ts, item_id, provider, model, class, error_kind}. Статус пункта НЕ меняется:
    сбой провайдера — не провал работы (решение Ротатора)."""
    def fn(g):
        ev = {"ts": _now_s(), "item_id": getattr(a, "item", "") or "",
              "provider": a.provider or "", "model": a.model or "",
              "class": a.error_class or "", "error_kind": a.error_kind or ""}
        g.setdefault("model_fails", []).append(ev)
        return "MODEL-FAIL (записано): " + json.dumps(ev, ensure_ascii=False)
    return _mutate(a, fn)


def cmd_item_ls(a):
    g = _read_goal(a)
    if not g:
        print("NO-GOAL: активной цели нет")
        sys.exit(3)
    items = _ensure_items(g)
    if not items:
        print("Пунктов нет — goal item add \"текст\"")
        return
    print(f"Цель: {str(g.get('objective', ''))[:80]}")
    for it in items:
        line = f"  {ITEM_MARKS.get(it.get('status'), '[?]')} {it.get('id')} {it.get('text')}"
        if it.get("evidence"):
            line += f"  evidence: {str(it['evidence'])[:70]}"
        if it.get("reason"):
            line += f"  причина: {str(it['reason'])[:70]}"
        if it.get("tier"):
            line += f"  [{it['tier']}]"
        if it.get("classifier_model"):
            line += f" (класс: {it['classifier_model'].split('/')[-1]})"
        elif it.get("tier_source") == "classifier":
            # Р-Д-092: имя модели не хардкодим, но источник класса виден
            line += " (класс: от Ротатора)"
        if it.get("min_context"):
            line += f" min_ctx={it['min_context']}"
        if it.get("no_vision"):
            line += " no_vision"
        if it.get("model"):
            line += f" model {it['model']}"
        print(line)
    print(f"  прогресс: {_progress_line(items)}")


def _print_requirement(it):
    """Требование пункта к модели — для Ротатора, а не выбор модели циклом.
    tier не задан → класс определяет служебный классификатор Ротатора (§16)."""
    if not it.get("tier"):
        print("  требование к модели: tier НЕ ЗАДАН")
        print("  класс определяет классификатор Ротатора "
              "(конкретная модель — из его таблицы решений, здесь не фиксируется)")
        print(f"  после ответа записать: goal.py item tier {it.get('id')} "
              f"--tier <{'|'.join(TIERS)}> --source classifier")
        return
    req = [f"tier={it.get('tier')}"]
    if it.get("needs_tools"):
        req.append("needs_tools")
    if it.get("context_heavy"):
        req.append("context_heavy")
    if it.get("min_context"):
        req.append(f"min_context={it['min_context']}")
    if it.get("no_vision"):
        req.append("no_vision")
    print(f"  требование к модели: {' '.join(req)}")


def cmd_next(a):
    """Очередь исполнителя: сначала недоделанный doing (возобновление), потом
    первый todo. Коды: 0 — есть пункт или все закрыты; 3 — цели нет."""
    g = _read_goal(a)
    if not g:
        print("NO-GOAL")
        sys.exit(3)
    items = _ensure_items(g)
    doing = [it for it in items if it.get("status") == "doing"]
    todo = [it for it in items if it.get("status") == "todo"]
    blocked = [it for it in items if it.get("status") == "blocked"]
    if doing:
        it = doing[0]
        print(f"NEXT {it['id']} {it.get('text')}")
        print(f"  (возобновление незавершённого, owner {it.get('owner') or '—'})")
        _print_requirement(it)
        return
    if todo:
        it = todo[0]
        print(f"NEXT {it['id']} {it.get('text')}")
        _print_requirement(it)
        return
    print("NO-OPEN-ITEMS")
    print(f"  прогресс: {_progress_line(items)}")
    for it in blocked:
        print(f"  blocked {it['id']}: {it.get('text')} — {it.get('reason') or 'без причины'}")


def cmd_progress(a):
    g = _read_goal(a)
    if not g:
        print("NO-GOAL")
        sys.exit(3)
    print(_progress_line(_ensure_items(g)))


def _persist_fresh(sid):
    """Свежесть записи на диск для гейта финала (Р-105, механика persist-guard).

    (True, "") — свежо или проверить нечего (нет sid / нет прибора);
    (False, диагностическая строка) — устарело или записей нет."""
    if not sid:
        return True, ""
    persist = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "ship-mail", "persist.py")
    if not os.path.exists(persist):
        return True, ""
    try:
        p = subprocess.run([sys.executable, persist, "check", "--sid", sid],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        # Сторож не должен ломать финал из-за собственной недоступности.
        return True, f"прибор недоступен ({e.__class__.__name__}) — гейт пропущен"
    if p.returncode == 0:
        return True, ""
    detail = (p.stdout or "").strip().splitlines()
    return False, (detail[-1] if detail else "persist устарел")


def cmd_marker(a):
    """Детерминированный финал цикла: печатает маркер по состоянию пунктов.
    Финал не зависит от того, что агент помнит — только от файла на диске.
    Гейт Р-105: маркер финала без свежего persist не засчитывается (rc 4):
    цикл закрыт в файле цели, но состояние сессии не записано на диск."""
    g = _read_goal(a)
    if not g:
        print("LOOP-NO-GOAL")
        sys.exit(3)
    items = _ensure_items(g)
    total = len(items)
    if total == 0:
        print("LOOP-NO-GOAL")
        print("  у цели нет пунктов — goal item add \"текст\"")
        return
    done = [it for it in items if it.get("status") == "done"]
    doing = [it for it in items if it.get("status") == "doing"]
    todo = [it for it in items if it.get("status") == "todo"]
    blocked = [it for it in items if it.get("status") == "blocked"]
    marker = None
    if len(done) == total:
        marker = "LOOP-DONE"
        print(marker)
        print(f"  прогресс: {_progress_line(items)}")
    elif doing or todo:
        marker = "LOOP-BUDGET"
        nxt = (doing or todo)[0]
        print(marker)
        print(f"  следующий: {nxt['id']} {nxt.get('text')}")
        print(f"  прогресс: {_progress_line(items)}")
    else:
        marker = "LOOP-BLOCKED"
        print(marker)
        print(f"  прогресс: {_progress_line(items)}")
        for it in blocked:
            print(f"  blocked {it['id']}: {it.get('text')} — {it.get('reason') or 'без причины'}")
    # Гейт Р-105: только для своей цели (сайдкар с sid); общие цели (--slug)
    # не имеют одного ответственного sid — их fresh-check не осмыслен.
    slug = getattr(a, "slug", "") or ""
    sid = getattr(a, "session", "") or ""
    if marker in ("LOOP-DONE", "LOOP-BLOCKED") and not slug and sid:
        ok, why = _persist_fresh(sid)
        if not ok:
            print(f"PERSIST-GATE: финал не засчитан — {why}")
            print("  запиши состояние (persist.py write --sid <sid> --kind evidence|note) "
                  "и повтори goal.py marker")
            sys.exit(4)


def cmd_set(a):
    g = load(a.session)
    if g and g.get("status") == "active":
        print(f"Уже есть активная цель: {g['objective']}")
        print("Заменить? (используй --force для принудительной замены)")
        if not a.force:
            sys.exit(1)
    g = {
        "objective": a.objective,
        "criteria": a.criteria or [],
        "kill": a.kill or "",
        "kill_author": a.kill_author or "",
        "wip": "один активный",
        "status": "active",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "evidence": [],
    }
    save(g, a.session)
    save_sidecar(g, a.session)
    print(f"Цель поставлена: {g['objective']}")
    if g["criteria"]:
        print(f"Критерии: {g['criteria']}")
    if g["kill"]:
        print(f"Останов: {g['kill']}")


def _shared_index():
    """Общие цели на диске: (slug, objective, прогресс). Нужны, чтобы `show` без
    своей цели не врал «цели нет», когда работа идёт в общей (дефект приёмки ЦУ)."""
    out = []
    try:
        names = sorted(os.listdir(GOALS_DIR))
    except OSError:
        return out
    for name in names:
        if not (name.startswith("goal-") and name.endswith(".json")):
            continue
        slug = name[len("goal-"):-len(".json")]
        g, err = _load_file(os.path.join(GOALS_DIR, name))
        if err or not g:
            out.append((slug, "ФАЙЛ ПОВРЕЖДЁН", ""))
            continue
        if g.get("status") in ("done", "dropped"):
            continue
        items = _ensure_items(g)
        # Цель, у которой все пункты закрыты, в подсказку не попадает: работа
        # кончена, подсказка не должна шуметь (мелочь из закрытия мандата ЦУ).
        if items and all(it.get("status") == "done" for it in items):
            continue
        out.append((slug, str(g.get("objective", ""))[:60],
                    _progress_line(items) if items else "без пунктов"))
    return out


def cmd_show(a):
    g = _read_goal(a)
    if not g:
        shared = [] if (getattr(a, "slug", "") or "") else _shared_index()
        if shared:
            print("Своей цели нет, но есть общие цели — работа идёт в них:")
            for slug, obj, prog in shared:
                print(f"  · {slug}: {obj}" + (f"  [{prog}]" if prog else ""))
            print(f"  смотреть: goal.py show --slug <slug>  (пункты: item ls --slug <slug>)")
            return
        print("Активной цели нет.")
        return
    print(f"Цель: {g['objective']}")
    print(f"Останов: {g.get('kill', '')}")
    print(f"Статус: {g.get('status', '?')}")
    print()
    print("Критерии:")
    for i, c in enumerate(g.get("criteria", []), 1):
        ev = g.get("evidence", [])
        checked = ev[i-1] if i-1 < len(ev) else "не проверено"
        print(f"  {i}. {c} — проверено: {checked}")
    if g.get("evidence"):
        print()
        print("Evidence:")
        for e in g["evidence"]:
            print(f"  - {e}")
    items = g.get("items") or []
    if items:
        print()
        print(f"Пункты: {_progress_line(items)}")
        for it in items:
            line = (f"  {ITEM_MARKS.get(it.get('status'), '[?]')} "
                    f"{it.get('id')} {it.get('text')}")
            if it.get("evidence"):
                line += f"  evidence: {str(it['evidence'])[:60]}"
            if it.get("reason"):
                line += f"  причина: {str(it['reason'])[:60]}"
            print(line)


def cmd_done(a):
    g = load(getattr(a, 'session', None))
    if not g or g.get("status") not in ("active", "paused"):
        print("Нет активной цели.")
        sys.exit(1)
    if g.get("kill") and not g.get("kill_author"):
        print("ПРЕДУПРЕЖДЕНИЕ: у цели есть условие останова без автора — "
              "по требованию №5 SCRUM-master это дефект записи; укажи автора "
              "(--kill-author) при следующей постановке.")
    if a.evidence:
        g.setdefault("evidence", []).append(a.evidence)
    g["status"] = "done"
    save(g, a.session)
    print(f"Цель достигнута: {g['objective']}")
    if g.get("evidence"):
        print("Evidence:")
        for e in g["evidence"]:
            print(f"  - {e}")


def cmd_drop(a):
    g = load(getattr(a, 'session', None))
    if not g or g.get("status") not in ("active", "paused"):
        print("Нет активной цели.")
        sys.exit(1)
    g.setdefault("evidence", []).append(f"Отменено: {a.reason or 'без причины'}")
    g["status"] = "dropped"
    save(g, a.session)
    print(f"Цель отменена: {g['objective']}")


def cmd_pause(a):
    g = load(getattr(a, 'session', None))
    if not g or g.get("status") != "active":
        print("Нет активной цели.")
        sys.exit(1)
    g["status"] = "paused"
    save(g, a.session)
    print("Цель приостановлена.")


def cmd_resume(a):
    g = load(getattr(a, 'session', None))
    if not g or g.get("status") != "paused":
        print("Нет приостановленной цели.")
        sys.exit(1)
    g["status"] = "active"
    save(g, a.session)
    print("Цель возобновлена.")


def cmd_clear(a):
    sid = getattr(a, "session", None)
    p = goal_path(sid)
    if os.path.exists(p):
        os.remove(p)
        print("Цель удалена.")
    else:
        print("Активной цели нет.")


def cmd_index(a):
    """Индекс активных целей всего корабля (Р-039: приёмочные слоты)."""
    rows = []
    for f in sorted(os.listdir(GOALS_DIR)):
        if not f.endswith(".json") or f.startswith("goal-"):
            continue  # goal-<slug>.json — общие цели Р-044 (сводка: goal shared)
        try:
            g = json.load(open(os.path.join(GOALS_DIR, f), encoding="utf-8"))
        except Exception:
            continue
        rows.append((f[:-5], g))
    # legacy-общий слот (headless без sid) — тоже виден в индексе
    if os.path.exists(GOAL_FILE):
        try:
            rows.append(("(общий)", json.load(open(GOAL_FILE, encoding="utf-8"))))
        except Exception:
            pass
    active = [r for r in rows if (r[1].get("status") or "") in ("active", "paused")]
    print(f"Активных целей: {len(active)}")
    for sid, g in active:
        crit = len(g.get("criteria") or [])
        ev = len(g.get("evidence") or [])
        print(f"  {sid}: {g.get('objective', '?')[:60]} "
              f"[{g.get('status')}, критериев {crit}, evidence {ev}]")


def main():
    ap = argparse.ArgumentParser(description="cmdline-инвокатор /goal")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("set", help="Поставить цель")
    s.add_argument("objective", help="Текст цели (дословно)")
    s.add_argument("--criteria", nargs="*", default=[], help="Проверяемые критерии")
    s.add_argument("--kill", default="", help="Условие останова")
    s.add_argument("--kill-author", default=os.environ.get("OPENCODE_SESSION_ID", ""),
                   help="Кто установил условие останова (требование №5 SCRUM-master)")
    s.add_argument("--force", action="store_true", help="Заменить существующую цель")
    s.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""), help="id сессии (для сайдкара)")
    s.set_defaults(func=cmd_set)

    sh = sub.add_parser("show", help="Показать текущую цель")
    sh.add_argument("--slug", default="", help="общая цель (goal share)")
    sh.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""), help="id сессии (для сайдкара)")
    sh.set_defaults(func=cmd_show)

    ix = sub.add_parser("index", help="Индекс активных целей (все сессии, Р-039)")
    ix.set_defaults(func=cmd_index)

    d = sub.add_parser("done", help="Закрыть как достигнутую")
    d.add_argument("--evidence", default="", help="Факт достижения")
    d.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""), help="id сессии (для сайдкара)")
    d.set_defaults(func=cmd_done)

    dr = sub.add_parser("drop", help="Отменить цель")
    dr.add_argument("--reason", default="", help="Причина отмены")
    dr.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""), help="id сессии (для сайдкара)")
    dr.set_defaults(func=cmd_drop)

    p = sub.add_parser("pause", help="Приостановить")
    p.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""), help="id сессии (для сайдкара)")
    p.set_defaults(func=cmd_pause)

    r = sub.add_parser("resume", help="Возобновить")
    r.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""), help="id сессии (для сайдкара)")
    r.set_defaults(func=cmd_resume)

    sh2 = sub.add_parser("share", help="Создать/обновить общую цель на несколько ведомств")
    sh2.add_argument("slug", help="короткое имя цели (латиницей, без пробелов)")
    sh2.add_argument("--objective", default="", help="Цель (дословно)")
    sh2.add_argument("--criteria", nargs="*", default=[], help="Проверяемые критерии")
    sh2.add_argument("--kill", default="", help="Условие останова")
    sh2.add_argument("--role", default="", help="Роль участника")
    sh2.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    sh2.set_defaults(func=cmd_share)

    j = sub.add_parser("join", help="Присоединиться к общей цели")
    j.add_argument("slug")
    j.add_argument("--role", default="")
    j.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    j.set_defaults(func=cmd_join)

    cb = sub.add_parser("contrib", help="Записать свой вклад в общую цель")
    cb.add_argument("slug")
    cb.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    cb.add_argument("--role", default="")
    cb.add_argument("--status", default="working",
                    choices=["working", "blocked", "done"])
    cb.add_argument("--evidence", default="")
    cb.set_defaults(func=cmd_contrib)

    shr = sub.add_parser("shared", help="Сводка общих целей")
    shr.add_argument("slug", nargs="?", default="")
    shr.set_defaults(func=cmd_shared)

    c = sub.add_parser("clear", help="Удалить цель")
    c.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""), help="id сессии")
    c.set_defaults(func=cmd_clear)

    # ── Пункты работ в цели (WP-1 мандата loop-goal-merge, 08.12) ──────
    it = sub.add_parser("item", help="Пункты работ в цели")
    itsub = it.add_subparsers(dest="item_cmd", required=True)

    ia = itsub.add_parser("add", help="Добавить пункт (todo)")
    ia.add_argument("text")
    ia.add_argument("--tier", default="",
                    help=f"требование к модели: {', '.join(TIERS)}; не указан — класс "
                         f"определяет классификатор Ротатора (§16)")
    ia.add_argument("--needs-tools", action="store_true", help="пункту нужны инструменты")
    ia.add_argument("--context-heavy", action="store_true", help="пункту нужен большой контекст")
    ia.add_argument("--min-context", type=int, default=0,
                    help="минимальное окно модели в токенах (ротатор отфильтрует меньшие)")
    ia.add_argument("--no-vision", action="store_true",
                    help="пункту заведомо не нужны изображения (не тратить vision-модели)")
    ia.add_argument("--slug", default="", help="общая цель (goal share): пункты видны всем участникам")
    ia.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    ia.set_defaults(func=cmd_item_add)

    ist = itsub.add_parser("start", help="Взять пункт в работу (doing — точка возобновления)")
    ist.add_argument("item_id")
    ist.add_argument("--force", action="store_true",
                     help="Перехватить пункт, уже взятый другой сессией (осознанно)")
    ist.add_argument("--model", default="",
                     help="Модель, на которой работаем (provider/model); внутри doing sticky")
    ist.add_argument("--failover", action="store_true",
                     help="Аварийный отказ провайдера: сменить модель внутри doing (пишется в model_history)")
    ist.add_argument("--slug", default="", help="общая цель (goal share)")
    ist.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    ist.set_defaults(func=cmd_item_start)

    idn = itsub.add_parser("done", help="Закрыть пункт с evidence")
    idn.add_argument("item_id")
    idn.add_argument("--evidence", default="")
    idn.add_argument("--force", action="store_true",
                     help="Закрыть без evidence осознанно (запись пометит это)")
    idn.add_argument("--slug", default="", help="общая цель (goal share)")
    idn.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    idn.set_defaults(func=cmd_item_done)

    itier = itsub.add_parser("tier", help="Записать класс пункта (ответ классификатора Ротатора)")
    itier.add_argument("item_id")
    itier.add_argument("--tier", required=True, help=f"{', '.join(TIERS)}")
    itier.add_argument("--source", default="classifier",
                       choices=["explicit", "classifier", "fallback"])
    itier.add_argument("--classifier-model", default="",
                       help="какая модель дала класс (по умолчанию — классификатор Ротатора)")
    itier.add_argument("--slug", default="", help="общая цель (goal share)")
    itier.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    itier.set_defaults(func=cmd_item_tier)

    ib = itsub.add_parser("block", help="Заблокировать пункт с причиной")
    ib.add_argument("item_id")
    ib.add_argument("--reason", default="")
    ib.add_argument("--slug", default="", help="общая цель (goal share)")
    ib.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    ib.set_defaults(func=cmd_item_block)

    ils = itsub.add_parser("ls", help="Список пунктов со статусами")
    ils.add_argument("--slug", default="", help="общая цель (goal share)")
    ils.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    ils.set_defaults(func=cmd_item_ls)

    nx = sub.add_parser("next", help="Следующий пункт для исполнения (очередь цикла)")
    nx.add_argument("--slug", default="", help="общая цель (goal share)")
    nx.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    nx.set_defaults(func=cmd_next)

    prg = sub.add_parser("progress", help="Прогресс по пунктам")
    prg.add_argument("--slug", default="", help="общая цель (goal share)")
    prg.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    prg.set_defaults(func=cmd_progress)

    mf = sub.add_parser("model-fail",
                        help="Записать сбой модели в сайдкар цели (формат Ротатора §16)")
    mf.add_argument("--item", default="", help="id пункта")
    mf.add_argument("--provider", default="")
    mf.add_argument("--model", default="")
    mf.add_argument("--class", dest="error_class", default="",
                    help="класс сбоя провайдера (rate_limit|timeout|auth|5xx|other)")
    mf.add_argument("--error-kind", default="", help="точный вид ошибки")
    mf.add_argument("--slug", default="", help="общая цель (goal share)")
    mf.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    mf.set_defaults(func=cmd_model_fail)

    mrk = sub.add_parser("marker", help="Маркер финала цикла: LOOP-DONE|BLOCKED|BUDGET|NO-GOAL")
    mrk.add_argument("--slug", default="", help="общая цель (goal share)")
    mrk.add_argument("--session", default=os.environ.get("OPENCODE_SESSION_ID", ""))
    mrk.set_defaults(func=cmd_marker)

    rg = sub.add_parser("regime", help="Реестр режимов/заморозок (канон «доведение границ», слово владельца 17.12)")
    rgsub = rg.add_subparsers(dest="regime_cmd", required=True)
    rga = rgsub.add_parser("add", help="Ввести режим/заморозку (общий реестр)")
    rga.add_argument("id")
    rga.add_argument("--source", required=True)
    rga.add_argument("--boundaries", default="")
    rga.add_argument("--notify", default="", help="затронутые линии (sid,sid,…)")
    rga.set_defaults(func=cmd_regime_add)
    rgl = rgsub.add_parser("lift", help="Снять режим; без --notified отказ (rc≠0)")
    rgl.add_argument("id")
    rgl.add_argument("--source", default="")
    rgl.add_argument("--notified", default="")
    rgl.set_defaults(func=cmd_regime_lift)
    rgls = rgsub.add_parser("list", help="Активные и история")
    rgls.set_defaults(func=cmd_regime_list)
    rgv = rgsub.add_parser("verify", help="Целостность реестра")
    rgv.set_defaults(func=cmd_regime_verify)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

