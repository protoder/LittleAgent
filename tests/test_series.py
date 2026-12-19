import csv
import threading
import time
import unittest

from littleagent import series
from littleagent.errors import ApiError, RateLimitError
from littleagent.models.base import ChatResult
from tests.helpers import TmpCase


class SeriesTests(TmpCase):
    def test_runs_each_version_n_times_with_labels(self):
        seen = []

        def call(text):
            seen.append(text)
            return ChatResult("ответ на " + text, 5)

        res = series.run_series({1: "первый", 2: "второй"}, 10, call, workers=3)
        self.assertEqual(len(res), 20)
        self.assertEqual([(r.version, r.index) for r in res][:3], [(1, 1), (1, 2), (1, 3)])
        self.assertEqual({r.version for r in res}, {1, 2})
        self.assertEqual(sum(1 for r in res if r.version == 2), 10)
        self.assertEqual(len(seen), 20)
        self.assertEqual(res[0].label(), "версия 1, запуск 1")

    def test_each_run_is_independent_context(self):
        calls = []
        series.run_series({None: "q"}, 3, lambda t: calls.append(t) or ChatResult("a"), workers=1)
        self.assertEqual(calls, ["q", "q", "q"])  # на вход всегда только текст промпта, без истории

    def test_parallelism_is_limited(self):
        active, peak, lock = 0, 0, threading.Lock()

        def call(text):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.05)
            with lock:
                active -= 1
            return ChatResult("x")

        series.run_series({None: "q"}, 12, call, workers=3)
        self.assertLessEqual(peak, 3)
        self.assertGreaterEqual(peak, 2)

    def test_errors_are_captured_per_run(self):
        n = 0

        def call(text):
            nonlocal n
            n += 1
            if n == 2:
                raise RateLimitError("лимит")
            if n == 3:
                raise RuntimeError("странность")
            return ChatResult("ok", 1)

        res = series.run_series({None: "q"}, 4, call, workers=1)
        self.assertEqual([r.ok for r in res], [True, False, False, True])
        self.assertEqual(res[1].error, "лимит")
        self.assertIn("странность", res[2].error)

    def test_on_result_streams_as_they_arrive(self):
        got = []
        series.run_series({None: "q"}, 5, lambda t: ChatResult("x"), workers=2, on_result=got.append)
        self.assertEqual(len(got), 5)

    def test_cancel_stops_early(self):
        cancel = threading.Event()
        done = []

        def call(text):
            time.sleep(0.05)
            done.append(1)
            if len(done) == 2:
                cancel.set()
            return ChatResult("x")

        t0 = time.time()
        res = series.run_series({None: "q"}, 50, call, workers=1, cancel=cancel)
        self.assertLess(len(res), 50)
        self.assertLess(time.time() - t0, 2.0)

    def test_evaluate_passes_versions(self):
        script = self.tmp / "p.check.py"
        script.write_text("def evaluate(a):\n    return ','.join('%s/%s' % (x['version'], x['index']) for x in a)", encoding="utf-8")
        res = [series.RunResult(1, 1, "a"), series.RunResult(2, 1, "b"), series.RunResult(2, 2, error="плохо")]
        out = series.evaluate(script, res)
        self.assertTrue(out.ok, out.error)
        self.assertEqual(out.text, "1/1,2/1")  # ответы с ошибкой оценщику не передаются

    def test_save_results_csv_bom_and_report(self):
        res = [series.RunResult(1, 1, "Ответ; с «точкой с запятой»\nи переносом", 7, None, 1.234),
               series.RunResult(2, 1, error="Нет сети")]
        csv_p, txt_p = series.save_results(res, self.tmp / "out" / "report", "Оценка: 5", {"Модель": "gpt"})
        raw = csv_p.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(raw.decode("utf-8-sig").splitlines(True), delimiter=";"))
        self.assertEqual(rows[0][:2], ["версия", "запуск"])
        self.assertEqual(rows[1][5], "Ответ; с «точкой с запятой»\nи переносом")
        self.assertEqual(rows[2][4], "ошибка")
        report = txt_p.read_text(encoding="utf-8")
        self.assertIn("версия 2, запуск 1", report)
        self.assertIn("Оценка: 5", report)
        self.assertIn("Модель: gpt", report)


if __name__ == "__main__":
    unittest.main()
