"""Повтор отдельных запросов, журнал обмена, блокнот ipynb."""
import json
import unittest

from littleagent import exchange, series
from littleagent.errors import TimeoutError_
from littleagent.models.base import BaseModel, ChatResult
from littleagent.practicum import catalog, engine, notebook


class Fake(BaseModel):
    provider_id, title = "f", "Подделка"

    def chat(self, system, user, temperature, max_tokens):
        if user == "плохо":
            raise TimeoutError_("таймаут")
        return ChatResult("ответ", 3)


class PartialRuns(unittest.TestCase):
    def test_timeout_then_repeat_only_one(self):
        task = catalog.load_catalog().get("2.2.1")
        jobs = engine.planned_jobs(task, 2)
        self.assertEqual(len(jobs), 4)

        def slow(*a):
            raise TimeoutError_("таймаут")
        run = engine.execute(task, {}, slow, runs=2, keep_failed=True)
        self.assertTrue(all(a.error for a in run.answers))
        calls = []

        def good(*a):
            calls.append(1)
            return ChatResult("2")
        again = engine.execute(task, {}, good, runs=2, only={jobs[0]}, base=run, keep_failed=True)
        self.assertEqual((len(calls), len(again.answers)), (1, 4))
        self.assertEqual(sum(a.error is None for a in again.answers), 1)

    def test_series_runs_only_chosen(self):
        res = series.run_series({1: "a", 2: "b"}, 3, lambda t: ChatResult(t), only=[(2, 2)])
        self.assertEqual([(r.version, r.index, r.text) for r in res], [(2, 2, "b")])

    def test_exchange_log_keeps_request_answer_and_error_without_key(self):
        exchange.LOG.clear()
        m = Fake("SECRET-KEY", "m", options={"retries": 0})
        m.chat_retry("сист", "вопрос", 0.5, 10)
        with self.assertRaises(TimeoutError_):
            m.chat_retry("", "плохо", 0, 10)
        ok, bad = exchange.LOG.items()
        self.assertIn("сист", ok.request)
        self.assertEqual((ok.response, ok.status, bad.status), ("ответ", "получен", "ошибка"))
        self.assertNotIn("SECRET-KEY", exchange.format_entry(ok) + exchange.format_entry(bad))

    def test_notebook(self):
        nb = notebook.build(catalog.load_catalog().get("9.1.4"), "print(1)\n", True, "ок")
        self.assertEqual(nb["nbformat"], 4)
        code = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
        self.assertEqual(code[0], "%%writefile main.py\nprint(1)")
        json.dumps(nb)


if __name__ == "__main__":
    unittest.main()
