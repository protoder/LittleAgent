"""Задания, не требующие серии запросов: расчёты и цикл вайбкодинга — результат приводится к общему виду TaskRun."""
from __future__ import annotations

import datetime as dt

from .catalog import run_calc
from .checks import CheckResult
from .engine import Answer, TaskRun
from .vibe import VibeResult


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def calc_run(task: dict) -> TaskRun:
    value = run_calc(task)
    run = TaskRun(task["id"], "расчёт на компьютере", _now())
    chk = CheckResult("match", f"Результат расчёта должен быть {task['expected']}", "calc", value == str(task["expected"]), value,
                      f"получено {value}")
    run.answers.append(Answer("calc", "result", 1, "", value, checks=[chk]))
    return run


def vibe_run(task: dict, result: VibeResult, model_name: str = "") -> TaskRun:
    run = TaskRun(task["id"], model_name, _now())
    for a in result.attempts:
        chk = CheckResult("verify", "Автопроверка программы", "vibe", a.ok, None, a.message)
        run.answers.append(Answer("vibe", "loop", a.n, "", a.code, checks=[chk], error=None))
    return run
