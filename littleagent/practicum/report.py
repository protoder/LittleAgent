"""Сводка по результатам задания и черновик отчёта («Что написать в ответе»)."""
from __future__ import annotations

import csv
import datetime as dt
import json
import statistics
from collections import Counter
from pathlib import Path

from .catalog import fmt_number, lesson_label, task_label
from . import text_tools as tt
from .checks import describe
from .engine import TaskRun


def _stats(vals: list[float]) -> dict:
    return {"n": len(vals), "min": min(vals), "max": max(vals), "mean": statistics.mean(vals), "median": statistics.median(vals)}


def summarize(task: dict, run: TaskRun) -> dict:
    arms_out = []
    for stage in task["stages"]:
        for arm in stage["arms"]:
            answers = run.answers_of(stage["id"], arm["id"])
            good = [a for a in answers if a.error is None]
            info = {"stage": stage["id"], "stage_title": stage.get("title", ""), "arm": arm["id"], "label": arm["label"],
                    "n": len(answers), "errors": len(answers) - len(good), "checks": [], "full_ok": 0, "mean_passed": None}
            for spec in arm.get("checks", []):
                res = [a.check(spec["id"]) for a in good]
                res = [r for r in res if r is not None]
                e = {"id": spec["id"], "label": spec.get("label", spec["id"]), "type": spec["type"]}
                flags = [r.passed for r in res if r.passed is not None]
                if flags:
                    e["passed"], e["total"] = sum(flags), len(flags)
                nums = [r.value for r in res if isinstance(r.value, (int, float)) and not isinstance(r.value, bool)]
                if nums:
                    e["stats"] = _stats(nums)
                    if spec.get("max") is not None:
                        e["over_limit"] = sum(1 for v in nums if v > spec["max"])
                labels = [r.value for r in res if isinstance(r.value, str)]
                if labels and spec["type"] in ("classify", "json_enum", "json_equals"):
                    e["tally"] = dict(Counter(labels))
                if spec["type"] == "judge":
                    e["by_model"] = True
                notes = Counter(r.note for r in res if r.passed is False and r.note)
                if notes:
                    e["problems"] = dict(notes.most_common(3))
                info["checks"].append(e)
            verdicts = [[r.passed for r in a.checks if r.passed is not None] for a in good]
            if any(verdicts):
                info["full_ok"] = sum(1 for v in verdicts if v and all(v))
                feat = [[r.passed for r in a.checks if r.group == "feature" and r.passed is not None] for a in good]
                src = feat if any(feat) else verdicts
                info["mean_passed"] = statistics.mean(sum(v) for v in src) if src else None
                info["features_total"] = max((len(v) for v in src), default=0)
            arms_out.append(info)
    aggs = []
    for ag in task.get("aggregates", []):
        stage_arm = next(((s["id"], a["id"]) for s in task["stages"] for a in s["arms"] if a["id"] == ag["arm"]), None)
        vals = [a.check(ag["check"]).value for a in run.answers_of(*stage_arm)
                if a.error is None and a.check(ag["check"]) and isinstance(a.check(ag["check"]).value, (int, float))] if stage_arm else []
        if ag["type"] == "median_vs_reference" and vals:
            med, ref = statistics.median(vals), ag["reference"]
            mean_err = statistics.mean(abs(v - ref) for v in vals)
            aggs.append({"type": ag["type"], "values": sorted(vals), "median": med, "reference": ref, "unit": ag.get("unit", ""),
                         "median_error": abs(med - ref), "mean_individual_error": mean_err, "closer": abs(med - ref) < mean_err})
    return {"arms": arms_out, "aggregates": aggs}


def _check_line(e: dict) -> str:
    parts = []
    if "passed" in e:
        parts.append(f"верно {e['passed']} из {e['total']}")
    if "stats" in e:
        s = e["stats"]
        parts.append(f"мин {fmt_number(s['min'])}, макс {fmt_number(s['max'])}, среднее {s['mean']:.1f}, медиана {fmt_number(s['median'])}")
    if "over_limit" in e:
        parts.append(f"превысили лимит: {e['over_limit']}")
    if "tally" in e:
        parts.append(", ".join(f"«{k}» — {v}" for k, v in sorted(e["tally"].items(), key=lambda kv: -kv[1])))
    tail = " (оценка моделью-судьёй)" if e.get("by_model") else ""
    prob = "; частые ошибки: " + "; ".join(f"{k} (×{v})" for k, v in e["problems"].items()) if e.get("problems") else ""
    return f"  {e['label']}: " + "; ".join(parts) + tail + prob


def statistics_lines(task: dict, run: TaskRun) -> list[str]:
    """Статистика отдельно по каждому промпту: проверки «выполнено / нет» и длины там, где они проверяются."""
    if len(run.answers) < 2 or not any(c.passed is not None for a in run.answers for c in a.checks):
        return []

    def share(k: int, n: int) -> str:
        return f"{k} из {n} ({100 * k / n:.0f}%)"

    L = ["Статистика по промптам:"]
    for stage in task.get("stages", []):
        for arm in stage["arms"]:
            mine = [a for a in run.answers if (a.stage, a.arm) == (stage["id"], arm["id"])]
            if not mine:
                continue
            good = [a for a in mine if a.error is None]
            errors = len(mine) - len(good)
            L.append(f"{arm['label']}: вызовов {len(mine)}" + (f", с ошибкой API {errors}" if errors else ""))
            by_label: dict[str, list] = {}
            for a in good:
                for c in a.checks:
                    if c.passed is not None:
                        by_label.setdefault(c.label, []).append(c)
            for label, checks in by_label.items():
                line = f"  {label}: выполнено {share(sum(c.passed for c in checks), len(checks))}"
                sizes = [c.value for c in checks if c.note.startswith("получено") and isinstance(c.value, int)]
                if sizes:
                    line += f"; длина: мин {min(sizes)}, средняя {sum(sizes) / len(sizes):.0f}, макс {max(sizes)}"
                L.append(line)
            checked = [[c.passed for c in a.checks if c.passed is not None] for a in good]
            checked = [v for v in checked if v]
            if len(by_label) > 1 and checked:
                L.append(f"  все проверки пройдены: {share(sum(all(v) for v in checked), len(checked))}")
    return L


def _special_lines(task: dict, run: TaskRun) -> list[str]:
    """Расчётные задания и цикл вайбкодинга."""
    L = []
    if task["kind"] == "calc":
        a = run.answers[0]
        L += [f"Результат расчёта: {a.text}", describe(a.checks[0]), ""]
    elif task["kind"] == "vibe":
        L += ["Попытки цикла вайбкодинга:"]
        for a in run.answers:
            c = a.checks[0]
            L.append(f"  {a.index}. {'✔' if c.passed else '✘'} {c.note}")
        ok = any(a.checks[0].passed for a in run.answers)
        L += ["", (f"Итог: программа прошла автоматическую проверку с попытки №{next(a.index for a in run.answers if a.checks[0].passed)}."
                   if ok else f"Итог: за {len(run.answers)} попыт. программа не прошла проверку — продолжите вручную "
                              "(правило курса: после трёх неудач начните «новый чат» с кратким описанием, кодом и полным текстом ошибки)."), ""]
    return L


def _manual_lines(task: dict, run: TaskRun) -> list[str]:
    L = []
    for m in task.get("manual", []):
        v = run.manual.get(m["id"])
        if m["type"] == "open_artifact":  # это только кнопки, отмечать там нечего
            continue
        if m["type"] == "evaluate":
            ans = (v or {}).get("answer", "") if isinstance(v, dict) else ""
            if ans:
                after = tt.parse_numbers(ans)
                before = next((c.value for a in run.answers for c in a.checks if c.id == "p_ai" and isinstance(c.value, (int, float))), None)
                L.append(f"{m.get('label', m['text'])}: " + (f"{fmt_number(after[0])}%" if after else "число не найдено")
                         + (f" (до правок: {fmt_number(before)}%)" if before is not None else "") + f"\n  ответ модели: {ans[:300]}")
            else:
                L.append(f"{m['text']}\n  не выполнено")
        elif m["type"] in ("search_list", "search"):
            L.append(f"{m['text']} — {'выполнено' if v else 'не отмечено'}")
        elif v not in (None, ""):
            L.append(f"{m['text']}\n  {v}")
        else:
            L.append(f"{m['text']}\n  не заполнено")
    return L + [""] if L else L


def render_results(task: dict, run: TaskRun, summary: dict | None = None) -> str:
    """Результаты эксперимента обычным текстом — то, что курс просит привести в ответе. Заполняется автоматически."""
    sm = summary or (summarize(task, run) if task["kind"] == "experiment" else {"arms": [], "aggregates": []})
    temp = run.settings.get("temperature")
    L = []
    if task["kind"] == "experiment":
        L += [f"Модель: {run.model or '—'}; температура: {temp if temp is not None else 'по заданию'}; дата: {run.started[:16].replace('T', ' ')}"
              + ("; доступ к интернету включён (промптам с пометкой 🌐)" if run.settings.get("web") else ""), ""]
    L += _special_lines(task, run)
    cur = None
    for a in sm["arms"]:
        if a["stage"] != cur:
            cur = a["stage"]
            if len(task["stages"]) > 1:
                L += [f"{a['stage_title'] or a['stage']}:", ""]
        L.append(f"{a['label']} — запусков: {a['n']}" + (f", ошибок API: {a['errors']}" if a["errors"] else ""))
        for e in a["checks"]:
            L.append(_check_line(e))
        if a["mean_passed"] is not None and a.get("features_total", 0) > 1:
            L.append(f"  Полностью корректных ответов: {a['full_ok']} из {a['n'] - a['errors']}; "
                     f"в среднем выполнено проверок: {a['mean_passed']:.2f} из {a['features_total']}")
        L.append("")
    for g in sm["aggregates"]:
        L += ["Голосование (медиана): ответы " + ", ".join(fmt_number(v) for v in g["values"]) + f" {g['unit']}; медиана {fmt_number(g['median'])}; "
              f"справочное значение {fmt_number(g['reference'])}; ошибка медианы {fmt_number(g['median_error'])} против средней ошибки одиночных ответов "
              f"{g['mean_individual_error']:.1f} — медиана {'ближе' if g['closer'] else 'не ближе'} к справочному значению.", ""]
    stats = statistics_lines(task, run)
    if stats:
        L += stats + [""]
    L += _manual_lines(task, run)
    return "\n".join(L).strip()


CONCLUSION_KEY = "_conclusion"  # где в run.manual лежит вывод, который пользователь пишет сам


def render_report(task: dict, run: TaskRun, summary: dict | None = None) -> str:
    """Весь отчёт: заполненные автоматически результаты и поле «Мой вывод» для ручного заполнения. Обычный текст, без разметки."""
    mine = str(run.manual.get(CONCLUSION_KEY) or "").strip()
    return render_results(task, run, summary) + "\n\nМой вывод:\n" + (mine + "\n" if mine else "\n")


def save_run(task: dict, run: TaskRun, out_dir: Path) -> Path:
    """Файлы результата: run.json (для возобновления), answers.csv, report.txt."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "run.json").write_text(json.dumps(run.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    with open(out_dir / "answers.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["этап", "вариант", "запуск", "токены", "секунды", "проверки", "ответ"])
        for a in run.answers:
            marks = " | ".join(f"{c.label}: {'да' if c.passed else 'нет' if c.passed is False else (c.value if c.value is not None else '—')}"
                               for c in a.checks)
            w.writerow([a.stage, a.arm, a.index, "" if a.tokens is None else a.tokens, f"{a.seconds:.1f}", marks,
                        a.text if a.error is None else f"ОШИБКА: {a.error}"])
    (out_dir / "report.txt").write_text(render_report(task, run), encoding="utf-8")
    return out_dir / "report.txt"


def new_run_dir(root: Path, task_id: str) -> Path:
    return root / task_id / dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def latest_run_dir(root: Path, task_id: str) -> Path | None:
    d = root / task_id
    runs = sorted(p for p in d.iterdir() if p.is_dir()) if d.is_dir() else []
    return runs[-1] if runs else None
