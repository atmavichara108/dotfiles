#!/usr/bin/env python3
"""verify_package.py — структурная проверка пакета vk-first-touch.

Проверяет:
  1. состав пакета (SKILL.md, gate/vk_send_gate.py, gate/plugin-template.ts,
     selftest.py, README.md);
  2. фронтматтер SKILL.md (name, description);
  3. самотесты (selftest.py, rc=0).

Вердикт: PASS (rc=0) / FAIL (rc=1). Без PASS пакет не считается укреплённым
(приёмка выпуска — verifier, Р-109; этот скрипт — структурный слой приёмки).
"""
import re
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).parent

REQUIRED = [
    "SKILL.md",
    "gate/vk_send_gate.py",
    "gate/plugin-template.ts",
    "selftest.py",
    "README.md",
]


def main() -> int:
    fails = []

    for rel in REQUIRED:
        p = PKG / rel
        if not p.exists() or p.stat().st_size == 0:
            fails.append(f"нет файла или пустой: {rel}")

    skill = (PKG / "SKILL.md").read_text(encoding="utf-8") if (PKG / "SKILL.md").exists() else ""
    m = re.match(r"^---\n(.*?)\n---\n", skill, re.DOTALL)
    if not m:
        fails.append("SKILL.md: нет YAML-фронтматтера")
    else:
        fm = m.group(1)
        for field in ("name:", "description:"):
            if not re.search(rf"^{re.escape(field)}\s*\S", fm, re.MULTILINE):
                fails.append(f"SKILL.md: фронтматтер без поля {field}")

    p = subprocess.run([sys.executable, str(PKG / "selftest.py")], capture_output=True, text=True)
    if p.returncode != 0:
        fails.append(f"selftest.py: rc={p.returncode}\n{p.stdout}{p.stderr}")

    if fails:
        print("verify_package: FAIL")
        for f in fails:
            print(f"  - {f}")
        return 1
    print("verify_package: PASS — состав, фронтматтер, самотесты (4/4)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
