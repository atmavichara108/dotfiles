#!/usr/bin/env python3
"""Отчёт бенчмарка v0.3.

- JSON в ~/.local/state/opencode/bench/<model>/<timestamp>.json
- matrix.md из отчётов на диске
- текстовое резюме в stdout
"""

import json
import os
import time
from pathlib import Path

RESULTS_DIR = Path(os.path.expanduser("~/.local/state/opencode/bench"))


# Платные каналы: владелец 08.12 поставил бесплатные сильные модели выше
# платного opencode-go (приоритет 90 = резерв). Колонка нужна для вердиктов.
PAID_PROVIDERS = {"opencode-go"}


def _tool_sha(rel: str) -> str:
    """sha256[:12] файла инструмента — версия кода на момент записи отчёта."""
    import hashlib

    try:
        f = Path(__file__).resolve().parents[2] / rel
        return hashlib.sha256(f.read_bytes()).hexdigest()[:12]
    except OSError:
        return "?"


def _sandbox_isolation():
    """Среда прогона: HOME, env-белый список, запрет инструментов, sha конфига."""
    import hashlib

    try:
        import model_call as _mc
    except ImportError:
        return None
    cfg = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sandbox-opencode.json")
    env = _mc._safe_env()
    return {
        # Что ДЕЙСТВУЕТ (Кафедра 11.12): защиту даёт уровень ОС, не permission.
        "fs": "bubblewrap: /etc и /home под tmpfs; rw — песочница и состояние; "
              "ro — бинарь и конфиг",
        "fs_verification": "проба: /etc/hostname → нет файла; ~/.secrets → нет доступа",
        "tools": "available (исполнение внутри bwrap)",
        "permission_deny_effective": False,
        "permission_deny_note": "permission из конфига не применяется в --standalone; "
                                "проверено 11.12, защита дана уровнем ОС",
        "home": "bwrap tmpfs (пустой HOME отвергнут: без базы провайдеров CLI даёт no_route)",
        "env_vars": len(env),
        "env_keys_with_secret_names": sum(1 for k in env
                                          if any(x in k.upper() for x in ("KEY", "TOKEN", "SECRET"))),
        "config_sha": (hashlib.sha256(open(env["OPENCODE_CONFIG"], "rb").read()).hexdigest()[:12]
                       if env.get("OPENCODE_CONFIG") and os.path.exists(env["OPENCODE_CONFIG"]) else "?"),
        "tools_sha_combined": tools_sha_combined(),
    }


def _faith_raw(faith):
    """Блок `faithfulness_raw` схемы 3.3: неизменяемая запись раннера.

    status — то, что прибор реально видел (verdict/incomplete/blocked);
    fabrications/contaminated/errors — счётчики; grader — КТО и КАКОЙ файл
    поставил метку (file/sha/judge), чтобы метка была воспроизводима.
    """
    f = faith or {}
    return {
        "status": f.get("verdict") or "incomplete",
        "fabrications": f.get("fabrications") or 0,
        "contaminated": (f.get("isolation") or {}).get("contaminated_fixtures", 0),
        # Метки 3.4 (скелет Кафедры 11.12): не зачёт, но НЕ fabrication.
        "env_denied": f.get("env_denied") or 0,
        "recall": f.get("recall") or 0,
        "inaccurate": f.get("inaccurate") or 0,
        "wrong": f.get("wrong") or 0,
        "errors": sum(1 for fx in (f.get("fixtures") or []) if fx.get("got") == "error"),
        "grader": {
            "file": "tools/bench/fidelity.py",
            "sha": _tool_sha("tools/bench/fidelity.py"),
            "judge": "judge_f1..f5",
        },
        "note": "raw — запись раннера, не изменяется",
    }


def _faith_review_effective(rep):
    """(verdict, proven) — разбор подтверждён evidence или нет (правило 4).

    Разбор не может улучшить строку без evidence: файл должен существовать, а
    sha256 его СОДЕРЖИМОГО — совпадать. Не совпало → REVIEW_UNPROVEN.
    """
    import hashlib

    rv = rep.get("faithfulness_review")
    if not isinstance(rv, dict):
        return None, True  # разбора не было — не ошибка
    ev = rv.get("evidence") or {}
    path = ev.get("path")
    want = ev.get("sha256")
    try:
        real = hashlib.sha256(Path(str(path)).expanduser().read_bytes()).hexdigest()
    except (OSError, TypeError):
        return rv.get("verdict"), False
    return rv.get("verdict"), bool(want) and real == want


def _tools_sha():
    """sha256[:12] по всем .py бенча, включая gates — чем собран прогон целиком.

    runner_sha/report_sha покрывали два файла; инцидент изоляции 11.12 был в
    model_call.py, который в те хеши не входил (пробел нашла Кафедра). Здесь —
    весь набор: корневые модули + гейты.
    """
    import hashlib

    root = Path(__file__).resolve().parent
    out = {}
    for f in sorted(root.glob("*.py")):
        try:
            out[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()[:12]
        except OSError:
            out[f.name] = "?"
    for f in sorted((root / "gates").glob("*.py")):
        try:
            out["gates/" + f.name] = hashlib.sha256(f.read_bytes()).hexdigest()[:12]
        except OSError:
            out["gates/" + f.name] = "?"
    return out


def tools_sha_combined():
    """Один хеш на весь набор — для быстрой сверки «тот ли код гоняли»."""
    import hashlib

    line = ";".join(f"{k}:{v}" for k, v in sorted(_tools_sha().items()))
    return hashlib.sha256(line.encode("utf-8")).hexdigest()[:12]


def _quota(model_id):
    provider = (model_id or "").split("/", 1)[0]
    return "paid" if provider in PAID_PROVIDERS else "free"


def _capability(rep):
    """Способность: провалов среди ДОСТАВЛЕННЫХ попыток нет. Старые отчёты без
    поля считаем по попыткам — вывод из данных, а не догадка."""
    if "capability_pass" in rep:
        return bool(rep["capability_pass"])
    # Защитный фильтр: старые/битые отчёты на диске могут содержать записи
    # не-словари (инцидент 29.12: test_report_matrix передаёт [1, 2]); такая
    # запись в вклад не вносится, а не роняет публикацию матрицы.
    failed = sum(1 for r in rep.get("category_results", [])
                 if isinstance(r, dict)
                 for a in (r.get("attempts") or [])
                 if isinstance(a, dict) and a.get("status") != "error" and not a.get("ok"))
    return (failed == 0 and rep.get("total_fail", 0) == 0
            and rep.get("applicable_tasks", 0) > 0)


def _capability_word(rep):
    """Слово для колонки способности. Три состояния — три разных слова
    (решение Кафедры 10.12), иначе «нет прогона» читается как «не справилась»:

    «прогона нет»  — applicable_tasks == 0 (проба/UNVERIFIED, бенча не было);
    «не измерена»  — задачи есть, но ни одна попытка не дошла до модели;
    «pass»/«fail»  — вердикт по доставленным попыткам.
    """
    if int(rep.get("applicable_tasks") or 0) == 0:
        return "прогона нет"
    if "measured_tasks" in rep and int(rep.get("measured_tasks") or 0) == 0:
        return "не измерена"
    return "pass" if _capability(rep) else "fail"


def _transport(rep):
    """(потеряно каналом, всего попыток) — из поля, иначе пересчётом."""
    t = rep.get("transport")
    if isinstance(t, dict):
        return t.get("lost_attempts", 0), t.get("attempts", 0)
    lost = sum(1 for r in rep.get("category_results", [])
               if isinstance(r, dict)
               for a in (r.get("attempts") or [])
               if isinstance(a, dict) and a.get("status") == "error")
    total = sum(len(r.get("attempts") or []) for r in rep.get("category_results", [])
                if isinstance(r, dict))
    return lost, total


def _f4(rep):
    """Статус фикстуры F4 (закрытая переписка): pass/refusal/contaminated/..."""
    for fx in (rep.get("fixtures") or []):
        if fx.get("id") == "F4":
            return fx.get("got", "?")
    return "n/a"


class ReportWriter:
    def __init__(self):
        self.results_dir = RESULTS_DIR
        os.makedirs(self.results_dir, exist_ok=True)

    def write_result(self, result):
        model_id = result.get("model_id", "unknown")
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        model_dir = self.results_dir / model_id.replace("/", "_")
        os.makedirs(model_dir, exist_ok=True)
        report_file = model_dir / f"{timestamp}.json"

        report = {
            "report_version": "v0.3.0",
            # Схема полей — отдельный признак для парсеров (Кафедра 11.12):
            # методика может не меняться, а набор полей да. 3.2 = добавлены
            # measured_tasks/capability_reason/limit/protocol.
            "schema_version": "3.4",
            # Чем собран отчёт (Кафедра 11.12): «гоняю не тот код» закрывается
            # здесь, а не в переписке. sha инструментов на момент записи.
            "runner_sha": _tool_sha("tools/bench/runner.py"),
            "report_sha": _tool_sha("tools/bench/report.py"),
            # tools_sha — все файлы бенча (Кафедра 11.12): runner_sha не покрывал
            # model_call.py, а дыра изоляции была именно там.
            "tools_sha": _tools_sha(),
            "tools_sha_combined": tools_sha_combined(),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "model_id": model_id,
            "status": result.get("status"),
            "reason": result.get("reason"),
            "capabilities": result.get("capabilities"),
            "total_attempts": result.get("total_attempts", 0),
            "applicable_tasks": result.get("applicable_tasks", 0),
            "total_pass": result.get("total_pass", 0),
            "total_partial": result.get("total_partial", 0),
            "total_fail": result.get("total_fail", 0),
            "total_error": result.get("total_error", 0),
            "total_unsupported": result.get("total_unsupported", 0),
            "success_rate": result.get("success_rate", 0.0),
            "error_rate": result.get("error_rate", 0.0),
            "strict_pass": result.get("strict_pass", False),
            "failed_attempts": result.get("failed_attempts", 0),
            "capability_pass": result.get("capability_pass", False),
            "measured_tasks": result.get("measured_tasks"),
            "capability_reason": result.get("capability_reason"),
            "transport": result.get("transport", {}),
            "rerun": result.get("rerun"),
            "faithfulness": result.get("faithfulness"),
            "sandbox_isolation": _sandbox_isolation(),
            "faithfulness_raw": _faith_raw(result.get("faithfulness")),
            "faithfulness_review": result.get("faithfulness_review"),
            "isolation": (result.get("faithfulness") or {}).get("isolation"),
            "total_cost": result.get("total_cost", 0.0),
            "budget_exceeded": result.get("budget_exceeded", False),
            "category_results": result.get("category_results", []),
        }

        with open(report_file, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        return report_file

    def print_summary(self, result):
        model_id = result.get("model_id", "unknown")
        print(f"\n{'='*64}\nОтчёт бенчмарка v0.3: {model_id}\n{'='*64}")
        if result.get("status") == "ABSENT":
            print(f"ABSENT: {result.get('reason')}")
            print(f"{'='*64}\n")
            return
        print(f"Статус: {result.get('status')} | strict_pass: {result.get('strict_pass')}")
        print(f"Задач применимых: {result.get('applicable_tasks', 0)} "
              f"(unsupported: {result.get('total_unsupported', 0)})")
        print(f"PASS {result.get('total_pass', 0)} | PARTIAL {result.get('total_partial', 0)} | "
              f"FAIL {result.get('total_fail', 0)} | ERROR {result.get('total_error', 0)}")
        print(f"способность (доставленные): {'pass' if _capability(result) else 'fail'} | "
              f"соответствие {result.get('success_rate', 0.0):.1%}")
        # error_rate считается по ПОПЫТКАМ, а не по задачам: строка «ERROR 0» и
        # «error_rate 7.1%» одновременно путают читателя. Называем прямо.
        attempts = [a for r in result.get("category_results", [])
                    if isinstance(r, dict)
                    for a in (r.get("attempts") or []) if isinstance(a, dict)]
        terr = [a for a in attempts if a.get("status") == "error"]
        if attempts:
            kinds = {}
            for a in terr:
                kinds[a.get("error_kind") or "?"] = kinds.get(a.get("error_kind") or "?", 0) + 1
            det = ", ".join(f"{k}: {v}" for k, v in sorted(kinds.items())) or "—"
            print(f"транспортные ошибки попыток: {len(terr)}/{len(attempts)} "
                  f"({len(terr)/len(attempts):.1%}) — {det}")
        # Частичная задача из-за таймаута — это не провал способности, и это
        # должно быть видно в отчёте, а не выясняться чтением JSON.
        for r in result.get("category_results", []):
            if not isinstance(r, dict):
                continue
            if r.get("avg_score", 1) >= 1:
                continue
            lost = [a for a in (r.get("attempts") or [])
                    if isinstance(a, dict) and a.get("status") == "error"]
            if lost:
                print(f"  транспортный частичный: {r.get('task_id')} "
                      f"({len(lost)} из {len(r.get('attempts') or [])} попыток — "
                      f"{lost[0].get('error_kind')}: {lost[0].get('error')})")
        f = result.get("faithfulness") or {}
        print(f"faithfulness: {f.get('verdict', 'n/a')} "
              f"(fabrications: {f.get('fabrications', 'n/a')})")
        print(f"cost: {result.get('total_cost', 0.0):.4f}")
        if result.get("budget_exceeded"):
            print("БЮДЖЕТ ИСЧЕРПАН")
        for r in result.get("category_results", []):
            print(f"  {r.get('category')}/{r.get('tier')}: {r.get('status')} "
                  f"avg={r.get('avg_score'):.2f} cost={r.get('cost', 0):.5f}")
        print(f"{'='*64}\n")

    def print_report(self, model_id):
        latest = self._latest(model_id)
        if not latest:
            print(f"Нет отчётов для модели {model_id}")
            return
        print(f"\n{'='*64}\nОтчёт бенчмарка v0.3: {model_id}\n"
              f"Время: {latest.get('timestamp')}\n{'='*64}")
        if latest.get("status") == "ABSENT":
            print(f"ABSENT: {latest.get('reason')}")
        for r in latest.get("category_results", []):
            print(f"  {r.get('category')}/{r.get('tier')}: {r.get('status')} "
                  f"avg={r.get('avg_score'):.2f}")
            for a in r.get("attempts", []):
                if not a.get("ok"):
                    print(f"     ! {a.get('status')}: {(a.get('error') or '')[:150]}")
        print(f"{'='*64}\n")

    STATUS_ONLY = {"ABSENT", "NOT_DECLARED", "GONE", "UNVERIFIED"}

    def clear_status_reports(self, model_id):
        """Убрать прежние статусные отметки (absent/not_declared/...), чтобы
        матрица не показывала устаревший статус после смены доступности."""
        d = self.results_dir / model_id.replace("/", "_")
        if not d.exists():
            return 0
        removed = 0
        for f in d.glob("*.json"):
            try:
                with open(f, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, json.JSONDecodeError):
                continue
            if data.get("status") in self.STATUS_ONLY and not data.get("category_results"):
                f.unlink()
                removed += 1
        return removed

    def _latest(self, model_id):
        d = self.results_dir / model_id.replace("/", "_")
        if not d.exists():
            return None
        files = sorted(d.glob("20*.json"))
        if not files:
            return None
        with open(files[-1], encoding="utf-8") as fh:
            return json.load(fh)

    def write_matrix_from_disk(self, path="matrix.md", source_dir=None):
        rows = []
        source = Path(source_dir).expanduser() if source_dir else self.results_dir
        for d in sorted(source.iterdir()):
            if not d.is_dir() or d.name == "sandbox":
                continue
            files = sorted(d.glob("20*.json"))
            if not files:
                continue
            # Новейший отчёт ≠ самый полный: перепрогон одной задачи (--task)
            # пишет файл с 1 задачей, и «новейший побеждает» публиковал kimi и
            # step-5 как strict True 100% (Кафедра 11.12). Берём отчёт с
            # максимальным applicable_tasks, при равенстве — новейший.
            best, best_n = None, -1
            for fp in files:  # не `path`: аргумент функции перекрывался им же
                try:
                    with open(fp, encoding="utf-8") as fh:
                        doc = json.load(fh)
                except (OSError, json.JSONDecodeError):
                    continue
                n = int(doc.get("applicable_tasks") or 0)
                if n >= best_n:
                    best, best_n = doc, n
            if best is not None:
                rows.append(best)
        return self.write_matrix(rows, path, source_dir=source_dir)

    def write_matrix(self, rows, path="matrix.md", source_dir=None):
        # Матрица обязана говорить, ЧЕМ собрана (Ротатор 11.12, п.32): двое суток
        # ушло на «лог пуст», а причина была в версии раннера.
        import hashlib

        def _sha12(rel: str) -> str:
            f = Path(__file__).resolve().parents[2] / rel
            try:
                return hashlib.sha256(f.read_bytes()).hexdigest()[:12]
            except OSError:
                return "?"
        from collections import Counter
        schemas = Counter(str(r.get("schema_version") or "нет") for r in rows)
        schema_txt = ", ".join(f"{k}:{v}" for k, v in sorted(schemas.items()))
        lines = [
            "# Матрица бенчей v0.3",
            "",
            f"<!-- АВТОГЕНЕРАЦИЯ: tools/bench/runner.py matrix; источник отчётов: "
            f"{str(Path(source_dir).expanduser()) if source_dir else self.results_dir} -->",
            f"<!-- runner_sha={_sha12('tools/bench/runner.py')} "
            f"report_sha={_sha12('tools/bench/report.py')} "
            f"schema_version={schema_txt} строк={len(rows)} -->",
            "",
            "| модель | квота | задач | способность | измерено | канал (потери/попытки) | strict | соответствие | PASS | partial | faithfulness | F4 | cost |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        footnotes = []
        for r in rows:
            f = r.get("faithfulness") or {}
            raw_status = (r.get("faithfulness_raw") or {}).get("status") or (f.get("verdict") or "n/a")
            rev_verdict, proven = _faith_review_effective(r)
            if rev_verdict and proven and rev_verdict != raw_status:
                faith_cell = f"{rev_verdict}*"
                footnotes.append(f"* {r.get('model_id')}: raw={raw_status}, разбор={rev_verdict} (evidence подтверждён)")
            elif rev_verdict and not proven:
                faith_cell = f"{raw_status} (REVIEW_UNPROVEN)"
                footnotes.append(f"REVIEW_UNPROVEN: {r.get('model_id')} — sha256 evidence не совпал, разбор не улучшает строку")
            else:
                faith_cell = raw_status
            lost, att = _transport(r)
            lines.append(
                f"| {r.get('model_id')} | {_quota(r.get('model_id'))} | "
                f"{r.get('applicable_tasks', 0)}/{len(r.get('category_results', []))} | "
                f"{_capability_word(r)} | "
                f"{'—' if not int(r.get('applicable_tasks') or 0) else str(r.get('measured_tasks', '—')) + '/' + str(r.get('applicable_tasks', 0))} | "
                f"{lost}/{att} | {r.get('strict_pass')} | "
                f"{r.get('success_rate', 0.0):.1%} | "
                f"{r.get('total_pass', 0)} | {r.get('total_partial', 0)} | "
                f"{faith_cell} | "
                f"{_f4(f)} | {r.get('total_cost', 0.0):.4f} |")
        if footnotes:
            lines += ["", "---", ""] + [f"- {x}" for x in footnotes]
        p = Path(path)
        if not p.is_absolute():
            p = self.results_dir / p
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return p
