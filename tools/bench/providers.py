#!/usr/bin/env python3
"""Доступность моделей: два независимых источника (канон Ротатора 08.12).

1. Каталог OpenCode (`GET /api/model`) — модель ЗАЯВЛЕНА в контуре и её можно
   вызвать через `opencode run -m provider/model`.
2. Список провайдера (`GET <base>/models` нашим ключом) — модель реально
   обслуживается. Является единственным доказательством «нет модели» (404 у
   провайдера), а не отсутствие в каталоге/файле-снимке: каталог бывает
   неполным (BF: два источника живости).

Статусы:
  RUNNABLE      — в каталоге и у провайдера;
  NOT_DECLARED  — у провайдера есть, в каталоге не заявлена (нужна декларация);
  GONE          — заявлена в каталоге, у провайдера нет (вызов даст 404);
  ABSENT        — нет ни в каталоге, ни у провайдера;
  UNVERIFIED    — списка провайдера получить не удалось (нет ключа/403).

Секреты не печатаются: ключ читается из auth.json и уходит только в заголовок.
"""
import json
import os
import time
import urllib.error
import urllib.request

AUTH = os.path.expanduser("~/.local/share/opencode/auth.json")
# Ключи переехали в opencode.db (таблица credential, active=1). auth.json —
# устаревший путь: для nvidia/zai в нём записей нет, и провайдер вечно получал
# UNVERIFIED (ложный статус, маскирующий настоящие проблемы). Кафедра 10.12.
DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
CACHE = os.path.expanduser("~/.local/state/opencode/bench/provider-models.json")
EVIDENCE = os.path.expanduser("~/.local/state/opencode/bench/provider-evidence.json")
PROXY = os.environ.get("HTTPS_PROXY") or "http://127.0.0.1:10809"
CACHE_TTL = 6 * 3600

PROVIDERS = {
    "amd-radeon": {"base": "https://developer.amd.com.cn/radeon/api/v1",
                   "auth": "amd-radeon"},
    "nvidia": {"base": "https://integrate.api.nvidia.com/v1", "auth": "nvidia"},
    "opencode-go": {"base": "https://opencode.ai/inference/go/openai/v1",
                    "auth": "opencode-go"},
    # адрес от Кафедры 10.12 (проверенный у провайдера, не угаданный);
    # ключ в opencode.db: integration=zai, active=1
    "zai": {"base": "https://api.z.ai/api/paas/v4", "auth": "zai"},
}


def _key(provider):
    """Ключ провайдера: сначала opencode.db (рабочий путь), затем auth.json.

    Порядок именно такой: база — то, чем реально пользуется OpenCode; файл
    оставлен как совместимость для старых провайдеров. Секрет не печатается и
    никуда, кроме заголовка запроса, не уходит.
    """
    try:
        import sqlite3

        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            row = con.execute(
                "select value from credential where integration_id=? and active=1 "
                "order by time_updated desc limit 1",
                (provider,),
            ).fetchone()
        finally:
            con.close()
        if row and row[0]:
            raw = str(row[0]).strip()
            # В credential value — JSON вида {"type": "api", "key": "…"}, а не
            # голый ключ. Отдать его целиком в заголовок = «Bearer {"type":…}»
            # → 401 (Кафедра 10.12, repro на zai). Извлекаем поле ключа.
            if raw.startswith("{"):
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    obj = None
                if isinstance(obj, dict):
                    for field in ("key", "api_key", "apiKey", "token", "value"):
                        val = obj.get(field)
                        if isinstance(val, str) and val:
                            return val
            return raw
    except Exception:
        pass  # база недоступна/схема другая — пробуем старый путь
    try:
        with open(AUTH, encoding="utf-8") as f:
            auth = json.load(f)
    except OSError:
        return None
    entry = auth.get(provider)
    if isinstance(entry, dict):
        return entry.get("key")
    return None


DECLARED = os.environ.get("BENCH_DECLARED") or os.path.expanduser(
    "~/.local/state/opencode/bench/declared-models.json")


def _load_cache():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _save_cache(cache):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, CACHE)


def provider_models(provider, refresh=False):
    """Список id моделей провайдера напрямую, или None (не удалось проверить)."""
    cfg = PROVIDERS.get(provider)
    if not cfg or not cfg.get("auth"):
        return None
    key = _key(cfg["auth"])
    if not key:
        return None

    cache = _load_cache()
    hit = cache.get(provider)
    if hit and not refresh and time.time() - hit.get("ts", 0) < CACHE_TTL:
        return hit.get("models")

    url = cfg["base"].rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"https": PROXY, "http": PROXY}))
    try:
        with opener.open(req, timeout=40) as r:
            data = json.load(r)
        models = [m.get("id") for m in (data.get("data") or data.get("models") or [])
                  if m.get("id")]
        cache[provider] = {"ts": time.time(),
                           "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "models": models}
        _save_cache(cache)
        return models
    except (urllib.error.URLError, urllib.error.HTTPError, OSError,
            json.JSONDecodeError, ValueError):
        return None


def evidence_overrides():
    """Подтверждённые прямыми запросами факты (когда у нас нет ключа провайдера)."""
    try:
        with open(EVIDENCE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def availability(model_id, declared, refresh=False):
    """Вернуть (status, evidence-строка, список моделей провайдера или None)."""
    provider, _, model = model_id.partition("/")
    prov = provider_models(provider, refresh=refresh)
    if prov is not None:
        source = f"провайдер {provider}: {len(prov)} моделей, прямой /models"
        if model in prov and declared:
            return "RUNNABLE", source, prov
        if model in prov and not declared:
            return "NOT_DECLARED", source + "; в каталоге OpenCode не заявлена", prov
        if model not in prov and declared:
            return "GONE", source + "; в каталоге заявлена, у провайдера нет", prov
        return "ABSENT", source + "; модели нет", prov

    ov = evidence_overrides().get(model_id)
    if ov:
        return ov.get("status", "UNVERIFIED"), ov.get("source", "внешнее подтверждение"), None
    return ("RUNNABLE" if declared else "UNVERIFIED",
            "каталог OpenCode; список провайдера недоступен", None)


CONFIG = os.path.expanduser("~/.config/opencode/opencode.jsonc")


def declared_models():
    """Наша ручная декларация возможностей моделей: {model_id: {capabilities}}.

    Каталог OpenCode бывает устаревшим (говорил «image», провайдер отвечал
    «does not support image input»), поэтому приоритет у нашей декларации.
    Файл необязателен: его нет — пустой словарь, и работает каталог как раньше.
    Формат: {"models": {...}} или сразу {model_id: {...}}.
    """
    try:
        with open(DECLARED, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    models = data.get("models", data)
    if not isinstance(models, dict):
        return {}
    return {k: v for k, v in models.items() if isinstance(v, dict)}


def declared_from_config(path=CONFIG):
    """Модели, объявленные в конфиге провайдеров: {provider/model: caps}.

    Нужно потому, что фоновый сервер OpenCode может отдавать устаревший каталог,
    а `opencode run --standalone` читает конфиг заново. Формат узкий: провайдеры
    в `"provider": {` на отступе 4, их модели — строки на отступе 8.
    """
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return {}
    out = {}
    provider = None
    in_models = False
    for line in lines:
        stripped = line.strip()
        if line.startswith('    "') and line.rstrip().endswith(": {") and provider is None:
            provider = stripped.split('"')[1]
            in_models = False
            continue
        if provider and line.startswith("    }"):
            provider, in_models = None, False
            continue
        if provider and stripped == '"models": {':
            in_models = True
            continue
        if provider and in_models and line.startswith("        }"):
            in_models = False
            continue
        if provider and in_models:
            m = __import__("re").match(r'\s*"([^"]+)":\s*\{(.*)\}\s*,?\s*$', line)
            if not m:
                continue
            name, body = m.group(1), m.group(2)
            caps = {}
            am = __import__("re").search(r'"attachment":\s*(true|false)', body)
            if am:
                caps["input"] = ["text", "image"] if am.group(1) == "true" else ["text"]
            tm = __import__("re").search(r'"tool_call":\s*(true|false)', body)
            if tm:
                caps["tools"] = tm.group(1) == "true"
            rm = __import__("re").search(r'"reasoning":\s*(true|false)', body)
            if rm:
                caps["reasoning"] = rm.group(1) == "true"
            out[f"{provider}/{name}"] = caps
    return out
