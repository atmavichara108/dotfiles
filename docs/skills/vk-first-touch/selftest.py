#!/usr/bin/env python3
"""selftest.py — самотесты гейта первого касания VK (4 сценария, спека §3.2).

Сценарии:
  S1 годный черновик, команда без отправки  -> ALLOW-DRAFT, rc=0
  S2 мало фактов с источниками              -> DENY, rc=1, «мало фактов»
  S3 повтор первых строк с sent-log         -> DENY, rc=1, «повтор»
  S4 команда отправки без мандата           -> DENY, rc=1, «мандат»

rc=0 только если все сценарии прошли. Метаданные-only: секреты и сетевые
вызовы не используются, артефакты — синтетические во временном каталоге.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

GATE = Path(__file__).parent / "gate" / "vk_send_gate.py"

GOOD_CARD = "# Карточка лида\nНазвание: Sintech-Стом\nГород: Москва\nНиша: стоматологии\nКанал: VK\n"
GOOD_FACTS = (
    "- Факт 1: сеть клиник, 12 лет на рынке (https://example-sintech.ru, 27.12.2026)\n"
    "- Факт 2: 4 филиала, источник: https://example-sintech.ru/about (27.12.2026)\n"
    "- Факт 3: «бережно и под ключ» — слово клиентов (https://example-sintech.ru/reviews, 27.12.2026)\n"
)
GOOD_DRAFT = (
    "Добрый день! Пишу по делу: минута времени и оба поймём, зачем.\n"
    "Видел ваш сайт — 4 филиала, 12 лет. Что сейчас не получается с заявками?\n"
    "Если не актуально — скажите прямо, не буду беспокоить.\n"
)
CHECKLIST_PASS = {"passed": True, "fails": [], "variant": "A", "date": "2026-12-27"}
# CSV: поля с запятыми — в двойных кавычках (синтаксис csv, не «как в почте»).
SENT_LOG = (
    'first_line,first_line_2,text\n'
    '"Добрый день! Пишу по делу: минута времени и оба поймём, зачем.",'
    '"Видел ваш сайт — 4 филиала, 12 лет. Что сейчас не получается с заявками?",старое письмо\n'
)


def _mk(tmp: Path, *, facts: str = GOOD_FACTS, draft: str = GOOD_DRAFT,
        checklist: dict | None = CHECKLIST_PASS, sent_log: str | None = None,
        mandate: dict | None = None) -> Path:
    art = tmp / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (art / "card.md").write_text(GOOD_CARD, encoding="utf-8")
    (art / "facts.md").write_text(facts, encoding="utf-8")
    (art / "draft.txt").write_text(draft, encoding="utf-8")
    if checklist is not None:
        import json
        (art / "checklist.json").write_text(json.dumps(checklist), encoding="utf-8")
    if mandate is not None:
        import json
        (art / "mandate.json").write_text(json.dumps(mandate), encoding="utf-8")
    if sent_log is not None:
        (tmp / "sent-log.csv").write_text(sent_log, encoding="utf-8")
    return art


def _run(art: Path, command: str, sent_log: Path | None) -> tuple[int, str]:
    cmd = [sys.executable, str(GATE), "--artifacts", str(art), "--command", command]
    if sent_log is not None:
        cmd += ["--sent-log", str(sent_log)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.returncode, p.stdout


def main() -> int:
    results = []
    with tempfile.TemporaryDirectory(prefix="vft-selftest-") as td:
        tmp = Path(td)

        # S1: годный черновик, команда без флага отправки
        art = _mk(tmp / "s1")
        (tmp / "s1").mkdir(exist_ok=True)
        rc, out = _run(art, "python3 tools/vk_session.py --dm --to @lead msg.txt", None)
        results.append(("S1 годный черновик -> ALLOW-DRAFT", rc == 0 and "ALLOW-DRAFT" in out))

        # S2: мало фактов с источниками
        art = _mk(tmp / "s2", facts="- Факт 1: сеть клиник (https://example-sintech.ru)\n")
        rc, out = _run(art, "подготовка черновика", None)
        results.append(("S2 мало фактов -> DENY", rc == 1 and "мало фактов" in out))

        # S3: повтор первых строк с sent-log
        art = _mk(tmp / "s3", sent_log=SENT_LOG)
        (tmp / "s3" / "sent-log.csv").write_text(SENT_LOG, encoding="utf-8")
        rc, out = _run(art, "подготовка черновика", tmp / "s3" / "sent-log.csv")
        results.append(("S3 повтор первых строк -> DENY", rc == 1 and "повтор" in out))

        # S4: команда отправки без мандата
        art = _mk(tmp / "s4")
        rc, out = _run(art, "python3 tools/vk_session.py --dm --to @lead msg.txt --send", None)
        results.append(("S4 отправка без мандата -> DENY", rc == 1 and "мандат" in out))

    failed = [name for name, ok in results if not ok]
    for name, ok in results:
        print(f"{'PASS' if ok else 'FAIL'}: {name}")
    print(f"selftest: {len(results) - len(failed)}/{len(results)} сценариев пройдено")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
