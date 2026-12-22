#!/usr/bin/env python3
"""Каталог скиллов Корабля: регенерация docs/skills/catalog.{json,md}.

Держатель каталога — Spellmaster; инфраструктура (генерация, проверка
видимости) — ИЦ. Руками не править: источник — файлы SKILL.md на диске.

Использование:
  python3 tools/skills/catalog.py
"""
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess

HOME = os.path.expanduser("~")
DECLARATIONS = "docs/skills/declarations.md"


def declarations():
    """status/owner/assigned из declarations.md (yaml-блок). Нет записи —
    честное «не объявлено», а не догадка (правило §9)."""
    try:
        text = open(DECLARATIONS, encoding="utf-8").read()
    except OSError:
        return {}
    import re as _re
    m = _re.search(r"```yaml\n(.*?)```", text, _re.S)
    if not m:
        return {}
    try:
        import yaml
        data = yaml.safe_load(m.group(1)) or {}
    except Exception:  # noqa: BLE001 — битый yaml не должен ломать каталог
        return {}
    return data if isinstance(data, dict) else {}


LAYERS = [
    ("global", os.path.expanduser("~/.config/opencode/skills"),
     "общий слой: все агенты, любой проект"),
    ("dotfiles", ".opencode/skills", "проект dotfiles"),
    ("vault", os.path.join(HOME, "Projects/OpenCode-Vault/.opencode/skills"), "проект волт"),
    ("ssa", os.path.join(HOME, "Projects/SSA/control/.opencode/skills"), "проект SSA"),
    ("ekstasis", os.path.join(HOME, "Projects/Ekstasis/.opencode/skills"), "проект Ekstasis"),
]


def sha12(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:12]


def meta(path):
    text = open(path, encoding="utf-8").read()
    fm = (re.search(r"^---\n(.*?)\n---", text, re.S) or [None, ""])[1]
    name = re.search(r"^name:\s*(.+)$", fm, re.M)
    desc = re.search(r"^description:\s*(.+)$", fm, re.M)
    import os as _os
    # size — СИМВОЛЫ (len(text)), size_bytes — байты: кириллица многобайтная, и
    # «8456 против 14330» — не расхождение, а разные единицы (ЦУ 11.12).
    return (name.group(1).strip() if name else "?"), \
        (desc.group(1).strip().split("\n")[0] if desc else ""), len(text), \
        _os.path.getsize(path), sha12(path)


def gitinfo(path):
    p = path.replace("~", HOME)
    r = subprocess.run(["git", "log", "-1", "--format=%h %ad", "--date=short",
                        "--", p], capture_output=True, text=True,
                       cwd=os.path.join(HOME, "dotfiles"))
    return r.stdout.strip() or "—"


def symlinked_copies():
    out = []
    for d in sorted(glob.glob(os.path.join(HOME, "Projects/*/*/.opencode/skills/*"))):
        if os.path.islink(d):
            out.append({"path": d.replace(HOME, "~"), "target": os.readlink(d)})
    return out



INSTRUMENTS = [
    ("ship-check", "tools/goal/ship-check.py", "гейт механики (41 проверка: regime verify)"),
    ("run-daily", "tools/toolbelt/run-daily.py", "единый прогон приборов кафедры"),
    ("canon-cite-check", "tools/skills/canon-cite-check.py", "ссылки канона по слоям"),
    ("crm-canon-verify", "tools/skills/crm-canon-verify.py", "пять гейтов + selftest"),
    ("catalog", "tools/skills/catalog.py", "генератор каталога скиллов"),
    ("pilot-cut", "tools/skills/pilot-cut.py", "срез телеметрии скиллов"),
    ("l9-summary", "tools/lab/l9-summary.py", "сводка журнала лаборатории"),
    ("s9-freeze", "tools/skills/s9-freeze.py", "заморозка номеров протокола"),
    ("ship-mail", "tools/ship-mail/ship-mail.sh", "почта Корабля + ack-свидетельство"),
]


def in_base(rel: str, disk_sha: str) -> bool:
    """in_base — ФАКТ «есть в origin/main», а не «файл существует» (Служитель 17.12).

    Проверка через `git cat-file -e origin/main:<путь>`; сеть не нужна, origin
    уже fetched. Пустое значение вслух не считается «в базе».
    """
    p = subprocess.run(["git", "-C", os.path.join(HOME, "dotfiles"), "show",
                        f"origin/main:{rel}"], capture_output=True)
    if p.returncode != 0:
        return False
    return hashlib.sha256(p.stdout).hexdigest()[:12] == disk_sha


def instruments():
    """Приборы кафедры: sha на момент прогона — паспорт, не слово (Р-Д-099)."""
    import hashlib
    out = []
    for name, rel, role in INSTRUMENTS:
        path = os.path.join(HOME, "dotfiles", rel)
        h = None
        if os.path.isfile(path):
            h = hashlib.sha256(open(path, "rb").read()).hexdigest()[:12]
        out.append({"name": name, "path": rel.replace("tools/", "~/dotfiles/tools/"),
                    "role": role, "sha256_12": h or "нет файла",
                    "in_base": in_base(rel, h or ""),
                    "generated": None})
    return out

def main():
    skills, layers_count = [], {}
    for layer, root, scope in LAYERS:
        root_abs = os.path.expanduser(root) if root.startswith("~") else root
        for f in sorted(glob.glob(os.path.join(root_abs, "*/SKILL.md"))):
            name, desc, size, size_bytes, h = meta(f)
            skills.append({"layer": layer, "name": name,
                           "dir": os.path.basename(os.path.dirname(f)),
                           "path": f.replace(HOME, "~"), "size": size,
                           "size_bytes": size_bytes,
                           "sha256_12": h, "description": desc[:200],
                           "scope": scope, "last_commit": gitinfo(f)})
            layers_count[layer] = layers_count.get(layer, 0) + 1
    decl = declarations()
    for skill in skills:
        d = decl.get(skill["name"]) or {}
        skill["status"] = d.get("status", "не объявлено")
        skill["owner"] = d.get("owner", "не объявлено")
        skill["assigned"] = d.get("assigned", [])
    cat = {"generated": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M%z"),
           "skills": skills, "layers": layers_count,
           "declarations_source": DECLARATIONS if decl else None,
           "symlinked_copies": symlinked_copies(),
           "instruments": {"generated_by": "catalog.py (руками не править)",
                           "items": instruments()}}
    os.makedirs("docs/skills", exist_ok=True)
    with open("docs/skills/catalog.json", "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False, indent=2)

    lines = ["# Каталог скиллов Корабля", "",
             f"Синтез: {cat['generated']}. Источник: `docs/skills/catalog.json` "
             "(генерируется `tools/skills/catalog.py`, руками не править).", "",
             "> **Держатель каталога:** Spellmaster (кафедра заклинаний).",
             "> **Инфраструктура:** ИЦ — генерация, проверка видимости "
             "(`ship-check`), исполнение правок.", "",
             "## Сводка", ""]
    for layer in layers_count:
        names = [s["name"] for s in skills if s["layer"] == layer]
        lines.append(f"- **{layer}** — {len(names)}: " +
                     ", ".join(f"`{n}`" for n in names))
    lines += ["", "## Инвентарь по слоям", "",
              "| слой | скилл | статус | владелец | описание | sha256/12 | размер | коммит |",
              "|---|---|---|---|---|---|---|---|"]
    order = {l: i for i, (l, _, _) in enumerate(LAYERS)}
    for s in sorted(skills, key=lambda x: (order.get(x["layer"], 9), x["name"])):
        lines.append(f"| {s['layer']} | `{s['name']}` | {s['status']} | {s['owner']} "
                     f"| {s['description'][:80]} | `{s['sha256_12']}` | {s['size']} "
                     f"| {s['last_commit']} |")
    lines += ["", "## Инструменты (приборы кафедры)",
              "",
              "| прибор | путь | роль | sha256/12 |",
              "|---|---|---|---|"]
    for i in cat["instruments"]["items"]:
        lines.append(f"| `{i['name']}` | `{i['path']}` | {i['role']} | "
                     f"`{i['sha256_12']}` |")
    if cat["symlinked_copies"]:
        lines += ["", "## Ссылки вместо копий (мёртвые проекты)", ""]
        for c in cat["symlinked_copies"]:
            lines.append(f"- `{c['path']}` → `{c['target']}`")
    with open("docs/skills/catalog.md", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("скиллов:", len(skills), "| по слоям:", layers_count,
          "| ссылок:", len(cat["symlinked_copies"]))


if __name__ == "__main__":
    main()
