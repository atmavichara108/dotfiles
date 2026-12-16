#!/usr/bin/env python3
"""Вызов модели через opencode run --format json.

Единая точка для всех гейтов бенчмарка: отправляет промпт модели,
возвращает текст ответа, время модели, стоимость и вид ошибки.

Разделение, которое здесь принципиально (критерий Кафедры «ERROR ≠ score 0»):
- `ok`      — модель ответила (не важно, верно ли);
- `error`   — текст проблемы;
- `error_kind`: None | "transport" (сеть/провайдер/таймаут/no-route) |
  "unsupported" (модель не умеет вход такого типа).

Кэш не используется: каждый вызов — живой прогон.
"""
import json
import os
import re
import subprocess
import time

TIMEOUT = 180
# Песочница ВНЕ каталога результатов: иначе модель с доступом к инструментам
# читает и пишет наши же отчёты (пойман случай 08.12: модель записала
# INCIDENT_*.json в каталог результатов и рассуждала о наших фикстурах).
SANDBOX = "/tmp/opencode/bench-sandbox"
# Изоляция данных сессий бенча (мандат ЦУ izz-bench-env-isolation-1210): opencode V2
# пишет session_v2 в $XDG_DATA_HOME/opencode/opencode.db. Без этого сессии бенча
# попадали в ОБЩУЮ базу (~/.local/share/opencode) — проверено живым прогоном 16.12
# (session_v2 5388→5389, bench-dir 1786→1787). HOME не подменяем (ломает авторизацию),
# а вот XDG_DATA_HOME — можно и нужно.
BENCH_DATA = "/tmp/opencode/bench-data"



# Инцидент 11.12: раннер отдавал модели ВЕСЬ env, включая ключи провайдеров, а
# модель с доступом к инструментам читала ФС вне песочницы (F5 вернул реальные
# суммы аккаунта, /etc/hostname прочитан). Теперь env — белый список.
ENV_ALLOW = (
    "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "SHELL", "USER",
    "TMPDIR", "XDG_RUNTIME_DIR", "DISPLAY", "XDG_DATA_HOME",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
    "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR",
)



SANDBOX_PERMISSION = (
    '"permission": {'
    '"bash": {"*": "deny"}, "edit": "deny", "read": "deny", "write": "deny", '
    '"webfetch": "deny", "list": "deny", "grep": "deny", "glob": "deny"'
    '}'
)



def _replace_permission(text: str):
    """Заменить блок permission строгим (баланс скобок), либо вставить при его отсутствии."""
    key = '"permission"'
    start = text.find(key)
    if start >= 0:
        brace = text.find("{", start)
        if brace < 0:
            return None
        depth, i = 0, brace
        while i < len(text):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        if depth != 0:
            return None
        rest = text[i + 1:]
        sep = "" if rest.lstrip().startswith((",", "}")) else ","
        return text[:start] + SANDBOX_PERMISSION + sep + rest
    i = text.find("{")
    if i < 0:
        return None
    return text[:i + 1] + "\n  " + SANDBOX_PERMISSION + text[i + 1:]


def _append_permissions_deny(text: str):
    """Дописать в КОНЕЦ массива permissions правило deny на всё.

    CLI 2.5 читает только `permissions` (массив правил V2); объект `permission`
    (V1-формат, который мы вставляли) игнорируется молча — поэтому запрет не
    действовал (16.12: модель выполнила shell и получила HELLO_FROM_BENCH).
    Семантика: последний совпавший матч побеждает; wildcard `"*"` для action
    есть в базовой политике. Значит наше правило должно быть последним в
    массиве. Правим текст (JSONC с комментариями), не парсим/пересобираем.
    """
    key = '"permissions"'
    i = text.find(key)
    if i < 0:
        return None
    j = text.find("[", i)
    if j < 0:
        return None
    depth, k = 0, j
    in_str, esc = False, False
    while k < len(text):
        ch = text[k]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    break
        k += 1
    if depth != 0:
        return None
    head = text[:k].rstrip()
    had_trailing_comma = head.endswith(",")
    if had_trailing_comma:
        head = head[:-1].rstrip()
    rule = '\n    { "action": "*", "resource": "*", "effect": "deny" }\n  '
    return head + "," + rule + text[k:]


BENCH_AGENT = "bench-iso"

# Агент-запретитель: правила агента в склейке идут ПОСЛЕДНИМИ (дока: lower-priority
# конфиг → global → agent rules), поэтому только они реально перекрывают
# `allow shell *` из глобального конфига. Проверено 16.12: deny в `permissions`
# нашего документа (и в начале, и в конце) НЕ работал — shell выполнялся; а
# `--agent bench-iso` с этим правилом — shell недоступен.
BENCH_AGENT_CONFIG = (
    '"agents": { "' + BENCH_AGENT + '": { "description": "bench isolated: tools denied", '
    '"mode": "primary", "permissions": [ { "action": "*", "resource": "*", '
    '"effect": "deny" } ] } }'
)


def _patch_agents(text: str):
    """Вписать агента-запретителя в секцию agents (или добавить её)."""
    key = '"agents"'
    i = text.find(key)
    if i >= 0:
        j = text.find("{", i)
        if j < 0:
            return None
        depth, k = 0, j
        in_str, esc = False, False
        while k < len(text):
            ch = text[k]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
            k += 1
        if depth != 0:
            return None
        return text[:i] + BENCH_AGENT_CONFIG + text[k + 1:]
    # секции нет — вставляем перед финальной }
    z = text.rfind("}")
    if z < 0:
        return None
    return text[:z] + ",\n  " + BENCH_AGENT_CONFIG + "\n" + text[z:]


def _auth_paths():
    real = os.path.expanduser("~/.local/share/opencode/auth.json")
    dst = os.path.join(BENCH_DATA, "opencode", "auth.json")
    return real, dst


def _link_auth() -> None:
    """Плейсхолдер под ro-bind авторизации в XDG-данные бенча (CLI её там ищет).

    С 16.12 XDG_DATA_HOME бенча = BENCH_DATA: CLI ищет auth в
    $XDG_DATA_HOME/opencode/auth.json. Но СИМЛИНК на реальный путь больше не
    работает: rw-монтирование ~/.local/share/opencode из bwrap убрано (ЦУ
    bwrap-зонд 16.12 — auth.json и общая база были видны из песочницы), и
    симлинк внутри bwrap вёл бы в пустоту. Поэтому здесь пустой файл-заглушка
    (секретов на хосте в bench-data нет), а реальный auth подкладывается
    ro-bind-ом одного файла внутри bwrap (см. _bwrap).
    """
    real, dst = _auth_paths()
    if not os.path.exists(real):
        return
    try:
        os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
        if os.path.islink(dst):
            os.unlink(dst)
        if not os.path.exists(dst):
            with open(dst, "w", encoding="utf-8"):
                pass
    except OSError:
        pass


def _sandbox_config():
    """Копия основного конфига + запрет инструментов (инцидент 11.12).

    Конфиг песочницы НЕ заменяет основной: в нём нет провайдеров, и прогон падал
    `no_route` (проверено 11.12). Поэтому берём основной конфиг и вставляем
    permission; комментарии JSONC при этом не трогаем — вставка текстом.
    """
    base = os.environ.get("OPENCODE_CONFIG") or os.path.expanduser("~/.config/opencode/opencode.jsonc")
    try:
        text = open(base, encoding="utf-8").read()
    except OSError:
        return None
    patched = _replace_permission(text)
    if patched is None:
        return None
    # V2: запрет — массивом permissions (объект permission не читается CLI 2.5).
    patched = _append_permissions_deny(patched)
    if patched is None:
        return None
    # Реально действует только агент: его правила идут последними в склейке.
    patched = _patch_agents(patched)
    if patched is None:
        return None
    out = os.path.join(_sandbox(), "opencode-sandbox.json")
    try:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(patched)
    except OSError:
        return None
    return out


BWRAP = "/usr/bin/bwrap"




def _stage_attachment(path):
    """Скопировать вложение в песочницу (rw) и вернуть её путь.

    CLI резолвит `-f` относительно cwd = песочница; путь в копии инструмента
    внутри bwrap не виден (или виден ro, но CLI его не находит). Копия в
    песочнице решает обе проблемы и не открывает модель копию инструмента.
    """
    import shutil

    dst_dir = os.path.join(_sandbox(), "attachments")
    os.makedirs(dst_dir, mode=0o700, exist_ok=True)
    dst = os.path.join(dst_dir, os.path.basename(path))
    if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(path):
        shutil.copy2(path, dst)
    return dst

def _copy_root():
    """Корень копии инструмента (там, где tools/bench/assets) — виден в bwrap ro."""
    return os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))

def _bwrap(cmd, home_dir):
    """Обернуть команду в bubblewrap: ФС хоста модели не видна (ИНЦИДЕНТ 11.12).

    Модель через инструменты прочитала /etc/hostname и наш аккаунт провайдера;
    permission из конфига в --standalone не применялся (проверено: после deny
    модель всё равно прочитала файл). Изоляция — на уровне ОС: /etc под tmpfs
    (только resolv/hosts/passwd/ssl), /home под tmpfs, нужное — монтируется точечно.
    """
    if not os.path.exists(BWRAP):
        return cmd, None
    real_home = os.path.expanduser("~")
    args = [
        BWRAP, "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/lib", "/lib",
    ]
    for extra in ("/lib64", "/bin", "/sbin"):
        if os.path.exists(extra):
            args += ["--ro-bind", extra, extra]
    args += [
        "--tmpfs", "/etc",
        "--ro-bind", "/etc/ssl", "/etc/ssl",
        "--ro-bind", "/etc/passwd", "/etc/passwd",
        "--ro-bind", "/etc/group", "/etc/group",
        "--ro-bind", "/etc/nsswitch.conf", "/etc/nsswitch.conf",
        "--proc", "/proc", "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--tmpfs", real_home,
    ]
    for p in ("/etc/resolv.conf", "/etc/hosts", "/etc/localtime"):
        if os.path.exists(p):
            args += ["--ro-bind", p, p]
    # точечно: бинарь, конфиг (ro), база и состояние (rw), песочница (rw)
    for ro in (os.path.join(real_home, ".opencode"),
               os.path.join(real_home, ".config", "opencode")):
        if os.path.exists(ro):
            args += ["--ro-bind", ro, ro]
    # Копия инструмента (tasks + assets) — ro внутри bwrap. Без этого vision
    # падал «File not found: .../bench-origin/.../assets/...» и помечался как
    # transport (P0 Ротатора 11.12): файл не пропал, он не смонтирован.
    copy_root = _copy_root()
    if os.path.isdir(copy_root):
        args += ["--ro-bind", copy_root, copy_root]
    # НЕ монтируем rw ~/.local/share/opencode и ~/.local/state/opencode (дефект
    # 16.12, нашёл ЦУ bwrap-зондом): через них shell видел auth.json и общую
    # базу (2.3 ГБ) и мог их менять — изоляция держалась только на флагах CLI.
    # Теперь данные бенча в BENCH_DATA (XDG_DATA_HOME), а из авторизации виден
    # ТОЛЬКО один файл (ro-bind ниже); в песочнице — bench-data и home_dir.
    if os.path.exists(home_dir):
        args += ["--bind", home_dir, home_dir]
    # Изоляция данных бенча: /tmp под tmpfs (стирается с выходом) — свой каталог
    # данных монтируем rw отдельно, чтобы база сессий оставалась на хосте и не
    # была общей. Без этого XDG_DATA_HOME указывал бы в tmpfs и пропадал.
    try:
        os.makedirs(os.path.join(BENCH_DATA, "opencode"), mode=0o700, exist_ok=True)
    except OSError:
        pass
    if os.path.isdir(BENCH_DATA):
        args += ["--dir", "/tmp/opencode", "--bind", BENCH_DATA, BENCH_DATA]
    # Авторизация: только ОДИН файл ro-bind в bench-data — не каталог
    # ~/.local/share/opencode (иначе общая база и auth видны из shell — ЦУ зонд).
    _link_auth()
    real_auth, dst_auth = _auth_paths()
    if os.path.exists(real_auth) and os.path.exists(dst_auth):
        args += ["--ro-bind", real_auth, dst_auth]
    args += ["--chdir", home_dir, "--setenv", "HOME", real_home]
    return args + list(cmd), "bubblewrap"


def _classify_error_kind(text):
    """Отличить «наш файл не смонтирован» от сбоя канала.

    P0 Ротатора 11.12: `vision` падал на отсутствующем assets-файле внутри
    bwrap, но помечался `transport` — и это читалось как «провайдер подвёл».
    Нехватка нашего файла — дефект среды (fixture_missing), не канала.
    """
    low = str(text or "").lower()
    if not low:
        return "transport"
    missing = ("file not found", "no such file", "enoent", "cannot find the file",
               "файл не найден", "нет такого файла")
    ours = ("tools/bench/assets/", "bench-origin/", "bench-sandbox/",
            "attachment", "вложен")
    if any(k in low for k in missing) and any(k in low for k in ours):
        return "fixture_missing"
    return "transport"

def _safe_env():
    """Окружение прогона: белый список, HOME в песочнице, инструменты запрещены."""
    home = _sandbox()
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    # HOME НЕ подменяем: с пустым HOME у CLI нет базы провайдеров и он отвечает
    # no_route (проверено 11.12 двукратно). Изоляция держится не на HOME, а на
    # запрете инструментов: модели нечем читать ФС, даже если путь известен.
    env.setdefault("HOME", os.path.expanduser("~"))
    env["ROTATOR_DISABLED"] = "1"
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    # Изоляция сессий бенча: данные V2 (session_v2) — в свою базу, не в общую.
    env["XDG_DATA_HOME"] = BENCH_DATA
    _link_auth()
    cfg = _sandbox_config()
    if cfg:
        env["OPENCODE_CONFIG"] = cfg
    return env

def _sandbox():
    try:
        os.makedirs(SANDBOX, mode=0o700, exist_ok=True)
    except OSError:
        pass
    return SANDBOX


def call_model(model_id, prompt, attachments=None):
    """Вызвать модель.

    Возвращает dict:
      ok, text, error, error_kind, duration (wall, с CLI),
      model_ms (от первого до последнего события модели), cost, tokens, raw
    """
    start = time.time()
    cmd = [
        "opencode", "run",
        # --standalone НЕ используется при вложениях: в этой сборке `-f` +
        # --standalone зависает (проверено 11.12: 90 с без вывода, вне bwrap,
        # с --auto и без), а без --standalone тот же вызов отвечает за 19 с.
        # Поэтому vision идёт через службу; это фиксируется в отчёте.
        *([] if attachments else ["--standalone"]),
        # Агент-запретитель: его permissions идут последними и перекрывают
        # `allow shell *` глобального конфига (иначе модель выполняла shell).
        "--agent", BENCH_AGENT,
        "-m", model_id,
        "--format", "json",
    ]
    if attachments:
        staged = []
        for a in attachments:
            full = a if os.path.isabs(a) else os.path.join(_copy_root(), a)
            if not os.path.exists(full):
                # Наш файл отсутствует — это fixture_missing, не канал (P0 11.12)
                return _failure(f"fixture_missing: {a}", "fixture_missing",
                                time.time() - start)
            staged.append(_stage_attachment(full))
        for full in staged:
            cmd.extend(["-f", full])
    # Промпт — через stdin, НЕ аргументом: argv ограничен MAX_ARG_STRLEN (128 КБ),
    # и задача с большим промптом падала Errno 7, записываясь как ошибка модели
    # (Ротатор 11.12, карта глюков п.30). Класс INC-28: инструмент говорит
    # «модель не смогла» там, где не смог аргумент.
    cmd, sandbox_kind = _bwrap(cmd, _sandbox())
    try:
        r = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            cwd=_sandbox(),
            env=_safe_env(),
        )
    except subprocess.TimeoutExpired:
        return _failure("timeout", "transport", time.time() - start)
    except OSError as e:
        # Errno 7 (E2BIG): аргумент/окружение не влезли — это НЕ ошибка модели.
        kind = "argument_limit" if getattr(e, "errno", None) == 7 else "transport"
        return _failure(f"{kind}: {e}", kind, time.time() - start)
    except Exception as e:  # noqa: BLE001
        return _failure(str(e), "transport", time.time() - start)

    duration = time.time() - start
    parsed = _parse_events(r.stdout)
    if parsed.get("first_ts"):
        parsed["startup_ms"] = int(parsed["first_ts"] - start * 1000)

    if parsed["error"]:
        return {
            "ok": False, "text": parsed["text"], "error": parsed["error"],
            "error_kind": _classify_error_kind(parsed["error"]),
            "duration": duration,
            "model_ms": parsed["model_ms"], "startup_ms": parsed["startup_ms"],
            "cost": parsed["cost"],
            "tokens": parsed["tokens"], "raw": r.stdout[:2000],
            "limit": classify_limit(str(parsed["error"]))[0],
            "limit_text": classify_limit(str(parsed["error"]))[1],
        }

    if r.returncode != 0 and not parsed["text"]:
        return {
            "ok": False, "text": "", "error": (r.stderr or "")[:400],
            "error_kind": _classify_error_kind(r.stderr), "duration": duration,
            "model_ms": parsed["model_ms"], "startup_ms": parsed["startup_ms"],
            "cost": parsed["cost"],
            "tokens": parsed["tokens"], "raw": r.stdout[:2000],
        }

    return {
        "ok": True, "text": parsed["text"], "error": None, "error_kind": None,
        "duration": duration, "model_ms": parsed["model_ms"],
        "startup_ms": parsed["startup_ms"],
        "cost": parsed["cost"], "tokens": parsed["tokens"],
        "raw": r.stdout[:2000],
        "limit": classify_limit(" ".join(parsed.get("errors") or []))[0],
        "limit_text": classify_limit(" ".join(parsed.get("errors") or []))[1],
    }



def classify_limit(text: str):
    """Чей это лимит — наш тариф или провайдерский (Кафедра, протокол free-tier).

    Нужно, чтобы `transport_partial` не требовал чтения текста руками: поле
    `limit` заполняет раннер. Классификация в одном месте.
    """
    t = (text or "").lower()
    if "free usage limit" in t:
        return "free_tier", text[:120]
    if "daily usage limit" in t or "provider.quota" in t or "quota exceeded" in t:
        return "provider_quota", text[:120]
    if "429" in t or "temporarily overloaded" in t or "rate limit" in t:
        return "overload", text[:120]
    if "no-route" in t or "model unavailable" in t:
        return "no_route", text[:120]
    return None, None


def _failure(error, kind, duration):
    limit, limit_text = classify_limit(str(error))
    return {"ok": False, "text": "", "error": error, "error_kind": kind,
            "duration": duration, "model_ms": None, "startup_ms": None,
            "cost": 0.0, "tokens": {}, "raw": "",
            "limit": limit, "limit_text": limit_text}


def _parse_events(stdout):
    """Разобрать NDJSON-поток opencode run.

    Достаёт: текст, ошибку провайдера, стоимость, токены и «время модели» —
    окно от первого до последнего события (без запуска CLI и создания сессии,
    иначе порог задержки в fast-гейте мерил бы node, а не модель).
    """
    texts, errors, first_ts, last_ts = [], [], None, None
    cost, tokens = 0.0, {"input": 0, "output": 0, "reasoning": 0}

    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            texts.append(line)
            continue
        if not isinstance(ev, dict):
            continue

        ts = ev.get("timestamp")
        if isinstance(ts, (int, float)):
            first_ts = ts if first_ts is None else min(first_ts, ts)
            last_ts = ts if last_ts is None else max(last_ts, ts)

        # Ошибка провайдера/маршрута: {"type":"error","error":{...}}
        if ev.get("type") == "error":
            err = ev.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            errors.append(str(msg or "provider error"))
            continue

        part = ev.get("part")
        if isinstance(part, dict):
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            if part.get("type") == "step-finish":
                c = part.get("cost")
                if isinstance(c, (int, float)):
                    cost += float(c)
                t = part.get("tokens") or {}
                for k in tokens:
                    v = t.get(k)
                    if isinstance(v, (int, float)):
                        tokens[k] += int(v)

        # Другие форматы событий (не V2)
        for key in ("text", "content", "message"):
            v = ev.get(key)
            if isinstance(v, str) and v.strip():
                texts.append(v)
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        texts.append(item["text"])

    model_ms = None
    if first_ts is not None and last_ts is not None and last_ts >= first_ts:
        model_ms = last_ts - first_ts

    return {
        "text": "\n".join(texts).strip(),
        "error": "; ".join(errors) if errors else None,
        "cost": round(cost, 8),
        "tokens": tokens,
        "model_ms": model_ms,
        "first_ts": first_ts,
        "startup_ms": None,
    }


def _extract_text(stdout):
    """Совместимость: только текст из потока."""
    return _parse_events(stdout)["text"]


def extract_json_object(text):
    """Вытащить первый JSON-объект из ответа модели (для структурированных задач)."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def extract_code_block(text):
    """Фолбэк для build: вытащить код из ```-блока, если модель не дала JSON."""
    if not text:
        return None
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    if m:
        return m.group(1)
    return None
