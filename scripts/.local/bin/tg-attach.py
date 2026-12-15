#!/usr/bin/env python3
"""tg-attach — fail-closed работа с вложениями топика (через БРОКЕР, без своей сессии).

Что делает:
   - --list:     metadata ВСЕХ вложений топика от любого участника —
                имена не угадываем, байты НЕ качаются;
   - --download: скачать подходящие файлы (whitelist) + SHA-256;
   - --images:   скачать изображение-медиа (photo или document с mime
                 image/*) от whitelist-отправителей + SHA-256.
Никаких отправок, никакого чтения текстов сообщений в вывод (только metadata).

Профиль и границы — из tg_profile (Environment TG_PROFILE), как у tg-read/tg-send:
   - topic:       только разрешённые темы профиля (allowed_topics);
   - отправители: профиль задаёт attach_senders / attach_image_senders;
   - префикс:     профиль задаёт attach_prefix ('' = без фильтра по имени);
   - каталог:     state_dir профиля, attach/<topic>/ (0700).

Переписан 15.12 (распоряжение владельца через sysop, проект «Eva, bros»):
прежняя версия держала прямой Telethon и файл сессии ssa.session, которого после
перехода на единый вход (канон «один вход на аккаунт») не существует — то есть
инструмент был мёртв и нарушал канон (второй потребитель ключа). Теперь сессию
открывает только брокер.

Жёсткие рамки (сохранены из версии инцидента 2026-10-14):
   - секретоподобные файлы (.pem/.key/.env/id_rsa/*private* и т.п.) — НЕ качать,
     только признак secret-suspect-REFUSED;
   - тексты сообщений и байты в stdout не попадают;
   - --list/--download/--images взаимоисключаемы; без режима — отказ.

Использование:
  python3 tg-attach.py --help
  python3 tg-attach.py --topic 12 --list [--limit N]
  python3 tg-attach.py --topic 12 --download [--limit N]
  python3 tg-attach.py --topic 12 --images [--limit N]

Зависимость: живой брокер (systemctl --user start tg-broker.service).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import tg_profile as tp  # noqa: E402
import tg_broker_client as bc  # noqa: E402

ALLOWED_SCOPE: set[int] = set(tp.profile().get("allowed_topics") or [])
SENDERS = tuple(str(s).lower() for s in (tp.profile().get("attach_senders") or ()))
IMAGE_SENDERS = tuple(str(s).lower()
                       for s in (tp.profile().get("attach_image_senders") or SENDERS))
PREFIX = str(tp.profile().get("attach_prefix") or "").strip()

SECRET_HINTS = (".pem", ".key", ".env", "id_rsa", "private", ".pfx", ".p12",
                "credentials", "secret")

_ENV_PATH, _SESSION_PATH, _STATE_DIR = tp.paths()
ATTACH_DIR = os.path.join(_STATE_DIR, "attach")

USAGE = """tg-attach --topic ID (--list | --download | --images) [--limit N]
  --topic ID   только разрешённые темы профиля (см. TG_PROFILE)
  --list       metadata ВСЕХ вложений топика от любого участника:
               filename, mime, size, classification, message_id, from —
               без текстов сообщений, без скачивания
  --download   скачать от whitelist-отправителей (+ attach_prefix профиля,
               если задан) + SHA-256; содержимое НЕ в вывод
  --images     скачать изображение-медиа (photo или document с mime image/*)
               от whitelist-отправителей + SHA-256; имя photo не угадываем —
               «{{message_id}}_photo.jpg»; секретоподобные — только признак
               secret-suspect-REFUSED; содержимое НЕ в вывод
  --limit N    сколько сообщений топика сканировать (default 50, max 200)
--list, --download и --images вместе — отказ; без режима — отказ (fail-closed).
Вывод: только metadata JSON-строками {{topic, message_id, from, filename, mime,
size, classification, path?, sha256?}}. Тексты и байты — никогда.

Сессию открывает только брокер (канон: один вход на аккаунт). Границы профиля:
  темы: {topics} · отправители: {senders}{prefix_note}
"""


def looks_secret(name: str, mime: str) -> bool:
    blob = f"{name} {mime}".lower()
    return any(h in blob for h in SECRET_HINTS)


def classify(mime: str, name: str) -> str:
    mime = (mime or "").lower()
    if mime.startswith("image/"):
        return "image"
    if mime == "application/pdf":
        return "document-pdf"
    if mime in ("application/zip", "application/x-rar",
                "application/x-7z-compressed", "application/gzip"):
        return "archive"
    if mime.startswith(("text/", "application/json")):
        return "text-data"
    if mime.startswith(("application/x-msdownload", "application/x-sh",
                        "application/x-executable")):
        return "executable-suspicious"
    return "document-other"


def _norm_sep(s: str) -> str:
    return s.lower().replace("_", " ").replace("-", " ")


def _prefix_match(name: str, prefix: str) -> bool:
    return _norm_sep(name).startswith(_norm_sep(prefix))


def _local_path(message_id: int, name: str) -> str:
    if not name:
        return ""
    safe = _safe_name(name)
    p = os.path.join(ATTACH_DIR, _safe_name(f"{message_id}_{safe}"))
    return p if os.path.exists(p) else ""


def _safe_name(name: str) -> str:
    return "".join(c for c in name if c not in "/\\\0").strip() or "file"


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _broker_download(topic: int, message_id: int, filename: str) -> dict:
    """Скачивание через брокер: файл ляжет в state_dir профиля, вернётся sha."""
    res = bc.call("download", profile=tp.get_profile(), target=topic,
                  message_id=message_id, timeout=600)
    if not res.get("ok"):
        raise RuntimeError(f"брокер отказал: {res.get('error')}")
    return res


def _main(argv: list[str]) -> None:
    limit = 50
    topic = None
    known_vals: set[str] = set()
    if "--limit" in argv:
        i = argv.index("--limit")
        limit = min(int(argv[i + 1]), 200)
        known_vals.add(argv[i + 1])
    if "--topic" in argv:
        i = argv.index("--topic")
        topic = int(argv[i + 1])
        known_vals.add(argv[i + 1])
    want_list = "--list" in argv
    want_download = "--download" in argv
    want_images = "--images" in argv
    modes = [m for m, on in (("list", want_list),
                             ("download", want_download),
                             ("images", want_images)) if on]
    if len(modes) > 1:
        sys.exit("tg-attach: --list, --download и --images вместе — отказ "
                 "(см. --help)")
    mode = modes[0] if modes else None
    allowed = {"--limit", "--topic", "--list", "--download",
               "--images"} | known_vals
    stray = [a for a in argv if a not in allowed]
    if stray:
        sys.exit(f"tg-attach: неизвестные аргументы {stray} — отказ (см. --help)")
    if topic is None:
        sys.exit("tg-attach: нет --topic ID — отказ (fail-closed; см. --help)")
    if not ALLOWED_SCOPE or topic not in ALLOWED_SCOPE:
        sys.exit(f"tg-attach: topic {topic} вне разрешённого scope профиля "
                 f"{tp.get_profile()} (разрешён: {sorted(ALLOWED_SCOPE)}) — отказ")
    if mode is None:
        sys.exit("tg-attach: нет режима (--list, --download или --images) — "
                 "отказ (fail-closed)")

    if not bc.available(wait_sec=10):
        sys.exit("tg-attach: брокер недоступен — запусти "
                 "systemctl --user start tg-broker.service (сессию открывает "
                 "только брокер; прямой коннект запрещён)")

    res = bc.call("read", profile=tp.get_profile(), target=topic,
                  limit=limit, min_id=0, timeout=90)
    if not res.get("ok"):
        sys.exit(f"tg-attach: брокер: {res.get('error')}")

    topic_dir = os.path.join(ATTACH_DIR, str(topic))
    os.makedirs(topic_dir, mode=0o700, exist_ok=True)
    os.chmod(topic_dir, 0o700)

    found = []
    for m in sorted(res.get("messages") or [], key=lambda x: x.get("id", 0)):
        row = m.get("row") or {}
        name = str(row.get("filename") or "")
        mime = str(row.get("mime") or "")
        size = int(row.get("size") or 0)
        sender = str(row.get("from") or "").strip()
        rtype = str(row.get("type") or "")
        if rtype not in ("file", "photo") or not (name or mime.startswith("image/")):
            continue

        if mode == "list":
            if rtype != "file" or not name:
                continue  # photo без имени: прежний охват --list
            meta = {"topic": topic, "message_id": m.get("id"),
                    "from": sender, "filename": name, "mime": mime,
                    "size": size, "classification": classify(mime, name)}
            if looks_secret(name, mime):
                meta["classification"] = "secret-suspect"
            local = _local_path(m.get("id"), name)
            if local:
                meta["path"] = local
                meta["sha256"] = _sha256(local)
            found.append(meta)
            continue

        if mode == "images":
            if sender.lower() not in IMAGE_SENDERS:
                continue
            if rtype != "photo" and not mime.lower().startswith("image/"):
                continue
            fname = name or f"{m.get('id')}_photo.jpg"
            if rtype == "photo" and not name:
                fname = f"{m.get('id')}_photo.jpg"
                mime = "image/jpeg"
            meta = {"topic": topic, "message_id": m.get("id"),
                    "from": sender, "filename": fname, "mime": mime,
                    "size": size, "classification": classify(mime, fname)}
            if looks_secret(fname, mime):
                meta["classification"] = "secret-suspect-REFUSED"
                found.append(meta)
                continue
            try:
                dl = _broker_download(topic, m.get("id"), fname)
            except RuntimeError as exc:
                meta["error"] = str(exc)
                found.append(meta)
                continue
            meta["path"] = dl.get("path")
            meta["sha256"] = dl.get("sha256")
            meta["size"] = int(dl.get("size") or size)
            found.append(meta)
            continue

        # --download: whitelist-отправитель + префикс профиля (если задан)
        if not name or (PREFIX and not _prefix_match(name, PREFIX)):
            continue
        if SENDERS and sender.lower() not in SENDERS:
            continue
        meta = {"topic": topic, "message_id": m.get("id"),
                "from": sender, "filename": name, "mime": mime,
                "size": size, "classification": classify(mime, name)}
        if looks_secret(name, mime):
            meta["classification"] = "secret-suspect-REFUSED"
            found.append(meta)
            continue
        try:
            dl = _broker_download(topic, m.get("id"), name)
        except RuntimeError as exc:
            meta["error"] = str(exc)
            found.append(meta)
            continue
        meta["path"] = dl.get("path")
        meta["sha256"] = dl.get("sha256")
        meta["size"] = int(dl.get("size") or size)
        found.append(meta)

    for row in found:
        print(json.dumps(row, ensure_ascii=False))
    sys.stderr.write(f"tg-attach: topic={topic} mode={mode} "
                     f"профиль={tp.get_profile()} вложений={len(found)}\n")


def main(argv: list[str]) -> None:
    if "--help" in argv or "-h" in argv:
        prefix_note = f" · префикс «{PREFIX}»" if PREFIX else " · префикс не задан"
        print(USAGE.format(topics=sorted(ALLOWED_SCOPE),
                           senders=sorted(SENDERS) or "— (любой)",
                           prefix_note=prefix_note))
        return
    _main(argv)


if __name__ == "__main__":
    main(sys.argv[1:])