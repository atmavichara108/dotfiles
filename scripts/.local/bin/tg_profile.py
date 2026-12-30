#!/usr/bin/env python3
"""tg_profile — профили TG-мостов (ssa по умолчанию, dv — второй профиль).

Один механизм вместо размножения файлов: переменная окружения TG_PROFILE
выбирает профиль; без неё поведение побайтово как у SSA-профиля (мандат
dv-tg-gateway 2026-10-24, DoD: SSA-профиль не изменён).

Профили:
  ssa — env ~/.config/ssa-tg/tg.env, session ssa.session, группа SSA_GROUP_ID,
        живая отправка только в топик 33; чтение любого явного топика (как
        раньше); журнал ведает tg-guard (guard-journal.jsonl).
  dv  — env ~/.config/dv-tg/tg.env (заполняет владелец), session dv.session,
        группа DV_GROUP_ID (кабинет топика 1399); отправка и чтение — только
        топик 1399, отказ ДО сети; журнал ~/.local/state/dv-tg/journal.jsonl
        (метаданные + text_preview <= 200, без тел и секретов).

Секретов здесь нет и быть не может: профиль знает только ПУТИ и ID.
"""
import json
import os
import sys
import time
import fcntl

# Один вход на аккаунт, один потребитель ключа (слово владельца 02.12.2026).
# Канонический файл авторизации: сюда пишет tg-login, отсюда читает tg-broker.
# Копии (*-guard.session и любые «вторые логины» копированием) запрещены:
# именно копия ключа в двух файлах и убивала вход (AuthKeyDuplicated).
AUTH_DIR = "~/.local/state/tg-auth"
AUTH_SESSION = "~/.local/state/tg-auth/account.session"
AUTH_LOCK = "~/.local/state/tg-auth/account.session.lock"
# Сокет брокера: переопределяется env для второго экземпляра (второй аккаунт,
# Р-140). tg_broker_client.sock_path() и tg-broker.py читают одно и то же.
BROKER_SOCKET = os.environ.get(
    "TG_BROKER_SOCKET", "~/.local/state/tg-auth/broker.sock")

PROFILES = {
    "ssa": {
        "name": "ssa",
        "env_file": "~/.config/ssa-tg/tg.env",
        # Один вход на аккаунт (слово владельца 02.12.2026): канал ssa больше
        # не держит свою копию ключа, а берёт общий файл авторизации.
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/ssa-tg",
        "group_key": "SSA_GROUP_ID",
        "allowed_topics": {33},
        # Вложения (tg-attach): прежние рамки инцидента 2026-10-14, теперь
        # данными профиля, а не хардкодом скрипта (15.12, профилизация).
        "attach_prefix": "Last Login",
        "attach_senders": ("rakhamidov",),
        "attach_image_senders": ("rakhamidov", "atma_vichara108", "bykovm"),
        "read_topics": None,          # None = как раньше: любой явный топик
        "group_default": "",          # env обязателен (как раньше)
        "journal": None,              # журнал SSA — зона tg-guard
    },
    "dv": {
        "name": "dv",
        "env_file": "~/.config/dv-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/dv-tg",
        "group_key": "DV_GROUP_ID",
        "allowed_topics": {1399},
        "read_topics": {1399},
        "group_default": "-1003818507530",  # только для dry-run до создания env
        "journal": "journal.jsonl",
    },
    "serp": {
        "name": "serp",
        "env_file": "~/.config/serp-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/serp-tg",
        "group_key": "SERP_GROUP_ID",
        "allowed_topics": {186},
        "read_topics": {186},
        # тот же чат, что у SSA (t.me/c/4481532605 → -1004481532605),
        # топик 186 — сервисный центр SERPlux (мандат ЦУ 2026-10-29)
        "group_default": "-1004481532605",
        "journal": "journal.jsonl",
    },
    "portal": {
        "name": "portal",
        "env_file": "~/.config/portal-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/portal-tg",
        "group_key": "PORTAL_GROUP_ID",
        # Капитанский портал: весь чат без форум-топиков (мандат ЦУ
        # portal-profile-mandate 2026-10-29). scope = группа, не топик.
        "chat_scope": True,
        "allowed_topics": None,
        "read_topics": None,
        "group_default": "-1003786610623",
        "journal": "journal.jsonl",
    },
    "leon": {
        "name": "leon",
        # Проект 3d-site «Ле Он» (Р-145, слово владельца 30.12): группа
        # «Ле Он» -1006082525317 (не форум, chat_scope), мастер Ле Кун;
        # @AllIsMaya админ. Сессия account.session (общая, не трогать);
        # запись разрешена (проект коннектится с мастером).
        "env_file": "~/.config/portal-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/leon-tg",
        "group_key": "LEON_GROUP_ID",
        "group_default": "-1006082525317",
        "chat_scope": True,
        "allowed_topics": None,
        "read_topics": None,
        "journal": "journal.jsonl",
    },
    "drevo": {
        "name": "drevo",
        # Проект «Древо Миров» (Р-144, слово владельца 29.12): группа
        # «проект Древо Миров» -1005752373726 (форум-топиков нет, chat_scope).
        # Сессия @AllIsMaya (account.session, общая, не трогать); запись
        # разрешена — проекту нужен и send; скоуп профиля ТОЛЬКО этот чат.
        "env_file": "~/.config/portal-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/drevo-tg",
        "group_key": "DREVO_GROUP_ID",
        "group_default": "-1005752373726",
        "chat_scope": True,
        "allowed_topics": None,
        "read_topics": None,
        "journal": "journal.jsonl",
    },
    "trademind": {
        "name": "trademind",
        # Тот же Maya-аккаунт и те же ключи, что у portal: права бота —
        # рука владельца (Р-082), до них доступ через Maya-сессию.
        "env_file": "~/.config/portal-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/trademind-tg",
        "group_key": "TRADEMIND_GROUP_ID",
        # TradeMind: изолированный проект, чат «🧶Препарыночная🪢», без
        # форум-топиков (Р-082). scope = весь чат, не топик.
        "chat_scope": True,
        "allowed_topics": None,
        "read_topics": None,
        "group_default": "-1003606744594",
        "journal": "journal.jsonl",
    },
    "training": {
        "name": "training",
        # Вторая группа «💻 Препарыночная Training» — учебный канал, куда
        # наставник просит присылать разборы (слово владельца 05.12.2026).
        "env_file": "~/.config/portal-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/training-tg",
        "group_key": "TRAINING_GROUP_ID",
        "chat_scope": True,
        "allowed_topics": None,
        "read_topics": None,
        "group_default": "-1004434040445",
        "journal": "journal.jsonl",
    },
    "permapark": {
        "name": "permapark",
        # Проект PermaPark Event's (мандат ЦУ 11.12): та же Maya-сессия и те же
        # ключи, что у portal — профиль задаёт только чат и политику.
        "env_file": "~/.config/portal-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/permapark-tg",
        "group_key": "PERMAPARK_GROUP_ID",
        # Чат группы «PermaPark Event's project»; send только сюда, никаких
        # «по умолчанию в другой чат». Топики на чтение/запись — любые из этого
        # чата (шесть топиков по D-016 создаются отдельно).
        "chat_scope": True,
        "allowed_topics": None,
        "read_topics": None,
        "group_default": "-1005784465098",
        # Личные сообщения: только эти адресаты (слово владельца 12.12:
        # «@RaKhamidov можно писать ратибору в личку»). Список — в профиле, а не
        # в env: username не секрет, а env общий с portal-профилем.
        "dm_allow": ["RaKhamidov"],
        "journal": "journal.jsonl",
    },
    "hr": {
        "name": "hr",
        # Платформа recruiting-hr: множество целевых адресов (чаты резюме,
        # публичные фиды, личные диалоги). Чата в env нет и быть не должно —
        # брокер стартует без группы, цель указывается явно в каждом запросе.
        # Ключ и сессия общие (account.session); env_file может отсутствовать —
        # профиль обязан работать без него.
        "env_file": "~/.config/hr-tg/tg.env",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/hr-tg",
        "targeted": True,
        "chat_scope": True,
        # 03.12 вечер (слово владельца через ЦУ): ограничение номинальное —
        # только первое письмо новому контакту до 10.12, и та попытка
        # безвредна (Telegram не доставит). Техническая блокировка снята.
        "allow_dm": True,
        "targets_file": "~/.config/hr-tg/targets.json",
        "group_key": None,          # нет привязки к одному чату
        "group_default": None,
        "allowed_topics": None,
        "read_topics": None,
        # 22.12 (слово владельца через Смотрителя HR, hr-ic-broker-shiba-1222):
        # «шина для рекрутинга» — капитанский портал (-1003786610623), читать
        # ТОЛЬКО топик 332 (сообщения 465–469: 5 mp4); остальные топики этого
        # чата профилю hr закрыты (и без topic чат не читается). Прочие цели —
        # как раньше, без топиков.
        "topic_scoped_targets": {"-1003786610623": {332}},
        # download: видео mp4 ТОЛЬКО для scoped-цели портала (шина); лимит
        # 20 МБ и остальной белый список — без изменений; ssa/прочие профили
        # video/mp4 по-прежнему не берут.
        "download_extra_mime": ("video/mp4",),
        # 22.12 слово Смотрителя HR (hr-ic-join-discussions-1222): join — только
        # эти три дискуссионные группы (id → username для резолва), профиль hr,
        # одна попытка на группу. Анти-бан: любые другие адреса — отказ до сети.
        "join_allow": {
            "-1001350442234": "msk_rabota",
            "-1001654074911": "vahta_info",
            "-1002571010745": "moskvarabota",
            # 22.12 раунд 2 (слово Смотрителя HR, hr-ic-whitelist-round2-1222)
            "-1001580503663": "proclever_vaxta",
            "-1001520114122": "rabota_vakansii_vahtovik",
            "-1002118038288": "Rusexpertvahta",
            "-1001232705359": "rabotamigrantam",
            "-1001225729127": "poisk_raboty_otzyv",
            "-1001822676046": "svarshchiki_rabota",
        },
        # 22.12 слово владельца через Смотрителя HR (hr-ic-leave-wrong-niche-1222):
        # выйти из двух внепрофильных групп (сварка/монтаж — вне ниши «склад»);
        # только hr, одна попытка на группу, аудит.
        "leave_allow": {
            "-1001822676046": "svarshchiki_rabota",
            "-1001225729127": "poisk_raboty_otzyv",
        },
        "journal": "journal.jsonl",
    },
    "owner": {
        "name": "owner",
        # Второй аккаунт владельца @Atma_Vichara108 (Р-140, слово владельца
        # 25.12). ЧИТАЮЩИЙ профиль: send/send_file/send_dm/topic_*/join/leave
        # запрещены (read_only), read не помечает прочитанным. Сессия и lock —
        # отдельные (owner.session); account.session не трогается (канон 02.12).
        "env_file": "~/.config/ssa-tg/tg.env",   # только TG_API_ID/HASH приложения
        "session": "~/.local/state/tg-auth/owner.session",
        "state_dir": "~/.local/state/owner-tg",
        "targeted": True,
        "chat_scope": True,
        "read_only": True,
        # whitelist пишет sync Отдела HR: /home/rudra/Projects/recruiting-hr/
        # tools/b2b_tg_sync.py — только диалоги, сопоставленные с лидами B2B.
        "targets_file": "~/.config/b2b-tg/targets.json",
        "group_key": None,
        "group_default": None,
        "allowed_topics": None,
        "read_topics": None,
        "journal": "journal.jsonl",
    },
    "eva": {
        "name": "eva",
        # Заказ «Одностраничный сайт - Ева, брось!» (мандат ЦУ 14.12,
        # izz-tg-broker-down-1214). Слово владельца (basis: quoted): «это твой
        # официальный сервисный центр, ты должен общаться там с заказчицей
        # напрямую. вначале я являюсь мостом, но в процессе заказчица начинает
        # общаться с тобой напрямую когда будет присылать скриншоты на багфикс».
        # Профиль targeted: ТОЛЬКО этот чат (группа заказа), никаких «по
        # умолчанию в другой чат». Топики на чтение и запись — открытые
        # (2 ТЗ, 12 Вопрос-Ответ, 25 Инструкции); General (1) закрыт.
        # ЛС по умолчанию не разрешены: решает только владелец.
        "env_file": "~/.config/eva-tg/chat-id.conf",
        "session": "~/.local/state/tg-auth/account.session",
        "state_dir": "~/.local/state/eva-tg",
        "group_key": "EVA_GROUP_ID",
        "chat_scope": True,
        "allowed_topics": {2, 12, 25},
        "read_topics": {2, 12, 25},
        # Вложения (tg-attach): префикс не задан — качаем любые имена от
        # белого списка отправителей (заказчица и владелец; сервисный аккаунт
        # — для своих же файлов). Секретоподобные имена сканируются отдельно.
        "attach_prefix": "",
        "attach_senders": ("gelevera_eva", "atma_vichara108", "allismaya"),
        "attach_image_senders": ("gelevera_eva", "atma_vichara108", "allismaya"),
        "group_default": "-1005670540852",
        "journal": "journal.jsonl",
    },
}

PREVIEW_MAX = 200

# алиас профиля owner (название Отдела HR — про проектную обвязку B2B)
PROFILES["b2bowner"] = PROFILES["owner"]


def die(msg):
    sys.exit(f"tg-profile: {msg}")


ALIASES = {"b2bowner": "owner"}  # второй аккаунт владельца (Р-140)


def get_profile():
    """Имя профиля из TG_PROFILE (умолчание ssa). Неизвестное — отказ."""
    name = (os.environ.get("TG_PROFILE") or "ssa").strip()
    name = ALIASES.get(name, name)
    if name not in PROFILES:
        die(f"неизвестный профиль {name!r} (есть: {sorted(PROFILES)}) — отказ")
    return name


def profile(name=None):
    return PROFILES[name or get_profile()]


def paths(p=None):
    """Раскрытые пути профиля: (env_file, session, state_dir).

    Сессия у всех профилей ОДНА (AUTH_SESSION): один вход на аккаунт, один
    потребитель ключа. Профиль задаёт только чат, тему и политику доступа.
    """
    p = p or profile()
    return (os.path.expanduser(p["env_file"]),
            os.path.expanduser(AUTH_SESSION),
            os.path.expanduser(p["state_dir"]))


def journal_path(p=None):
    p = p or profile()
    if not p.get("journal"):
        return None
    return os.path.join(os.path.expanduser(p["state_dir"]), p["journal"])


def preview(text, limit=PREVIEW_MAX):
    """Обрезанный превью-текст для журнала (полное тело не пишем)."""
    t = (text or "").replace("\n", " ")
    return t[:limit]


def journal_append(row, p=None):
    """Дописать строку-мету в журнал профиля (только если профиль с журналом).

    Пишем только меты: время, профиль, действие, топик, счётчики, превью.
    Секреты не проходят через журнал по построению.
    """
    path = journal_path(p)
    if not path:
        return None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rec = {"ts": int(time.time()), "profile": (p or profile()).get("name", get_profile()),
               **row}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return path
    except Exception as e:  # noqa: BLE001 — журнал вспомогательный, не роняем мост
        sys.stderr.write(f"tg-profile: WARNING: журнал не записан ({e!r})\n")
        return None


def load_env(path):
    env = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("'\"")
    return env


def normalize_target(target):
    """Нормализовать адрес цели для белого списка профиля hr.

    username — без leading @, в нижнем регистре;
    числовой id (в т.ч. отрицательный для суперчата/канала) — как есть.
    """
    s = str(target).strip()
    if s.startswith("@"):
        s = s[1:]
    if s.lstrip("-").isdigit():
        return s
    return s.lower()


def load_targets(p=None):
    """Белый список целей профиля hr: читается из targets.json при каждом вызове.

    Правка файла действует без рестарта службы. Возвращает список
    нормализованных адресов. Отсутствующий или битый файл — пустой список
    (без падения), поэтому профиль работает и до создания файла.
    """
    p = p or profile("hr")
    path = os.path.expanduser(p.get("targets_file") or "")
    if not path:
        return []
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001 — битый файл = пустой белый список
        return []
    targets = data.get("targets", []) if isinstance(data, dict) else []
    out = []
    for t in targets:
        s = normalize_target(t)
        if s and s not in out:
            out.append(s)
    return out


def parse_proxy(url):
    """socks5://host:port -> кортеж для telethon. Пусто -> None (прямое)."""
    url = (url or "").strip()
    if not url:
        return None
    scheme, _, rest = url.partition("://")
    host, _, port = rest.partition(":")
    if not port:
        die(f"TG_PROXY {url!r}: порт не указан — ожидается host:port")
    try:
        port_num = int(port)
    except ValueError:
        die(f"TG_PROXY {url!r}: неверный порт '{port}' — ожидается число")
    if not (0 < port_num <= 65535):
        die(f"TG_PROXY {url!r}: порт вне диапазона 1..65535: {port_num}")
    return (scheme or "socks5", host, port_num)


def _key_lock_path(session_path):
    """Путь замка для сессии: у общего файла авторизации замок один на всех."""
    path = os.path.abspath(os.path.expanduser(session_path))
    auth = os.path.abspath(os.path.expanduser(AUTH_SESSION))
    return os.path.expanduser(AUTH_LOCK if path == auth else path + ".lock")


def lock_key(session_path):
    """Эксклюзивный доступ к ключу до конца процесса.

    Инвариант «один вход на аккаунт»: ключом пользуется один потребитель в
    единицу времени. Второй одновременный коннект = та самая ситуация, из-за
    которой Telegram убивает ключ навсегда (AuthKeyDuplicated).
    Замок снимается автоматически при выходе процесса.
    """
    lock_path = _key_lock_path(session_path)
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    # Коллизия на коротком чтении не должна ронять процесс: 3 попытки по 2 с.
    # Инвариант «один потребитель ключа» не ослабляется — мы просто ждём.
    last_err = None
    for attempt in (1, 2, 3):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError as e:
            last_err = e
            if attempt < 3:
                time.sleep(2)
    os.close(fd)
    die("ключ занят другим потребителем (второй Telethon-коннект) — "
        "подключение запрещено: именно оно убивает вход; "
        "если брокер жив, читайте через него (сторож/чтение по умолчанию)")
    raise SystemExit(f"tg-profile: lock: {last_err!r}")
