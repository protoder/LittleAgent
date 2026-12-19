import json
import re
import shutil
import threading
import unittest
from pathlib import Path

from littleagent.errors import AgentError, RateLimitError
from littleagent.models.base import ChatResult
from littleagent.practicum import artifacts, catalog, checks, engine, report, vibe
from littleagent.practicum import text_tools as tt
from tests.helpers import TmpCase

ROOT = Path(__file__).resolve().parents[1]
CAT = catalog.load_catalog(root=ROOT / "courses")


def T(task_id):
    return CAT.get(task_id)


class CatalogTests(unittest.TestCase):
    def test_expected_tasks_present_with_lesson_numbers(self):
        ids = {t["id"] for t in CAT.tasks}
        expected = {"2.2.1", "3.1.1", "3.1.2", "4.2.1", "4.5.1", "5.2.1", "5.2.2", "6.1.1", "6.1.2", "6.1.3",
                    "6.3.1", "6.3.2", "6.4.1", "6.5.1", "6.6.6", "7.1.P1", "7.2.1", "7.3.1", "7.4.P1", "8.4.5", "9.1.4", "9.1.5", "9.2.1"}
        self.assertEqual(ids, expected)
        self.assertEqual(T("6.5.1")["lesson_title"], "Абляция и разбор промпта")
        self.assertEqual(catalog.lesson_label(T("7.4.P1")).split(".")[0], "Урок 7")

    def test_catalog_is_self_consistent(self):
        for t in CAT.tasks:
            self.assertTrue(t["title"] and t["goal"], t["id"])
            declared = {i["name"] for i in t["inputs"]}
            seen_arms = set()
            for st in t["stages"]:
                for a in st["arms"]:
                    self.assertNotIn((st["id"], a["id"]), seen_arms)
                    for m in re.finditer(r"\{\{input:(\w+)\}\}", a["prompt"]):
                        self.assertIn(m.group(1), declared, (t["id"], a["id"]))
                    for m in re.finditer(r"\{\{stage:(\w+)\.(\w+)", a["prompt"]):
                        self.assertIn((m.group(1), m.group(2)), seen_arms, (t["id"], a["id"]))
                    self.assertTrue(a["prompt"].strip(), (t["id"], a["id"]))
                    # «**» допустимы только там, где они есть в самом промпте курса (9.2.1: markdown внутри промпта)
                    for leftover in (("[документ]", "[письмо]", "[текст]", "[сюда") if t["id"] == "9.2.1" else ("**", "[документ]", "[письмо]", "[текст]", "[сюда")):
                        self.assertNotIn(leftover, a["prompt"], (t["id"], a["id"]))
                    ids = [c["id"] for c in a["checks"]]
                    self.assertEqual(len(ids), len(set(ids)), (t["id"], a["id"]))
                    for c in a["checks"]:
                        self.assertIn(c["type"], checks.REGISTRY, (t["id"], c))
                    seen_arms.add((st["id"], a["id"]))
            for g in t["aggregates"]:
                self.assertTrue(any(a["id"] == g["arm"] for s in t["stages"] for a in s["arms"]))
            for m in t["manual"]:
                self.assertIn(m["type"], {"check", "int", "choice", "text", "search", "search_list", "open_artifact", "evaluate"})
            if t["kind"] == "experiment":
                self.assertTrue(t["stages"], t["id"])
            if t["kind"] == "vibe" and t["id"] != "9.1.5":
                self.assertIn(t["vibe"]["verifier"], vibe.VERIFIERS)

    def test_prompts_are_verbatim_from_course(self):
        p = T("4.2.1")["stages"][0]["arms"][0]["prompt"]
        self.assertIn("куров", p)  # опечатка курса сохранена, мы ничего «не исправляем»
        self.assertTrue(T("6.5.1")["stages"][0]["arms"][0]["prompt"].startswith("Ты"))
        rtf = T("3.1.2")["stages"][0]["arms"][1]["prompt"]
        self.assertIn("\\ansicpg1251", rtf)
        self.assertNotIn("\\\\ansicpg", rtf)
        self.assertEqual(len(T("6.5.1")["stages"][0]["arms"]), 5)
        self.assertEqual(T("6.1.3")["settings"]["runs"], 5)

    def test_calc_tasks_match_course_answers(self):
        # расчётных заданий в каталоге больше нет, но движок расчётов остаётся: проверяем его на примерах
        for calc, expected in (({"type": "cost", "tokens": 1300, "price_per_1000": 2}, "2.6"),
                               ({"type": "utf8_bytes", "word": "Привет"}, "12"),
                               ({"type": "median", "values": [900, 1000, 850, 950, 1200]}, "950")):
            self.assertEqual(catalog.run_calc({"calc": calc}), expected, calc["type"])

    def test_grouped_order(self):
        g = CAT.grouped()
        self.assertEqual(g[0][0], 2)
        self.assertEqual([c for c, _ in g], sorted(c for c, _ in g))

    def test_course_prompts_extracted_to_prompt_catalog(self):
        from littleagent import prompts
        root = prompts.load_catalog(ROOT / "prompts")
        names = {p.name for f in root.folders for g in f.folders for p in g.prompts}
        self.assertTrue({"Слепок стиля автора", "Сокращатель промптов"} <= names, names)


class TextToolsTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(tt.parse_numbers("Ответ: 286 168 752."), [286168752])
        self.assertEqual(tt.parse_numbers("286,168,752"), [286168752])
        self.assertEqual(tt.parse_numbers("286\u00a0168\u00a0752"), [286168752])
        self.assertEqual(tt.parse_numbers("около 2,5 кг и 3.5"), [2.5, 3.5])
        self.assertEqual(tt.parse_numbers("12 и 7"), [12, 7])

    def test_rtf_to_text(self):
        rtf = "{\\rtf1\\ansi\\ansicpg1251{\\fonttbl{\\f0\\fcharset204 Arial;}}\\f0 \\'cf\\'f0\\'e8\\'e2\\'e5\\'f2, \\u1084?\\u1080?\\u1088?\\par}"
        self.assertEqual(tt.rtf_to_text(rtf), "Привет, мир")

    def test_section_and_json(self):
        txt = "1. «ПРОФИЛЬ»\nтекст\n\n2. «ГОТОВЫЙ БЛОК ДЛЯ ВСТАВКИ В ПРОМПТ»\nпиши коротко\nбез воды\n\n3. «ЧЕГО НЕ ХВАТАЕТ»\nещё"
        self.assertEqual(tt.extract_section(txt, "ГОТОВЫЙ БЛОК"), "пиши коротко\nбез воды")
        self.assertIsNone(tt.extract_section("нет", "ГОТОВЫЙ БЛОК"))
        self.assertEqual(tt.lenient_json('Вот: {"a": 1} спасибо'), {"a": 1})
        self.assertEqual(tt.lenient_json("```json\n[1,2]\n```"), [1, 2])


def chk(type_, **kw):
    return {"type": type_, "id": "x", "label": "x", **kw}


def res(spec, text, **ctx):
    return checks.run_check(spec, text, ctx)


class CheckTests(unittest.TestCase):
    def test_strict_json_vs_lenient(self):
        self.assertTrue(res(chk("json_parse"), '{"a": 1}').passed)
        r = res(chk("json_parse"), 'Вот JSON: {"a": 1}')
        self.assertFalse(r.passed)
        self.assertIn("вне JSON", r.note)
        self.assertIn("блок кода", res(chk("json_parse"), '```json\n{"a":1}\n```').note)
        self.assertTrue(res(chk("json_keys", keys=["a", "b"]), 'Вот: {"a":1,"b":2}').passed)
        r = res(chk("json_keys", keys=["a", "b"]), '{"a":1,"c":2}')
        self.assertFalse(r.passed)
        self.assertIn("нет: b", r.note)
        self.assertIn("лишние: c", r.note)

    def test_json_fields(self):
        t = '{"command": "open_url", "params": {"url": "https://example.com/x"}}'
        self.assertTrue(res(chk("json_equals", field="command", value="open_url"), t).passed)
        self.assertTrue(res(chk("json_url", field="params.url"), t).passed)
        self.assertFalse(res(chk("json_url", field="params.url"), '{"params": {"url": "not a url"}}').passed)
        self.assertFalse(res(chk("json_enum", field="u", values=["a", "b"]), '{"u": "c"}').passed)

    def test_number_modes(self):
        self.assertTrue(res(chk("number", mode="last", expected=35), "Считаем 5+30. Итого 35").passed)
        self.assertFalse(res(chk("number", mode="last", expected=35), "Итого 36").passed)
        self.assertTrue(res(chk("number", mode="tag", tag="answer", expected=286168752), "<reasoning>1+1</reasoning><answer>286 168 752</answer>").passed)
        r = res(chk("number", mode="tag", tag="answer", expected=1), "просто 1")
        self.assertFalse(r.passed)
        self.assertIn("нет тега", r.note)
        self.assertEqual(res(chk("number", mode="first"), "Примерно 850 кг, возможно 900").value, 850)

    def test_text_checks(self):
        self.assertTrue(res(chk("equals_text", expected="яифарголафецнэорткелэ"), ' «Яифарголафецнэорткелэ». ').passed)
        self.assertFalse(res(chk("equals_text", expected="abc"), "abd").passed)
        self.assertEqual(res(chk("words", max=5), "раз два три").value, 3)
        self.assertFalse(res(chk("words", max=2), "раз два три").passed)
        self.assertIsNone(res(chk("words"), "раз два три").passed)  # только измерение
        s = chk("contains", scope="first_sentence", pattern=r"извин")
        self.assertTrue(res(s, "Приносим извинения. Заказ задержан.").passed)
        self.assertFalse(res(s, "Заказ задержан. Извините.").passed)
        self.assertTrue(res(chk("contains", pattern=r"(?=.*промокод)(?=.*10\s*%)"), "Ваш ПРОМОКОД даёт 10 %").passed)

    def test_only_text_heuristic(self):
        self.assertTrue(res(chk("only_text"), "Здравствуйте!\n\nВаш заказ задержан.\n\nС уважением, магазин").passed)
        self.assertFalse(res(chk("only_text"), "Конечно! Вот письмо:\n\nЗдравствуйте").passed)
        self.assertFalse(res(chk("only_text"), "Здравствуйте!\n\nЕсли нужно, могу сократить письмо.").passed)

    def test_classify(self):
        spec = chk("classify", good=["null"], default="другое", rules=[{"label": "null", "pattern": r"^\W*null\W*$"},
                                                                       {"label": "14 марта", "pattern": r"14\s+марта"}])
        self.assertEqual(res(spec, " null.").value, "null")
        self.assertTrue(res(spec, "null").passed)
        self.assertEqual(res(spec, "14 марта").value, "14 марта")
        self.assertFalse(res(spec, "14 марта").passed)
        self.assertEqual(res(spec, "не знаю").value, "другое")

    def test_csv_bom_rtf(self):
        spec = chk("csv_table", delimiter=",", columns=["product", "price", "quantity"], rows=2)
        good = "```csv\nproduct,price,quantity\nA,1,2\nB,3,4\n```"
        self.assertTrue(res(spec, good).passed)
        self.assertTrue(res(chk("code_block_only"), good).passed)
        self.assertFalse(res(chk("code_block_only"), "Вот:\n" + good).passed)
        bad = res(spec, "product;price;quantity\nA;1;2")
        self.assertFalse(bad.passed)
        self.assertIn("заголовок", bad.note)
        self.assertTrue(res(chk("bom"), "\ufeffa;b").passed)
        self.assertFalse(res(chk("bom"), "a;b").passed)
        rtf = "{\\rtf1\\ansi\\ansicpg1251{\\fonttbl{\\f0\\fcharset204 Arial;}}\\f0 \\'cf\\'f0\\'e8\\'e2\\'e5\\'f2, \\'ec\\'e8\\'f0\\par}"
        self.assertTrue(res(chk("rtf", expected_text="Привет, мир"), rtf).passed)
        r = res(chk("rtf"), "{\\rtf1\\ansi Hello}")
        self.assertFalse(r.passed)
        self.assertIn("ansicpg1251", r.note)

    def test_metrics_and_misc(self):
        self.assertEqual(res(chk("list_items"), "1. а\n2. б\n- в\nтекст").value, 3)
        self.assertEqual(res(chk("regex_count", pattern=r"хорош"), "хорошо, хорошая работа").value, 2)
        self.assertEqual(res(chk("avg_sentence_words"), "Раз два. Три четыре пять шесть.").value, 3.0)
        self.assertTrue(res(chk("tag_present", tag="answer"), "<answer>1</answer>").passed)
        r = res(chk("shorter_than_input", input="p", field="short"), '{"short": "кратко"}', inputs={"p": "очень длинный исходный промпт"})
        self.assertTrue(r.passed)
        self.assertEqual(res(chk("judge", rubric="r"), "x").passed, None)  # судья выключен
        self.assertTrue(res(chk("judge", rubric="r"), "x", judge=lambda rb, t: (True, "ок")).passed)
        self.assertIn("неизвестный", res({"type": "nope", "id": "x"}, "t").note)


def fake_call(answers):
    """answers(system, prompt, temperature) -> text"""
    def call(system, prompt, temp, max_tokens):
        return ChatResult(answers(system, prompt, temp), 5)
    return call


class EngineTests(unittest.TestCase):
    def test_token_task_counts_correct_answers_per_arm(self):
        def ans(system, prompt, temp):
            return "яифарголафецнэорткелэ" if "разверни" in prompt.lower() or "задом" in prompt.lower() or "обратном" in prompt.lower() else "В слове 2 буквы «о»: 2"
        task = T("2.2.1")
        run = engine.execute(task, {}, fake_call(ans), runs=4)
        self.assertEqual(len(run.answers), 8)
        sm = report.summarize(task, run)
        by = {a["arm"]: a for a in sm["arms"]}
        self.assertEqual(by["p2"]["checks"][0]["passed"], 4)
        text = report.render_report(task, run, sm)
        self.assertIn("верно 4 из 4", text)
        self.assertNotIn("Урок 2.2", text)                # описание задания в отчёт не входит
        self.assertTrue(text.rstrip().endswith("Мой вывод:"))   # внизу пустое поле для ручного заполнения
        for mark in ("**", "##", "_не", "> "):
            self.assertNotIn(mark, text)                  # обычный текст, без разметки

    def test_temperature_and_runs_overrides(self):
        seen = []
        task = T("6.3.1")
        engine.execute(task, {}, fake_call(lambda s, p, t: seen.append(t) or "35"), runs=2, temperature=0.3)
        self.assertEqual(set(seen), {0.3})
        seen.clear()
        run = engine.execute(task, {}, fake_call(lambda s, p, t: seen.append(t) or "35"))
        self.assertEqual(len(run.answers), 4 * 5 + 3)   # часть 1: 4×5 (не более 5), часть 2: 3×1 (runs=1 в самом задании)
        self.assertEqual(set(seen), {0.7})

    def test_chain_passes_previous_answer_and_section(self):
        prompts = []

        def ans(s, p, t):
            prompts.append(p)
            return "1. Статья А\n2. Статья Б" if len(prompts) == 1 else "Статья Б не существует — ошибка"
        run = engine.execute(T("3.1.1"), {}, fake_call(ans))
        self.assertIn("1. Статья А\n2. Статья Б", prompts[1])
        sm = report.summarize(T("3.1.1"), run)
        self.assertEqual(sm["arms"][0]["checks"][0]["stats"]["median"], 2)
        self.assertEqual(sm["arms"][1]["checks"][0]["passed"], 1)  # второй чат указал на ошибки

        style = "1. «ПРОФИЛЬ»\nописание\n\n2. «ГОТОВЫЙ БЛОК ДЛЯ ВСТАВКИ В ПРОМПТ»\nПиши коротко и с юмором.\n\n3. «ЧЕГО НЕ ХВАТАЕТ»\nпримеры"
        sent = []
        run = engine.execute(T("9.1.5"), {"corpus": "мои тексты"}, fake_call(lambda s, p, t: sent.append(p) or (style if len(sent) == 1 else "текст")))
        gen = [p for p in sent if "Стиль:" in p][0]
        self.assertIn("Пиши коротко и с юмором.", gen)
        self.assertNotIn("ЧЕГО НЕ ХВАТАЕТ", gen)
        self.assertIn("мои тексты", sent[0])

    def test_style_to_text_to_check_pipeline_with_system_from_previous_stage(self):
        seen = []

        def call(system, prompt, temp, mt):
            seen.append((system, prompt))
            if len(seen) == 1:
                return ChatResult("СИСТЕМНЫЙ ПРОМПТ ОБЪЕДИНЁННЫЙ", 1)
            if len(seen) == 2:
                return ChatResult("Проход 2\nP_residual: 8\nStyle-Match: 81\n\nИтоговый текст про проверку ответов.", 1)
            return ChatResult("Вероятность ИИ около 35 %. Признаки: ...", 1)
        task = T("9.2.1")
        run = engine.execute(task, {"style_profile": "пиши коротко", "plan": "1. тезис\n2. пример"}, call)
        self.assertIn("пиши коротко", seen[0][1])
        self.assertIn("ПРОМПТ ДЛЯ УМЕНЬШЕНИЯ МАШИННОГО СЛЕДА", seen[0][1])
        self.assertEqual(seen[1][0], "СИСТЕМНЫЙ ПРОМПТ ОБЪЕДИНЁННЫЙ")   # system второго шага — ответ первого
        self.assertIn("1. тезис", seen[1][1])
        self.assertTrue(seen[2][1].endswith("Итоговый текст про проверку ответов."))   # метрики прохода отброшены
        self.assertNotIn("P_residual", seen[2][1])
        self.assertEqual(run.first_ok("s3", "detect").check("p_ai").value, 35)
        self.assertTrue(run.first_ok("s2", "gen").check("metrics").passed)
        run.manual["edit"] = {"text": "поправленный", "answer": "Теперь вероятность 12%"}
        md = report.render_report(task, run)
        self.assertIn("Оценка после правок: 12% (до правок: 35%)", md)

    def test_missing_required_input_and_missing_section(self):
        with self.assertRaises(AgentError) as cm:
            engine.execute(T("7.4.P1"), {}, fake_call(lambda *a: "x"))
        self.assertIn("Заполните поле", str(cm.exception))
        with self.assertRaises(AgentError) as cm:
            engine.execute(T("9.1.5"), {"corpus": "т"}, fake_call(lambda *a: "ответ без разделов"))
        self.assertIn("нет раздела", str(cm.exception))

    def test_api_errors_are_recorded_per_answer_and_total_failure_raises(self):
        n = {"i": 0}

        def call(system, prompt, temp, mt):
            n["i"] += 1
            if n["i"] % 2 == 0:
                raise RateLimitError("лимит")
            return ChatResult("35", 1)
        run = engine.execute(T("6.3.1"), {}, call, runs=4, workers=1)
        self.assertTrue(any(a.error for a in run.answers))
        self.assertEqual(report.summarize(T("6.3.1"), run)["arms"][0]["errors"], 2)

        def boom(*a):
            raise RateLimitError("лимит")
        with self.assertRaises(AgentError):
            engine.execute(T("2.2.1"), {}, boom, runs=2)

    def test_cancel_returns_partial_run(self):
        cancel = threading.Event()
        count = {"n": 0}

        def call(s, p, t, mt):
            count["n"] += 1
            if count["n"] == 3:
                cancel.set()
            return ChatResult("35", 1)
        run = engine.execute(T("6.3.1"), {}, call, runs=10, workers=1, cancel=cancel)
        self.assertTrue(run.cancelled)
        self.assertLess(len(run.answers), 40)

    def test_judge_checks_run_only_when_enabled(self):
        task = T("7.3.1")
        run = engine.execute(task, {}, fake_call(lambda *a: "1. пункт"))
        self.assertIsNone(run.answers[0].check("caveats").passed)
        calls = []

        def call(system, prompt, temp, mt):
            calls.append(prompt)
            return ChatResult('{"pass": true, "reason": "есть оговорка"}' if "Критерий" in prompt else "1. пункт", 1)
        run = engine.execute(task, {}, call, judge=engine.make_judge(call))
        self.assertTrue(run.answers[0].check("caveats").passed)
        self.assertIn("судья", run.answers[0].check("caveats").note)
        self.assertTrue(any("Критерий" in p for p in calls))


class ReportTests(TmpCase):
    def test_trap_tally_and_report_files(self):
        task = T("6.3.2")
        replies = iter(["14 марта", "null", "null", "Собрание 5 апреля", "14 марта"] * 4)
        run = engine.execute(task, {}, fake_call(lambda *a: next(replies)), runs=5, workers=1)
        run.manual["_conclusion"] = "С указанием про null ловушек меньше."
        sm = report.summarize(task, run)
        tally = sm["arms"][0]["checks"][0]["tally"]
        self.assertEqual(tally["14 марта (ловушка)"], 2)
        self.assertEqual(tally["нет даты / null"], 2)
        self.assertEqual(tally["выдумана другая дата"], 1)
        out = report.new_run_dir(self.tmp, task["id"])
        md_path = report.save_run(task, run, out)
        md = md_path.read_text(encoding="utf-8")
        self.assertIn("«14 марта (ловушка)» — 2", md)
        self.assertIn("С указанием про null", md)
        self.assertIn("Мой вывод:", md)
        rows = (out / "answers.csv").read_bytes()
        self.assertTrue(rows.startswith(b"\xef\xbb\xbf"))
        again = engine.TaskRun.from_dict(json.loads((out / "run.json").read_text(encoding="utf-8")))
        self.assertEqual(len(again.answers), len(run.answers))
        self.assertEqual(again.answers[0].checks[0].label, run.answers[0].checks[0].label)
        self.assertEqual(report.latest_run_dir(self.tmp, task["id"]), out)

    def test_word_limit_stats_and_bull_median(self):
        task = T("6.1.3")
        run = engine.execute(task, {}, fake_call(lambda s, p, t: " ".join(["слово"] * (200 if "кратко" in p.lower() and "150" not in p else 100))),
                             runs=3, workers=1)
        sm = report.summarize(task, run)
        q1, q2 = sm["arms"]
        self.assertEqual(q1["checks"][0]["over_limit"], 3)
        self.assertEqual(q2["checks"][0]["passed"], 3)
        vals = iter(["Около 1000 кг", "800", "950", "900", "1100", "700", "910"])
        task = T("7.2.1")
        run = engine.execute(task, {}, fake_call(lambda *a: next(vals)), workers=1)
        g = report.summarize(task, run)["aggregates"][0]
        self.assertEqual(g["median"], 910)
        self.assertTrue(g["closer"])
        self.assertIn("ближе", report.render_report(task, run))

    def test_ablation_mean_features(self):
        task = T("6.5.1")
        good = "Извините за задержку заказа. На складе возникла проблема. Новая дата — 25 ноября. Промокод ПРОЩЕНИЕ даёт 10% скидки."
        run = engine.execute(task, {}, fake_call(lambda *a: good), runs=2, workers=2)
        arm = report.summarize(task, run)["arms"][0]
        self.assertEqual(arm["features_total"], 6)
        self.assertEqual(arm["mean_passed"], 6.0)
        self.assertEqual(arm["full_ok"], 2)


class ArtifactTests(TmpCase):
    def test_csv_variants_and_forecast(self):
        task = T("5.2.1")
        csv_text = "```csv\nтовар;цена;количество\nЯблоки;10;5\n```"
        run = engine.execute(task, {}, fake_call(lambda *a: csv_text), runs=1)
        files = artifacts.save_artifacts(task, run, self.tmp)
        names = {f.name for f in files}
        self.assertEqual(names, {"File_p1.csv", "File_p1.utf-8-sig.csv", "File_p2.csv", "File_p2.utf-8-sig.csv"})
        plain = (self.tmp / "File_p1.csv").read_bytes()
        signed = (self.tmp / "File_p1.utf-8-sig.csv").read_bytes()
        self.assertFalse(plain.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(signed.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(signed[3:], plain)
        a1 = " ".join(artifacts.analyze_file(self.tmp / "File_p1.csv"))
        a2 = " ".join(artifacts.analyze_file(self.tmp / "File_p1.utf-8-sig.csv"))
        self.assertIn("кракозябры", a1)
        self.assertIn("отобразятся верно", a2)
        self.assertIn("столбцов 3", a2)

    def test_comma_csv_warns_about_russian_excel(self):
        notes = " ".join(artifacts.analyze_csv_bytes(b"product,price,quantity\nA,1,2\n"))
        self.assertIn("одним столбцом", notes)

    def test_rtf_written_in_cp1251_with_unicode_escapes_for_the_rest(self):
        task = T("5.2.2")
        rtf = "{\\rtf1\\ansi\\ansicpg1251{\\fonttbl{\\f0\\fcharset204 Arial;}}\\f0 Привет, мир ✓\\par}"
        run = engine.execute(task, {}, fake_call(lambda *a: "```\n" + rtf + "\n```"), runs=1)
        files = artifacts.save_artifacts(task, run, self.tmp)
        data = (self.tmp / "hello.rtf").read_bytes()
        self.assertTrue(data.startswith(b"{\\rtf1"))
        self.assertIn("Привет".encode("cp1251"), data)
        self.assertIn(b"\\u10003?", data)
        notes = " ".join(artifacts.analyze_rtf_bytes(data))
        self.assertIn("соответствует заголовку", notes)
        self.assertIn("Привет, мир", notes)
        utf = " ".join(artifacts.analyze_rtf_bytes((self.tmp / "hello.utf-8.rtf").read_bytes()))
        self.assertIn("UTF-8", utf)


class VibeTests(TmpCase):
    def spec(self, task_id="9.1.4", attempts=3):
        s = dict(T(task_id)["vibe"])
        s["max_attempts"] = attempts
        return s

    def test_error_is_fed_back_and_second_attempt_passes(self):
        good = (ROOT / "courses/308835/reference/merge_texts.py").read_text(encoding="utf-8")
        prompts = []

        def call(system, prompt, temp, mt):
            prompts.append(prompt)
            if len(prompts) == 1:
                return ChatResult("```python\nprint('ничего не делаю')\n```", 1)
            return ChatResult(f"Вот:\n```python\n{good}```\nГотово.", 1)
        seen = []
        res = vibe.run_vibe(self.spec(), call, self.tmp, on_attempt=seen.append)
        self.assertTrue(res.ok)
        self.assertEqual([a.ok for a in res.attempts], [False, True])
        self.assertIn("merged.txt не создан", prompts[1])         # сообщение об ошибке — модели
        self.assertIn("print('ничего не делаю')", prompts[1])      # и текущий код
        self.assertIn("```python", prompts[0])
        self.assertTrue((res.final.dir / "main.py").exists())
        self.assertEqual(len(seen), 2)

    def test_gives_up_after_max_attempts(self):
        res = vibe.run_vibe(self.spec(attempts=2), lambda *a: ChatResult("```python\nraise SystemExit(3)\n```", 1), self.tmp)
        self.assertFalse(res.ok)
        self.assertEqual(len(res.attempts), 2)
        self.assertIn("код 3", res.final.message)

    def test_wrong_output_is_explained(self):
        code = "import sys\nfrom pathlib import Path\nPath(sys.argv[1], 'merged.txt').write_text('только первый', encoding='utf-8')\n"
        ok, msg, _ = vibe.check_program(T("9.1.4")["vibe"], self._write(code), self.tmp / "w")
        self.assertFalse(ok)
        self.assertIn("Ожидалось", msg)

    def _write(self, code):
        p = self.tmp / "prog.py"
        p.write_text(code, encoding="utf-8")
        return p

    def test_reference_merge_passes_and_cp1251_matters(self):
        ref = ROOT / "courses/308835/reference/merge_texts.py"
        self.assertTrue(vibe.check_program(T("9.1.4")["vibe"], ref, self.tmp / "w")[0])
        naive = ("import sys\nfrom pathlib import Path\nout=[]\n"
                 "for f in sorted(Path(sys.argv[1]).glob('*.txt')):\n    out.append(f.read_text(encoding='utf-8'))\n"
                 "Path(sys.argv[1],'merged.txt').write_text('\\n***\\n'.join(out), encoding='utf-8')\n")
        ok, msg, log = vibe.check_program(T("9.1.4")["vibe"], self._write(naive), self.tmp / "w2")
        self.assertFalse(ok)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "нет ffmpeg")
    def test_cut_pauses_verifier_accepts_reference_and_rejects_noop(self):
        ref = ROOT / "courses/308835/reference/cut_pauses.py"
        ok, msg, _ = vibe.check_program(T("8.4.5")["vibe"], ref, self.tmp / "w")
        self.assertTrue(ok, msg)
        noop = self._write("import shutil, sys\nshutil.copy(sys.argv[1], sys.argv[2])\n")
        ok, msg, _ = vibe.check_program(T("8.4.5")["vibe"], noop, self.tmp / "w2")
        self.assertFalse(ok)
        self.assertIn("не уменьшилась", msg)

    def test_extract_code_variants(self):
        self.assertEqual(vibe.extract_code("```python\nprint(1)\n```\nпояснение"), "print(1)\n")
        self.assertEqual(vibe.extract_code("```\nx=1\n```"), "x=1\n")
        self.assertEqual(vibe.extract_code("print(2)"), "print(2)\n")


if __name__ == "__main__":
    unittest.main()


class DiagnosticsTests(unittest.TestCase):
    """Строки диагностики: ✔ требование / ✘ требование, получено X / • измерение: значение."""

    @classmethod
    def setUpClass(cls):
        import json
        from littleagent import paths
        with open(ROOT / "courses" / "308835" / "tasks.json", encoding="utf-8") as f:
            cls.tasks = {t["id"]: t for t in json.load(f)["tasks"]}

    def check(self, task_id, arm, text, ctx=None):
        from littleagent.practicum import checks
        spec = next(a for s in self.tasks[task_id]["stages"] for a in s["arms"] if a["id"] == arm)["checks"][0]
        return checks.describe(checks.run_check(spec, text, ctx))

    def test_reported_examples(self):
        self.assertEqual(self.check("2.2.1", "p2", "3"), "✘ Число букв «о» должно быть 2, получено 3")
        self.assertEqual(self.check("2.2.1", "p2", "2"), "✔ Число букв «о» должно быть 2")
        self.assertEqual(self.check("2.2.1", "p1", "огичеллнеореел"),
                         "✘ Слово должно быть развёрнуто как «яифарголафецнэорткелэ», получено «огичеллнеореел»")
        self.assertEqual(self.check("2.2.1", "p1", "яифарголафецнэорткелэ"),
                         "✔ Слово должно быть развёрнуто как «яифарголафецнэорткелэ»")

    def test_course_answers_are_correct_and_pass(self):
        """Ожидаемые значения в каталоге сверены с вычислением: ответ, который даёт курс, проходит проверку."""
        self.assertEqual("электроэнцефалография"[::-1], "яифарголафецнэорткелэ")
        self.assertEqual("электроэнцефалография".count("о"), 2)
        self.assertEqual(48372 * 5916, 286168752)
        self.assertEqual(sum(1 for n in range(1000, 10000) if sum(map(int, str(n))) == 5), 35)
        arm = next(a["id"] for s in self.tasks["6.3.1"]["stages"] for a in s["arms"] if "четырёхзначных" in a["prompt"])
        self.assertEqual(self.check("6.3.1", arm, "Итого: 35"), "✔ Ответ должен быть 35")
        self.assertEqual(self.check("6.3.1", arm, "Итого: 36"), "✘ Ответ должен быть 35, получено 36")
        self.assertEqual(self.check("7.1.P1", "p1", "286 168 752"), "✔ Ответ должен быть 286168752")
        self.assertEqual(self.check("7.1.P1", "p1", "286168753"), "✘ Ответ должен быть 286168752, получено 286168753")
        self.assertEqual(self.check("3.1.1", "p1", "\n".join(f"{i}. запись" for i in range(1, 21))), "✔ Записей в списке должно быть 20")
        self.assertEqual(self.check("3.1.1", "p1", "\n".join(f"{i}. запись" for i in range(1, 18))), "✘ Записей в списке должно быть 20, получено 17")

    def test_failed_lines_say_what_was_required_and_never_repeat_labels(self):
        """Для каждой проверки каталога на заведомо плохом ответе: строка начинается с ✘ или •, без «= 2 = 3» и без дублей."""
        from littleagent.practicum import checks

        def walk(o):
            if isinstance(o, dict):
                if o.get("type") in checks.REGISTRY and "id" in o and "label" in o and "arms" not in o:
                    yield o
                for v in o.values():
                    yield from walk(v)
            elif isinstance(o, list):
                for v in o:
                    yield from walk(v)
        n = 0
        for spec in walk(list(self.tasks.values())):
            n += 1
            line = checks.describe(checks.run_check(spec, "Конечно! 3", {}))
            self.assertIn(line[0], "✘•✔", line)
            self.assertNotRegex(line, r"= \S+ = ", line)                    # старый формат «Число букв «о» = 2 = 3»
            self.assertNotIn("(получено", line)
            body = line[2:]
            self.assertFalse(body.count(spec["label"]) > 1, line)
            if line[0] == "✘" and "expected" in spec:
                self.assertTrue("получено" in line or "не найдено" in line or "нет тега" in line, line)
        self.assertGreater(n, 40)


class PromptEditsTests(TmpCase):
    def fresh(self):
        tasks = json.loads((ROOT / "courses" / "308835" / "tasks.json").read_text(encoding="utf-8"))["tasks"]
        from littleagent.practicum import prompt_edits
        return tasks, prompt_edits.PromptEdits(self.tmp / "data" / "prompt_edits.json", tasks), prompt_edits

    def test_edit_is_applied_saved_and_restored_on_next_start(self):
        tasks, pe, mod = self.fresh()
        task = next(t for t in tasks if t["id"] == "2.2.1")
        orig = task["stages"][0]["arms"][0]["prompt"]
        self.assertTrue(pe.set("2.2.1", "s1/p1/prompt", orig + " Ответь по-русски."))
        self.assertEqual(task["stages"][0]["arms"][0]["prompt"], orig + " Ответь по-русски.")   # движок увидит новый текст
        self.assertTrue(pe.is_modified("2.2.1", "s1/p1/prompt"))
        self.assertFalse(pe.is_modified("2.2.1", "s1/p2/prompt"))
        tasks2, pe2, _ = self.fresh()                                                           # «перезапуск программы»
        self.assertEqual(next(t for t in tasks2 if t["id"] == "2.2.1")["stages"][0]["arms"][0]["prompt"], orig + " Ответь по-русски.")
        self.assertEqual(pe2.original_of("2.2.1", "s1/p1/prompt"), orig)
        self.assertEqual(pe2.reset("2.2.1", "s1/p1/prompt"), orig)
        self.assertFalse(pe2.is_modified("2.2.1", "s1/p1/prompt"))
        self.assertEqual(json.loads((self.tmp / "data" / "prompt_edits.json").read_text(encoding="utf-8")), {})

    def test_same_text_is_not_an_edit_and_catalog_file_is_untouched(self):
        tasks, pe, _ = self.fresh()
        before = (ROOT / "courses" / "308835" / "tasks.json").read_bytes()
        orig = pe.get("2.2.1", "s1/p1/prompt")
        self.assertFalse(pe.set("2.2.1", "s1/p1/prompt", orig))
        pe.set("2.2.1", "s1/p2/prompt", "другой текст")
        self.assertEqual((ROOT / "courses" / "308835" / "tasks.json").read_bytes(), before)

    def test_edited_prompt_is_what_the_model_receives(self):
        tasks, pe, _ = self.fresh()
        task = next(t for t in tasks if t["id"] == "2.2.1")
        pe.set("2.2.1", "s1/p2/prompt", "МОЙ ТЕКСТ ПРОМПТА 2")
        seen = []
        engine.execute(task, {}, fake_call(lambda s, p, t: seen.append(p) or "2"), runs=1, workers=1)
        self.assertIn("МОЙ ТЕКСТ ПРОМПТА 2", seen)

    def test_system_and_vibe_fields_are_editable_and_broken_file_is_ignored(self):
        tasks, pe, mod = self.fresh()
        keys = {t["id"]: [k for k, _h, _f in mod.fields(t)] for t in tasks}
        self.assertIn("s2/gen/system", keys["9.2.1"])
        self.assertEqual(keys["8.4.5"], ["vibe/task_text"])
        pe.set("8.4.5", "vibe/task_text", "Моя задача")
        self.assertEqual(next(t for t in tasks if t["id"] == "8.4.5")["vibe"]["task_text"], "Моя задача")
        (self.tmp / "data" / "prompt_edits.json").write_text("{не json", encoding="utf-8")
        tasks3, pe3, _ = self.fresh()
        self.assertEqual(pe3.edits, {})                           # испорченный файл не ломает запуск

    def test_report_is_plain_text_with_manual_field(self):
        task = T("2.2.1")
        run = engine.execute(task, {}, fake_call(lambda s, p, t: "яифарголафецнэорткелэ" if "наперёд" in p else "3"), runs=2, workers=1)
        text = report.render_report(task, run)
        self.assertIn("Промпт 1 (разворот слова) — запусков: 2", text)
        self.assertIn("верно 2 из 2", text)                       # разворот слова верный
        self.assertIn("верно 0 из 2", text)                       # букв «о» названо 3, а должно быть 2
        self.assertIn("получено 3 (×2)", text)
        run.manual[report.CONCLUSION_KEY] = "Модель путает буквы."
        self.assertTrue(report.render_report(task, run).endswith("Мой вывод:\nМодель путает буквы.\n"))
