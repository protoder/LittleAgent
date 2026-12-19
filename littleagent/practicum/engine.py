"""Выполнение задания курса: подстановка переменных, запуск серий по этапам (с цепочками), проверки ответов."""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from typing import Callable

from ..errors import AgentError, CancelledError
from ..models.base import ChatResult
from . import biblio
from . import text_tools as tt
from .checks import CheckResult, run_check

Call = Callable[[str, str, float, int], "ChatResultLike"]  # call(system, prompt, temperature, max_tokens) -> .text/.tokens


@dataclass
class Answer:
    stage: str
    arm: str
    index: int
    prompt: str = ""
    text: str = ""
    tokens: int | None = None
    error: str | None = None
    seconds: float = 0.0
    checks: list[CheckResult] = field(default_factory=list)
    web: str = ""          # журнал обращений к интернету (если для этого промпта был включён доступ)

    def check(self, check_id: str) -> CheckResult | None:
        return next((c for c in self.checks if c.id == check_id), None)


@dataclass
class TaskRun:
    task_id: str
    model: str = ""
    started: str = ""
    settings: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    answers: list[Answer] = field(default_factory=list)
    manual: dict = field(default_factory=dict)
    cancelled: bool = False

    def answers_of(self, stage: str, arm: str) -> list[Answer]:
        return sorted((a for a in self.answers if a.stage == stage and a.arm == arm), key=lambda a: a.index)

    def first_ok(self, stage: str, arm: str) -> Answer | None:
        return next((a for a in self.answers_of(stage, arm) if a.error is None and a.text.strip()), None)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "TaskRun":
        run = TaskRun(**{k: v for k, v in d.items() if k not in ("answers",)})
        for a in d.get("answers", []):
            checks = [CheckResult(**c) for c in a.get("checks", [])]
            run.answers.append(Answer(**{**a, "checks": checks}))
        return run


# ------------------------------------------------------------------ подстановки
_TPL = re.compile(r"\{\{(input|stage):([^{}|]+?)(?:\|(section|strip_metrics)(?::([^{}]+?))?)?\}\}")


def resolve_inputs(task: dict, given: dict[str, str]) -> dict[str, str]:
    out = {}
    for spec in task.get("inputs", []):
        v = (given.get(spec["name"]) or spec.get("default") or "").strip()
        if not v:
            raise AgentError(f"Заполните поле «{spec['label']}».")
        out[spec["name"]] = v
    return out


def render_prompt(prompt: str, inputs: dict[str, str], run: TaskRun) -> str:
    def sub(m: re.Match) -> str:
        kind, name, transform, section = m.group(1), m.group(2).strip(), m.group(3), m.group(4)
        if kind == "input":
            if name not in inputs:
                raise AgentError(f"Не задана переменная «{name}».")
            return inputs[name]
        stage, _, arm = name.partition(".")
        ans = run.first_ok(stage, arm)
        if ans is None:
            raise AgentError(f"Для следующего шага нужен ответ предыдущего ({name}), но его нет.")
        if transform == "strip_metrics":
            return tt.strip_metrics(ans.text)
        if transform == "section" and section:
            part = tt.extract_section(ans.text, section.strip())
            if part is None:
                raise AgentError(f"В ответе предыдущего шага нет раздела «{section.strip()}». Запустите шаг ещё раз.")
            return part
        return ans.text.strip()

    return _TPL.sub(sub, prompt)


def check_each(call: Call, system: str, prompt: str, temperature: float, max_tokens: int, source, cancel=None) -> ChatResult:
    """По каждой записи списка из прошлого шага: модель по названию ({{item}}) возвращает запись со всеми полями (JSON),
    а поля сверяет программа. Итог — построчный протокол."""
    if source is None:
        raise AgentError("Сначала нужен список из предыдущего шага.")
    items = tt.split_items(source.text)
    if not items:
        raise AgentError("В ответе предыдущего шага не найдено ни одной записи списка.")
    lines, log, tokens = [], [], None
    passed = failed = errors = 0
    last_error = None
    for n, item in enumerate(items, 1):
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        record = biblio.parse_record(item)
        try:
            r = call(system, prompt.replace("{{item}}", record["title"]), temperature, max_tokens)
        except CancelledError:
            raise
        except AgentError as e:
            last_error, errors = e, errors + 1
            lines.append(f"Строка {n}. {item}\n   — не проверена: {e}")
            continue
        if r.tokens is not None:
            tokens = (tokens or 0) + r.tokens
        if getattr(r, "web_log", ""):
            log.append(f"Строка {n}: {r.web_log}")
        found = tt.lenient_json(r.text)
        if not isinstance(found, dict):
            verdict = "? не сверена: модель вернула не JSON: " + " ".join(r.text.split())[:200]
        elif found.get("found") is False:
            failed, verdict = failed + 1, "✘ ошибка: публикация с таким названием не найдена"
        else:
            wrong, unknown = biblio.compare(record, found)
            source_url = f" ({found['source']})" if found.get("source") else ""
            if wrong:
                failed, verdict = failed + 1, "✘ ошибки: " + "; ".join(wrong) + source_url
            elif unknown:
                verdict = "? сверена не полностью, нет данных: " + ", ".join(unknown) + source_url
            else:
                passed, verdict = passed + 1, "✔ проверка пройдена" + source_url
        lines.append(f"Строка {n}. {item}\n   {verdict}")
    if errors == len(items):
        raise last_error
    lines.append(f"Итого строк: {len(items)}; проверка пройдена: {passed}; с ошибками: {failed}; "
                 f"без ясного вывода: {len(items) - passed - failed}")
    return ChatResult("\n\n".join(lines), tokens, "\n".join(log))


def make_judge(call: Call, max_tokens: int = 200):
    """Модель-судья: оценивает ответ по критерию (температура 0). Оценка моделью — не истина; в отчёте помечается."""
    def judge(rubric: str, text: str):
        prompt = ("Ты строгий проверяющий. Оцени ответ по критерию. Верни только JSON вида "
                  '{"pass": true или false, "reason": "кратко, до 15 слов"}.\n\n'
                  f"Критерий: {rubric}\n\nОтвет для проверки:\n<<<\n{text}\n>>>")
        obj = tt.lenient_json(call("", prompt, 0.0, max_tokens).text)
        if not isinstance(obj, dict) or "pass" not in obj:
            raise AgentError("судья вернул ответ не в формате JSON")
        return bool(obj["pass"]), str(obj.get("reason", ""))
    return judge


# ------------------------------------------------------------------ запуск
Job = tuple  # (этап, вариант, номер запуска)


def planned_jobs(task: dict, runs: int | None = None) -> list[Job]:
    """Все запросы задания в порядке выполнения."""
    st = task.get("settings", {})
    return [(s["id"], a["id"], i) for s in task.get("stages", []) for a in s["arms"]
            for i in range(1, min(a.get("runs") or runs or st.get("runs", 1), st.get("max_runs") or 10**6) + 1)]


def execute(task: dict, inputs: dict[str, str], call: Call, *, model_name: str = "", runs: int | None = None,
            temperature: float | None = None, max_tokens: int | None = None, workers: int = 3,
            judge=None, on_answer: Callable[[Answer], None] | None = None, cancel: threading.Event | None = None,
            progress: Callable[[int, int, str], None] | None = None, web_call: Call | None = None,
            only: set | None = None, base: TaskRun | None = None, keep_failed: bool = False) -> TaskRun:
    """web_call — вызов модели с доступом к интернету: им выполняются только промпты, помеченные в задании "web": true."""
    st = task.get("settings", {})
    inputs = resolve_inputs(task, inputs)
    mt = max_tokens or st.get("max_tokens", 1500)
    run = TaskRun(task["id"], model_name, dt.datetime.now().isoformat(timespec="seconds"),
                  {"runs": runs, "temperature": temperature, "max_tokens": mt, **{k: v for k, v in st.items() if k not in ("runs", "temperature", "max_tokens")}},
                  dict(inputs))
    if web_call is not None:
        run.settings["web"] = True
    wanted = planned_jobs(task, runs)
    if only is not None:  # повтор части запросов: остальные ответы берутся из прежнего запуска
        wanted = [j for j in wanted if j in only]
    if base is not None:
        run.answers = [a for a in base.answers if (a.stage, a.arm, a.index) not in set(wanted)]
        if base.model and base.model != run.model:
            run.model = f"{base.model}; {run.model}"
    total = len(wanted)
    done = 0
    lock = threading.Lock()
    ctx = {"inputs": inputs, "judge": judge}

    def work(stage_id, arm, index, prompt, temp, system) -> Answer | None:
        if cancel is not None and cancel.is_set():
            return None
        t0 = time.monotonic()
        a = Answer(stage_id, arm["id"], index, prompt)
        try:
            fn = web_call if web_call is not None and arm.get("web") else call
            if arm.get("foreach"):
                r = check_each(fn, system, prompt, temp, mt, run.first_ok(arm["foreach"]["stage"], arm["foreach"]["arm"]), cancel)
            else:
                r = fn(system, prompt, temp, mt)
            a.text, a.tokens, a.web = r.text, r.tokens, getattr(r, "web_log", "") or ""
        except CancelledError:
            return None
        except AgentError as e:
            a.error = str(e)
        except Exception as e:  # noqa: BLE001
            a.error = f"Непредвиденная ошибка: {e}"
        a.seconds = time.monotonic() - t0
        if a.error is None:
            a.checks = [run_check(spec, a.text, ctx) for spec in arm.get("checks", [])]
        return a

    for stage in task["stages"]:
        if cancel is not None and cancel.is_set():
            break
        jobs = []
        for arm in stage["arms"]:
            indexes = [i for s, a, i in wanted if s == stage["id"] and a == arm["id"]]
            if not indexes:
                continue
            temp = temperature if temperature is not None else arm.get("temperature", st.get("temperature", 0.0))
            try:
                prompt = render_prompt(arm["prompt"], inputs, run)
                system = render_prompt(arm.get("system", ""), inputs, run)
            except AgentError as e:
                if not keep_failed:
                    raise
                for i in indexes:  # нет ответа прошлого шага: запрос останется «неудачным», его можно повторить позже
                    a = Answer(stage["id"], arm["id"], i, error=str(e))
                    run.answers.append(a)
                    done += 1
                    if on_answer:
                        on_answer(a)
                continue
            jobs += [(stage["id"], arm, i, prompt, temp, system) for i in indexes]
        if not jobs:
            continue
        ex = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="practicum")
        try:
            futs = [ex.submit(work, *j) for j in jobs]
            for f in as_completed(futs):
                a = f.result()
                if a is None:
                    continue
                with lock:
                    run.answers.append(a)
                    done += 1
                if on_answer:
                    on_answer(a)
                if progress:
                    progress(done, total, f"Получено ответов: {done} из {total}")
                if cancel is not None and cancel.is_set():
                    break
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        if not keep_failed and not any(a.stage == stage["id"] and a.error is None for a in run.answers):
            if cancel is None or not cancel.is_set():
                errs = [a.error for a in run.answers if a.stage == stage["id"]][:1]
                raise AgentError("Ни один запрос этапа «" + stage.get("title", stage["id"]) + "» не удался. " + (errs[0] if errs else ""))
    run.cancelled = bool(cancel is not None and cancel.is_set())
    order = {(s["id"], a["id"]): i for i, (s, a) in enumerate((s, a) for s in task["stages"] for a in s["arms"])}
    run.answers.sort(key=lambda a: (order.get((a.stage, a.arm), 0), a.index))
    return run
