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
CACHE = os.path.expanduser("~/.local/state/opencode/bench/provider-models.json")
EVIDENCE = os.path.expanduser("~/.local/state/opencode/bench/provider-evidence.json")
PROXY = os.environ.get("HTTPS_PROXY") or "http://127.0.0.1:10809"
CACHE_TTL = 6 * 3600

PROVIDERS = {
    "amd-radeon": {"base": "https://developer.amd.com.cn/radeon/api/v1",
                   "auth": "amd-radeon"},
    "nvidia": {"base": "https://integrate.api.nvidia.com/v1", "auth": None},
    "opencode-go": {"base": "https://opencode.ai/inference/go/openai/v1",
                    "auth": "opencode-go"},
}


def _key(provider):
    try:
        with open(AUTH, encoding="utf-8") as f:
            auth = json.load(f)
    except OSError:
        return None
    entry = auth.get(provider)
    if isinstance(entry, dict):
        return entry.get("key")
    return None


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


DECLARED = os.environ.get("BENCH_DECLARED") or os.path.expanduser(
    "~/.local/state/opencode/bench/declared-models.json")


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
