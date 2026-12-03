"""Сторож: прогон тестов НЕ МЕНЯЕТ живые файлы состояния.

ЦУ 03.12: тесты записали 68 фикстурных строк в живой sent.jsonl —
учёт стал непригоден. Сторож падает, если живой каталог тронут прогоном.
"""
import os

import pytest

LIVE_FILES = [
    "~/.local/state/hr-tg/sent.jsonl",
    "~/.local/state/hr-tg/send-counter.json",
    "~/.local/state/hr-tg/observed.jsonl",
]


def _snap():
    out = {}
    for p in LIVE_FILES:
        path = os.path.expanduser(p)
        try:
            st = os.stat(path)
            out[p] = (st.st_mtime_ns, st.st_size)
        except OSError:
            out[p] = None
    return out


@pytest.fixture(scope="session", autouse=True)
def _live_state_untouched():
    before = _snap()
    yield
    after = _snap()
    changed = [k for k in before if before[k] != after[k]]
    assert not changed, (
        "тесты изменили живой файл состояния: " + ", ".join(changed))
