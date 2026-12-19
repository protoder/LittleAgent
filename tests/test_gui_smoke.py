"""Дымовые тесты GUI-логики на заглушке tkinter (если настоящего tkinter нет). На Windows с tkinter тест пропускается:
там вместо него — ручная приёмка (см. docs/PROGRESS.md)."""
import importlib
import os
import sys
import time
import unittest
from unittest import mock

try:
    import tkinter  # noqa: F401
    REAL_TK = True
except ImportError:
    REAL_TK = False

from tests.helpers import TmpCase


@unittest.skipIf(REAL_TK, "есть настоящий tkinter — проверяйте вручную")
class GuiSmokeTests(TmpCase):
    @classmethod
    def setUpClass(cls):
        from tests import tkstub
        cls.stub = tkstub
        tkstub.install()

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        for m in [m for m in sys.modules if m.startswith("littleagent.gui")]:
            del sys.modules[m]
        from littleagent.secrets import MemoryBackend
        from littleagent.services import Services
        from littleagent.gui.app import App
        from littleagent.models.base import BaseModel, ChatResult

        class FakeModel(BaseModel):
            provider_id, title, known_models, default_model = "fake", "Подделка", ["f1"], "f1"

            def chat(self, system, user, temperature, max_tokens):
                return ChatResult(f"ответ[{temperature}]: {user}", 7)

        self.svc = Services(MemoryBackend())
        self.svc.registry["fake"] = FakeModel
        self.svc.set_key("fake", "K-123456")
        self.svc.settings.set("provider", "fake")
        for key in ("ads_url", "update_url", "update_url2"):
            self.svc.settings.set(key, "")  # тесты не ходят в сеть
        self.app = App(self.svc)

    def pump(self, cond, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            self.app.ui._poll()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_window_built_with_all_tabs_and_centered_geometry(self):
        self.assertEqual(self.app.ctx.request_tab, self.app.request_tab)
        self.assertEqual(self.app._normal_geom, "1150x780+385+150")  # по центру экрана 1920x1080

    def test_geometry_saved_on_close_and_used_next_time(self):
        self.app._normal_geom = "900x600+50+60"
        self.app.on_close()
        self.assertEqual(self.svc.settings.get("window_geometry"), "900x600+50+60")
        from littleagent.settings import Settings
        self.assertEqual(Settings(self.tmp / "data" / "settings.json").get("window_geometry"), "900x600+50+60")

    def test_temperature_scale_rounds_and_label_updates(self):
        t = self.app.request_tab
        self.assertEqual(t.temp.get(), 0.0)  # по умолчанию 0
        t._on_scale("0.74")
        self.assertEqual(t.temp.get(), 0.7)
        self.assertEqual(t.temp_label.kw["text"], "0.7")
        t._on_scale("1.96")
        self.assertEqual(t.temp.get(), 2.0)
        self.assertEqual(self.svc.settings.get("temperature"), 2.0)

    def test_send_request_end_to_end(self):
        t = self.app.request_tab
        t.provider_var.set("Подделка")
        t.title_to_id["Подделка"] = "fake"
        t.model_var.set("f1")
        t.user.insert("1.0", "Привет")
        t._on_scale("0.5")
        t.send()
        # кусок ответа появляется раньше, чем завершается задача и заполняется строка «Токенов» — ждём именно её
        self.assertTrue(self.pump(lambda: "Токенов" in t.info.kw.get("text", "")))
        self.assertIn("ответ[0.5]: Привет", t.answer.get("1.0", "end"))
        self.assertIn("Токенов: 7", t.info.kw["text"])
        self.assertEqual(self.svc.settings.get_model("fake"), "f1")  # выбор модели запомнился

    def _register(self, cls, title):
        self.svc.registry[cls.provider_id] = cls
        self.svc.set_key(cls.provider_id, "K-123456")
        t = self.app.request_tab
        t.title_to_id[title] = cls.provider_id
        t.provider_var.set(title)
        t.model_var.set("m")
        return t

    def test_streaming_answer_arrives_in_pieces(self):
        from littleagent.models.base import BaseModel, ChatResult

        class StreamFake(BaseModel):
            provider_id, supports_streaming = "sfake", True

            def chat(self, *a):
                raise AssertionError("в режиме стриминга должен вызываться chat_stream")

            def chat_stream(self, system, user, temperature, max_tokens, on_chunk):
                for p in ("а", "б", "в"):
                    on_chunk(p)
                return ChatResult("абв", 5)

        t = self._register(StreamFake, "Поток")
        t.user.insert("1.0", "q")
        self.assertTrue(t.stream_var.get())  # по умолчанию включено
        t.send()
        self.assertTrue(self.pump(lambda: t.info.kw.get("text", "").startswith("Токенов")))
        self.assertEqual(t.answer.get("1.0", "end"), "абв")

    def test_non_stream_mode_and_automatic_retry_in_request_tab(self):
        from littleagent.errors import RateLimitError
        from littleagent.models.base import BaseModel, ChatResult
        calls = []

        class Limited(BaseModel):
            provider_id = "limited"

            def chat(self, system, user, temperature, max_tokens):
                calls.append(1)
                if len(calls) == 1:
                    raise RateLimitError("лимит")
                return ChatResult("с повтором", 2)

        self.svc.settings.set("retry_delay", 0.01)
        self.svc.settings.set("rate_limit_delay", 0.01)
        t = self._register(Limited, "Лимит")
        t.stream_var.set(False)
        t.user.insert("1.0", "q")
        t.send()
        self.assertTrue(self.pump(lambda: "с повтором" in t.answer.get("1.0", "end")))
        self.assertEqual(len(calls), 2)
        self.assertFalse(self.svc.settings.get("stream_responses"))  # выбор переключателя запомнился

    def test_prompts_series_end_to_end_with_check_script(self):
        d = self.tmp / "prompts" / "Раздел" / "Тема"
        d.mkdir(parents=True)
        (d / "П.1.txt").write_text("Город {{city|string|Название}}", encoding="utf-8")
        (d / "П.2.txt").write_text("Столица {{city}}", encoding="utf-8")
        (d / "П.check.py").write_text("def evaluate(a):\n    return 'версий: %d, ответов: %d' % (len({x['version'] for x in a}), len(a))", encoding="utf-8")
        from littleagent.gui.tab_prompts import PromptsTab
        pt = PromptsTab(self.app.nb, self.app.ctx)
        iid = next(i for i, p in pt.nodes.items() if p.name == "П")
        pt.tree.selection_set(iid)
        pt._on_select()
        for v in pt.version_vars.values():
            v.set(True)
        pt.var_widgets["city"]["text"].insert("1.0", "Париж")
        pt.build_previews()
        self.assertEqual(sorted(t.get("1.0", "end") for t in pt.previews.values()), ["Город Париж", "Столица Париж"])
        pt.runs.set(10)
        pt.threads.set(3)
        pt.run_series()
        self.assertTrue(self.pump(lambda: pt.evaluation is not None or "ОШИБКА" in pt.eval_text.get("1.0", "end"), 20))
        self.assertEqual(len(pt.results), 20)
        self.assertEqual(pt.evaluation, "версий: 2, ответов: 20")
        # результаты записываются с версией и номером запуска
        res = next(iter(pt.results.values()))
        self.assertIn("версия", res.label())
        pt.ctx.save_file = lambda *a, **k: str(self.tmp / "out" / "res.csv")
        pt.save()
        self.assertTrue((self.tmp / "out" / "res.csv").read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_prompt_string_variables_are_multiline_and_only_file_path_differ(self):
        d = self.tmp / "prompts" / "Р"
        d.mkdir(parents=True)
        (d / "М.txt").write_text("{{t|string|Строка}}\n{{n|number}}\n{{m|memo}}\n{{f|file|Файл}}\n{{d|path|Папка}}", encoding="utf-8")
        from littleagent.gui.tab_prompts import PromptsTab
        pt = PromptsTab(self.app.nb, self.app.ctx)
        pt.tree.selection_set(next(i for i, p in pt.nodes.items() if p.name == "М"))
        pt._on_select()
        w = pt.var_widgets
        for name in ("t", "n", "m"):  # string, а также бывшие number и memo — многострочный редактор
            self.assertIn("text", w[name])
            self.assertNotIn("path", w[name])
        for name in ("f", "d"):       # file и path — выбор файла / папки
            self.assertIn("path", w[name])
            self.assertNotIn("text", w[name])
        w["t"]["text"].insert("1.0", "первая\nвторая")
        w["n"]["text"].insert("1.0", "3,5")
        src = self.tmp / "in.txt"
        src.write_text("из файла", encoding="utf-8")
        w["f"]["path"].set(str(src))
        w["d"]["path"].set(str(self.tmp))
        w["m"]["text"].insert("1.0", "х")
        self.assertEqual(pt._values(), {"t": "первая\nвторая", "n": "3,5", "m": "х", "f": "из файла", "d": str(self.tmp)})
        pt._build_var_form()  # при перестроении формы введённое не теряется
        self.assertEqual(pt._values()["t"], "первая\nвторая")
        self.assertEqual(pt._values()["d"], str(self.tmp))

    def test_prompt_edit_save_revert_and_confirm(self):
        d = self.tmp / "prompts" / "Р"
        d.mkdir(parents=True)
        f = d / "П.txt"
        f.write_bytes(b"\xef\xbb\xbfone\r\ntwo")
        from littleagent.gui.tab_prompts import PromptsTab
        pt = PromptsTab(self.app.nb, self.app.ctx)
        pt.tree.selection_set(next(i for i, p in pt.nodes.items() if p.name == "П"))
        pt._on_select()
        self.assertEqual(pt.changed_versions(), [])
        self.assertEqual(pt.var_widgets, {})
        edit = pt.editors[None]

        def change(text):
            edit.delete("1.0", "end")
            edit.insert("1.0", text)
            pt._on_modified()

        change("новое {{x}}")
        self.assertEqual(pt.changed_versions(), [None])
        self.assertIn("x", pt.var_widgets)
        with mock.patch("tkinter.messagebox.askyesnocancel", return_value=None):
            self.assertFalse(pt.confirm_discard())  # «Отмена»: правки на месте
        self.assertEqual(pt.changed_versions(), [None])
        pt.revert_prompt()
        self.assertEqual((pt.changed_versions(), pt.var_widgets), ([], {}))
        change("один\nдва")
        with mock.patch("tkinter.messagebox.askyesno", return_value=False):
            pt.save_prompt()
        self.assertIn(b"one", f.read_bytes())
        pt.save_prompt()
        self.assertEqual(f.read_bytes(), b"\xef\xbb\xbf" + "один\r\nдва".encode())
        self.assertEqual(pt.changed_versions(), [])

    def _practicum(self):
        from littleagent.gui.tab_practicum import PracticumTab
        from littleagent.models.base import BaseModel, ChatResult

        class Smart(BaseModel):
            provider_id = "smart"

            def chat(self, system, user, temperature, max_tokens):
                if "яифарголафецнэорткелэ" in user:
                    return ChatResult("x", 1)
                return ChatResult("2" if "колько" in user else "яифарголафецнэорткелэ", 3)
        t = self._register(Smart, "Умная")
        return PracticumTab(self.app.nb, self.app.ctx), t

    def test_practicum_lists_all_tasks_and_runs_an_experiment(self):
        pt, _ = self._practicum()
        ids = [i for i in pt.tree.items if "." in i and not i.startswith(("ch", "ls"))]
        self.assertEqual(len(ids), 23)
        pt.tree.selection_set("2.2.1")
        pt._on_select()
        self.assertEqual(pt.task["id"], "2.2.1")
        pt.runs_var.set("3")
        pt.execute()
        self.assertTrue(self.pump(lambda: pt.run is not None and not pt.bar.running, 10))
        self.assertEqual(len(pt.run.answers), 6)
        self.assertTrue(all(c.passed for a in pt.run.answers for c in a.checks))
        self.assertIn("верно 3 из 3", pt.report_text.get("1.0", "end"))
        self.assertTrue((pt.run_dir / "report.txt").exists() and (pt.run_dir / "answers.csv").exists())
        self.assertEqual(len(pt.res_tree.items), 6)
        self.assertIn("✔", pt.tree.items["2.2.1"]["text"])

    def test_practicum_manual_answers_go_to_report_and_survive_reload(self):
        pt, _ = self._practicum()
        pt.tree.selection_set("2.2.1")
        pt._on_select()
        pt.runs_var.set("1")
        pt.execute()
        self.assertTrue(self.pump(lambda: pt.run is not None and not pt.bar.running, 10))
        pt.tree.selection_set("4.5.1")
        pt._on_select()
        self.assertIn("split", pt.manual_widgets)
        pt.manual_widgets["wizard"][1].insert("1.0", "Выбрал разделитель запятая")
        pt.manual_state["x"] = 1
        pt.tree.selection_set("2.2.1")
        pt._on_select()
        # ручные ответы привязаны к запуску: сохраняем в 2.2.1 (у него есть шаги?) — проверяем явно на задании с шагами
        pt.tree.selection_set("6.4.1")
        pt._on_select()
        pt.runs_var.set("1")
        pt.execute()
        self.assertTrue(self.pump(lambda: pt.run is not None and not pt.bar.running, 10))
        pt.manual_widgets["omitted"][1].insert("1.0", "Причина помогает сохранить важные факты")
        pt.save_manual()
        self.assertIn("Причина помогает сохранить важные факты", pt.report_text.get("1.0", "end"))
        pt.tree.selection_set("2.2.1")
        pt._on_select()
        pt.tree.selection_set("6.4.1")
        pt._on_select()  # загрузка последнего запуска с диска
        self.assertEqual(pt.manual_state.get("omitted"), "Причина помогает сохранить важные факты")

    def test_practicum_vibe_selfcheck(self):
        pt, _ = self._practicum()
        pt.tree.selection_set("9.1.4")
        pt._on_select()
        pt.check_reference()
        self.assertTrue(self.pump(lambda: "ПРОШЛА" in pt.answer_view.get("1.0", "end"), 20), pt.answer_view.get("1.0", "end"))

    def test_bom_tab_default_off_and_manual_check(self):
        bt = self.app.bom_tab
        self.assertFalse(bt.enabled.get())
        folder = self.tmp / "b"
        folder.mkdir()
        (folder / "a.txt").write_bytes("привет".encode())
        bt.lb.insert("end", str(folder))
        bt.check_now()
        self.assertTrue(self.pump(lambda: (folder / "a.txt").read_bytes().startswith(b"\xef\xbb\xbf")))

    def test_encoding_tab_clipboard_and_recode(self):
        from littleagent.gui.tab_text import EncodingTab
        et = EncodingTab(self.app.nb, self.app.ctx)
        orig = "Привет, мир! Это проверка исправления кракозябр из буфера обмена."
        self.app.clipboard_append(orig.encode().decode("cp1251", errors="ignore"))
        et.paste()
        self.assertTrue(et.cands)
        sel = [i for i, c in et.cands.items() if c.text == orig]
        self.assertTrue(sel)
        et.tree.selection_set(sel[0])
        et.show()
        self.assertEqual(et.out.get("1.0", "end"), orig)

    def test_files_tab_assemble_and_disassemble_flow(self):
        from littleagent.gui.tab_text import FilesTab
        src = self.tmp / "src"
        src.mkdir()
        (src / "a.txt").write_bytes(b"one\r\ntwo")
        ft = FilesTab(self.app.nb, self.app.ctx)
        ft.root_var.set(str(src))                                     # исходная папка; список источников пуст — собирается вся папка
        ft.out.set(str(self.tmp / "b" / "bundle.txt"))
        ft.assemble()
        self.assertTrue(self.pump(lambda: (self.tmp / "b" / "bundle.txt").exists()))
        self.pump(lambda: not ft.asm_task.running)
        self.assertIn(b"!!!a.txt!!!", (self.tmp / "b" / "bundle.txt").read_bytes())   # в заголовке относительный путь
        (src / "a.txt").unlink()
        ft.first.set(str(self.tmp / "b" / "bundle.txt"))
        ft.dest.set(str(src))                                         # относительные пути раскладываются внутри выбранной папки
        ft.preview()
        ft.write()
        self.assertEqual((src / "a.txt").read_bytes(), b"one\r\ntwo")

    def test_banner_without_cache_is_hidden_and_click_is_queued(self):
        b = self.app.banner
        self.assertFalse(b._visible)
        from littleagent import ads
        import shutil
        (self.tmp / "cache" / "ads" / "a.png").write_bytes(b"x")
        b.rotator.set_ads([ads.Ad("a.png", "A")])
        b._update_visibility()
        self.assertTrue(b._visible)
        b._clicked()
        self.assertEqual(len(self.svc.clicks.pending()), 1)

    def test_unhandled_exception_shows_dialog_not_crash(self):
        self.stub.Messages.calls.clear()
        self.app.report_callback_exception(ValueError, ValueError("бум"), None)
        self.assertTrue(any(k == "showerror" for k, _ in self.stub.Messages.calls))


if __name__ == "__main__":
    unittest.main()
