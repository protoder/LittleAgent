"""Серии запусков (раздел 4 ТЗ): N запусков каждой версии промпта в чистом контексте, параллельно."""
from __future__ import annotations

import csv
import datetime as dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .errors import AgentError, CancelledError
from .models.base import ChatResult
from .prompts import CheckResult, run_check


@dataclass
class RunResult:
    version: int | None
    index: int
    text: str = ""
    tokens: int | None = None
    error: str | None = None
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None

    def label(self) -> str:
        return f"версия {'—' if self.version is None else self.version}, запуск {self.index}"


def run_series(texts: dict[int | None, str], runs: int, call: Callable[[str], ChatResult], workers: int = 3,
               on_result: Callable[[RunResult], None] | None = None,
               cancel: threading.Event | None = None, only: list[tuple] | None = None) -> list[RunResult]:
    """texts: {версия: итоговый текст промпта}. call(text) -> ChatResult (должен быть потокобезопасным).
    Каждый запуск независим (нет истории диалога). on_result вызывается из рабочих потоков."""
    order = {v: i for i, v in enumerate(texts)}
    jobs = [(v, i) for i in range(1, runs + 1) for v in texts if only is None or (v, i) in only]

    def work(v: int | None, i: int) -> RunResult | None:
        if cancel is not None and cancel.is_set():
            return None
        t0 = time.monotonic()
        try:
            r = call(texts[v])
            res = RunResult(v, i, r.text, r.tokens, None, time.monotonic() - t0)
        except CancelledError:
            return None
        except AgentError as e:
            res = RunResult(v, i, "", None, str(e), time.monotonic() - t0)
        except Exception as e:  # noqa: BLE001 — непредвиденная ошибка одного запуска не должна останавливать серию
            res = RunResult(v, i, "", None, f"Непредвиденная ошибка: {e}", time.monotonic() - t0)
        if on_result:
            on_result(res)
        return res

    results: list[RunResult] = []
    ex = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="series")
    try:
        futs = [ex.submit(work, v, i) for v, i in jobs]
        for f in as_completed(futs):
            r = f.result()
            if r is not None:
                results.append(r)
            if cancel is not None and cancel.is_set():
                break
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    results.sort(key=lambda r: (order.get(r.version, 0), r.index))
    return results


def evaluate(check_script: Path | str, results: list[RunResult], timeout: float = 60) -> CheckResult:
    answers = [{"version": r.version, "index": r.index, "text": r.text} for r in results if r.ok]
    return run_check(check_script, answers, timeout)


def save_results(results: list[RunResult], base_path: Path | str, evaluation: str | None = None,
                 info: dict | None = None) -> tuple[Path, Path]:
    """CSV (UTF-8 с BOM) + текстовый отчёт. base_path — без расширения."""
    base = Path(base_path)
    base.parent.mkdir(parents=True, exist_ok=True)
    csv_path, txt_path = base.with_suffix(".csv"), base.with_suffix(".txt")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["версия", "запуск", "токены", "секунды", "статус", "ответ"])
        for r in results:
            w.writerow(["" if r.version is None else r.version, r.index, "" if r.tokens is None else r.tokens,
                        f"{r.seconds:.1f}", "ok" if r.ok else "ошибка", r.text if r.ok else r.error])
    lines = [f"Отчёт LittleAgent, {dt.datetime.now():%Y-%m-%d %H:%M:%S}"]
    for k, v in (info or {}).items():
        lines.append(f"{k}: {v}")
    lines.append("=" * 60)
    for r in results:
        lines.append(f"--- {r.label()} | токенов: {r.tokens if r.tokens is not None else '?'} | {r.seconds:.1f} с")
        lines.append(r.text if r.ok else f"[ОШИБКА] {r.error}")
        lines.append("")
    if evaluation is not None:
        lines += ["=" * 60, "ОЦЕНКА СКРИПТА", evaluation]
    txt_path.write_text("\n".join(lines), encoding="utf-8")
    return csv_path, txt_path
