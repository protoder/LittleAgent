import sys
import unittest
from unittest import mock

from littleagent import prompts, pyrunner
from littleagent.errors import AgentError
from tests.helpers import TmpCase


class VariableTests(unittest.TestCase):
    def test_parse_types_and_descriptions(self):
        vs = prompts.parse_variables("{{city|string|Название города}} {{f|file|Файл}} {{d|path|Папка}} {{plain}}")
        self.assertEqual([(v.name, v.type) for v in vs], [("city", "string"), ("f", "file"), ("d", "path"), ("plain", "string")])
        self.assertEqual(vs[0].description, "Название города")
        self.assertEqual(vs[0].caption, "city — Название города")

    def test_only_string_file_path_types_all_others_are_strings(self):
        vs = prompts.parse_variables("{{a|number}} {{b|memo}} {{c|file_or_string}} {{d|nonsense|d}} {{e|FILE}}")
        self.assertEqual([(v.name, v.type) for v in vs],
                         [("a", "string"), ("b", "string"), ("c", "string"), ("d", "string"), ("e", "file")])

    def test_repeated_variable_listed_once_and_replaced_everywhere(self):
        text = "{{a|string|Первая}} и снова {{a}}"
        self.assertEqual(len(prompts.parse_variables(text)), 1)
        self.assertEqual(prompts.render(text, {"a": "X"}), "X и снова X")

    def test_description_may_contain_pipe(self):
        self.assertEqual(prompts.parse_variables("{{t|string|a | b}}")[0].description, "a | b")

    def test_render_missing_value(self):
        self.assertEqual(prompts.render("a{{x}}b", {}), "ab")
        with self.assertRaises(AgentError):
            prompts.render("a{{x}}b", {}, strict=True)

    def test_string_keeps_multiline_text_as_is(self):
        v = prompts.Variable("t", "string")
        self.assertEqual(prompts.resolve_value(v, " а\nб \n"), " а\nб \n")


class ResolveFileTests(TmpCase):
    def test_file_and_path(self):
        f = self.tmp / "d.txt"
        f.write_bytes("Содержимое файла".encode("cp1251"))
        self.assertEqual(prompts.resolve_value(prompts.Variable("f", "file"), str(f)), "Содержимое файла")
        with self.assertRaises(AgentError):
            prompts.resolve_value(prompts.Variable("f", "file"), str(self.tmp / "нет.txt"))
        d = prompts.Variable("d", "path")
        self.assertEqual(prompts.resolve_value(d, f' "{self.tmp}" '), str(self.tmp))  # пробелы и кавычки убираются
        for bad in ("", str(f), str(self.tmp / "нет")):  # пусто, файл вместо папки, несуществующая папка
            with self.assertRaises(AgentError):
                prompts.resolve_value(d, bad)


class CatalogTests(TmpCase):
    def make(self):
        d = self.tmp / "Раздел" / "Тема"
        d.mkdir(parents=True)
        (d / "Задача.1.txt").write_text("v1 {{a}}", encoding="utf-8")
        (d / "Задача.2.txt").write_text("v2", encoding="utf-8")
        (d / "Задача.check.py").write_text("def evaluate(a): return 'ok'", encoding="utf-8")
        (d / "Одна.txt").write_text("single", encoding="utf-8")
        (self.tmp / "Раздел" / "Пустая").mkdir()
        (self.tmp / "Раздел" / "Тема" / "заметки.md").write_text("не промпт", encoding="utf-8")
        return d

    def test_tree_versions_and_check_script(self):
        d = self.make()
        root = prompts.load_catalog(self.tmp)
        section = root.folders[0]
        self.assertEqual(section.name, "Раздел")
        self.assertEqual([f.name for f in section.folders], ["Тема"])  # пустые папки скрыты
        topic = section.folders[0]
        by = {p.name: p for p in topic.prompts}
        self.assertEqual(set(by), {"Задача", "Одна"})
        self.assertEqual(by["Задача"].version_keys(), [1, 2])
        self.assertEqual(by["Задача"].check_script, d / "Задача.check.py")
        self.assertIsNone(by["Одна"].check_script)
        self.assertEqual(by["Одна"].version_keys(), [None])
        self.assertEqual(by["Задача"].read(1), "v1 {{a}}")

    def test_utf8_bom_prompt_is_read_cleanly(self):
        (self.tmp / "p.txt").write_bytes(b"\xef\xbb\xbf" + "текст".encode())
        p = prompts.load_catalog(self.tmp).prompts[0]
        self.assertEqual(p.read(None), "текст")


CHECK = """
def evaluate(answers):
    print("отладочный вывод")
    return "Всего ответов: %d; версии: %s" % (len(answers), sorted({a['version'] for a in answers}))
"""


class CheckScriptTests(TmpCase):
    def script(self, body):
        p = self.tmp / "T.check.py"
        p.write_text(body, encoding="utf-8")
        return p

    def test_evaluate_gets_answers_and_returns_text(self):
        res = prompts.run_check(self.script(CHECK), [{"version": 1, "index": 1, "text": "а"},
                                                      {"version": 2, "index": 1, "text": "б"}])
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.text, "Всего ответов: 2; версии: [1, 2]")
        self.assertIn("отладочный вывод", res.log)

    def test_script_error_is_reported(self):
        res = prompts.run_check(self.script("def evaluate(a):\n    raise ValueError('сломано')"), [])
        self.assertFalse(res.ok)
        self.assertIn("сломано", res.error)

    def test_missing_function(self):
        res = prompts.run_check(self.script("x = 1"), [])
        self.assertFalse(res.ok)
        self.assertIn("evaluate", res.error)

    def test_timeout(self):
        res = prompts.run_check(self.script("import time\ndef evaluate(a):\n    time.sleep(30)"), [], timeout=1)
        self.assertFalse(res.ok)
        self.assertIn("остановлен", res.error)

    def test_no_python_gives_readable_error(self):
        with mock.patch.object(pyrunner, "find_python", return_value=None):
            res = prompts.run_check(self.script(CHECK), [])
        self.assertFalse(res.ok)
        self.assertIn("Python", res.error)


if __name__ == "__main__":
    unittest.main()
