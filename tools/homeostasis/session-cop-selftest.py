#!/usr/bin/env python3
"""selftest: session-cop — резолв агентов (нормализация, слои, алиасы, Dr.Who).

Детерминированно, без сети и без API: чистые функции + временные каталоги.
Коды: 0 = PASS; 1 = FAIL.
"""
import importlib.util
import os
import tempfile

SC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "session-cop.py")
spec = importlib.util.spec_from_file_location("session_cop", SC_PATH)
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)

fails = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name:52s} {detail}")
    if not cond:
        fails.append(name)


# --- нормализация: слэши, пробелы, точки, алиасы ---
check("normalize: UI/UX-Dev → ui-ux-dev", sc.normalize_agent("UI/UX-Dev") == "ui-ux-dev")
check("normalize: Dr.Who → dr-who", sc.normalize_agent("Dr.Who") == "dr-who")
check("normalize: AllIs Maya → allismaya (алиас)", sc.normalize_agent("AllIs Maya") == "allismaya")
check("normalize: SerO → obsidian-servant (алиас)", sc.normalize_agent("SerO") == "obsidian-servant")
check("normalize: **SerO** (markdown) → obsidian-servant", sc.normalize_agent("**SerO**") == "obsidian-servant")
check("normalize: Master-FreeLa → master-freela", sc.normalize_agent("Master-FreeLa") == "master-freela")
check("normalize: AllIsMaya → allismaya", sc.normalize_agent("AllIsMaya") == "allismaya")

# --- слои резолва: project/.opencode/agent → project/.opencode/agents → global ---
with tempfile.TemporaryDirectory() as tmp:
    proj = os.path.join(tmp, "proj")
    glob = os.path.join(tmp, "global")
    os.makedirs(os.path.join(proj, ".opencode", "agent"))
    os.makedirs(os.path.join(proj, ".opencode", "agents"))
    os.makedirs(glob)
    sc.GLOBAL_AGENT_DIR = glob

    open(os.path.join(proj, ".opencode", "agent", "senior-dev.md"), "w").close()
    open(os.path.join(proj, ".opencode", "agents", "hr-custodian.md"), "w").close()
    open(os.path.join(glob, "master-enginer.md"), "w").close()
    open(os.path.join(glob, "obsidian-servant.md"), "w").close()

    ok1 = sc.resolve_agent_file("Senior-dev", proj)
    check("слой project/.opencode/agent", bool(ok1) and ok1.endswith(".opencode/agent/senior-dev.md"))
    ok2 = sc.resolve_agent_file("HR-custodian", proj)
    check("слой project/.opencode/agents", bool(ok2) and ok2.endswith(".opencode/agents/hr-custodian.md"))
    ok3 = sc.resolve_agent_file("Master-enginer", proj)
    check("глобальный слой ~/.config/opencode/agent", bool(ok3) and ok3.startswith(glob))
    ok4 = sc.resolve_agent_file("SerO", proj)
    check("алиас SerO → obsidian-servant (глобальный)", bool(ok4) and ok4.endswith("obsidian-servant.md"))
    ok5 = sc.resolve_agent_file("No-such-agent", proj)
    check("неизвестный агент → None (реальная находка)", ok5 is None)

    cands = sc.agent_file_candidates("UI/UX-Dev", proj)
    check("кандидаты: порядок проект→глобальный",
          len(cands) == 3 and cands[0].startswith(proj) and cands[2].startswith(glob)
          and cands[0].endswith("ui-ux-dev.md"))

print(f"ИТОГ: {'PASS' if not fails else 'FAIL'} — {len(fails)} fails")
raise SystemExit(1 if fails else 0)
