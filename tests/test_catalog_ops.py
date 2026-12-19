"""Управление каталогом промптов: создание, переименование и удаление (с копией в deleted_prompts)."""
import unittest
from pathlib import Path
from unittest import mock

from littleagent import prompts
from littleagent.errors import AgentError
from tests.helpers import TmpCase


class NameTests(unittest.TestCase):
    def test_good_names(self):
        for n in ("Курс", "Глава 9", "Сокращатель промптов", "Вспомогательный промпт — объединение", "a.b", "  x  "):
            self.assertEqual(prompts.validate_name(n), n.strip())

    def test_bad_names(self):
        for n in ("", "   ", "a/b", "a\\b", "a:b", "a*b", 'a"b', "a<b", "a|b", "a?b", ".скрытая", "точка.", "CON", "nul.txt",
                  "x" * 81, "a\nb"):
            with self.assertRaises(AgentError, msg=repr(n)):
                prompts.validate_name(n)

    def test_prompt_name_must_not_look_like_version(self):
        with self.assertRaises(AgentError):
            prompts.validate_name("Задача.2", prompt=True)
        self.assertEqual(prompts.validate_name("Задача.2", prompt=False), "Задача.2")  # для папки можно
        self.assertEqual(prompts.validate_name("Задача v2", prompt=True), "Задача v2")


class CatalogOpsCase(TmpCase):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "prompts"
        self.trash = self.tmp / "deleted_prompts"
        self.theme = self.root / "Курс" / "Глава 9"
        self.theme.mkdir(parents=True)
        (self.theme / "Задача.txt").write_text("основная", encoding="utf-8")
        (self.theme / "Задача.1.txt").write_text("первая", encoding="utf-8")
        (self.theme / "Задача.2.txt").write_text("вторая", encoding="utf-8")
        (self.theme / "Задача.check.py").write_text("def evaluate(a): return 'ok'", encoding="utf-8")
        (self.theme / "Другая.txt").write_text("другая", encoding="utf-8")
        (self.theme / "заметки.md").write_text("не промпт", encoding="utf-8")

    def prompt(self, name, folder=None):
        cat = prompts.load_catalog(self.root, show_empty=True)

        def find(f):
            for p in f.prompts:
                if p.name == name and (folder is None or p.folder == folder):
                    return p
            for sub in f.folders:
                r = find(sub)
                if r:
                    return r
        return find(cat)


class FolderTests(CatalogOpsCase):
    def test_create_section_and_theme(self):
        sec = prompts.create_folder(self.root, self.root, "Примеры")
        self.assertEqual(sec, self.root / "Примеры")
        theme = prompts.create_folder(self.root, sec, "Города")
        self.assertTrue(theme.is_dir())
        self.assertEqual(prompts.folder_level(self.root, theme), 2)

    def test_third_level_is_refused(self):
        with self.assertRaises(AgentError):
            prompts.create_folder(self.root, self.theme, "Глубже")
        self.assertFalse((self.theme / "Глубже").exists())

    def test_duplicate_is_refused_ignoring_case(self):
        with self.assertRaises(AgentError):
            prompts.create_folder(self.root, self.root, "курс")

    def test_outside_catalog_is_refused(self):
        with self.assertRaises(AgentError):
            prompts.create_folder(self.root, self.tmp, "Чужая")

    def test_empty_folder_shown_only_on_request(self):
        prompts.create_folder(self.root, self.root, "Новый")
        self.assertEqual([f.name for f in prompts.load_catalog(self.root).folders], ["Курс"])
        self.assertEqual([f.name for f in prompts.load_catalog(self.root, show_empty=True).folders], ["Курс", "Новый"])

    def test_rename_keeps_content(self):
        new = prompts.rename_folder(self.root, self.theme, "Глава 10")
        self.assertEqual(new, self.root / "Курс" / "Глава 10")
        self.assertFalse(self.theme.exists())
        self.assertEqual((new / "Задача.2.txt").read_text(encoding="utf-8"), "вторая")

    def test_rename_section(self):
        new = prompts.rename_folder(self.root, self.root / "Курс", "Учебник")
        self.assertTrue((new / "Глава 9" / "Другая.txt").is_file())

    def test_rename_only_case_and_same_name(self):
        new = prompts.rename_folder(self.root, self.theme, "глава 9")
        self.assertEqual(new.name, "глава 9")
        self.assertEqual(prompts.rename_folder(self.root, new, "глава 9"), new)

    def test_rename_to_existing_is_refused(self):
        prompts.create_folder(self.root, self.root / "Курс", "Глава 8")
        with self.assertRaises(AgentError):
            prompts.rename_folder(self.root, self.theme, "ГЛАВА 8")
        self.assertTrue(self.theme.is_dir())

    def test_catalog_root_cannot_be_renamed_or_deleted(self):
        with self.assertRaises(AgentError):
            prompts.rename_folder(self.root, self.root, "Другой")
        with self.assertRaises(AgentError):
            prompts.delete_folder(self.root, self.root, self.trash)
        self.assertTrue(self.theme.is_dir())

    def test_delete_copies_to_trash_then_removes(self):
        copy = prompts.delete_folder(self.root, self.theme, self.trash)
        self.assertFalse(self.theme.exists())
        self.assertEqual(copy.name, "Глава 9")
        self.assertEqual(copy.parent.name, "Курс")                       # путь внутри каталога сохранён
        self.assertEqual(copy.parent.parent.parent, self.trash)          # deleted_prompts/<время>/Курс/Глава 9
        self.assertEqual((copy / "Задача.1.txt").read_text(encoding="utf-8"), "первая")
        self.assertTrue((copy / "заметки.md").is_file())                 # копируется всё, не только промпты
        self.assertTrue((copy / "Задача.check.py").is_file())

    def test_delete_whole_section(self):
        copy = prompts.delete_folder(self.root, self.root / "Курс", self.trash)
        self.assertFalse((self.root / "Курс").exists())
        self.assertTrue((copy / "Глава 9" / "Другая.txt").is_file())

    def test_two_deletions_in_one_second_do_not_overwrite(self):
        with mock.patch("time.strftime", return_value="2026-12-13_10-00-00"):
            first = prompts.delete_folder(self.root, self.theme, self.trash)
            self.theme.mkdir()
            (self.theme / "Новое.txt").write_text("новое", encoding="utf-8")
            second = prompts.delete_folder(self.root, self.theme, self.trash)
        self.assertNotEqual(first, second)
        self.assertTrue((first / "Другая.txt").is_file())
        self.assertTrue((second / "Новое.txt").is_file())

    def test_failed_copy_leaves_original_untouched(self):
        with mock.patch("shutil.copytree", side_effect=OSError("диск полон")):
            with self.assertRaises(AgentError) as cm:
                prompts.delete_folder(self.root, self.theme, self.trash)
        self.assertIn("не удалена", str(cm.exception))
        self.assertTrue((self.theme / "Задача.txt").is_file())

    def test_failed_removal_reports_where_the_copy_is(self):
        with mock.patch("shutil.rmtree", side_effect=OSError("файл занят")):
            with self.assertRaises(AgentError) as cm:
                prompts.delete_folder(self.root, self.theme, self.trash)
        self.assertIn("Копия сохранена", str(cm.exception))
        self.assertTrue(any(self.trash.rglob("Другая.txt")))

    def test_count_folder(self):
        self.assertEqual(prompts.count_folder(self.root / "Курс"), (2, 6))


class PromptTests(CatalogOpsCase):
    def test_create_prompt_appears_in_catalog(self):
        f = prompts.create_prompt(self.root, self.theme, "Новый промпт", "Текст {{x}}")
        self.assertEqual(f, self.theme / "Новый промпт.txt")
        p = self.prompt("Новый промпт")
        self.assertEqual(p.version_keys(), [None])
        self.assertEqual(p.read(None), "Текст {{x}}")

    def test_create_empty_prompt_in_section(self):
        f = prompts.create_prompt(self.root, self.root / "Курс", "Общий")
        self.assertEqual(f.read_bytes(), b"")
        self.assertIsNotNone(self.prompt("Общий"))

    def test_create_refused_for_catalog_root_duplicates_and_bad_names(self):
        with self.assertRaises(AgentError):
            prompts.create_prompt(self.root, self.root, "В корне")
        with self.assertRaises(AgentError):
            prompts.create_prompt(self.root, self.theme, "задача")       # уже есть (версии, регистр не важен)
        with self.assertRaises(AgentError):
            prompts.create_prompt(self.root, self.theme, "Другая")
        with self.assertRaises(AgentError):
            prompts.create_prompt(self.root, self.theme, "Имя.3")
        with self.assertRaises(AgentError):
            prompts.create_prompt(self.root, self.tmp, "Вне")
        self.assertEqual(sorted(f.name for f in self.theme.glob("*.txt")),
                         ["Другая.txt", "Задача.1.txt", "Задача.2.txt", "Задача.txt"])

    def test_rename_moves_all_versions_and_check_script(self):
        new = prompts.rename_prompt(self.prompt("Задача"), "Решение")
        self.assertEqual(new.name, "Решение")
        self.assertEqual(sorted(f.name for f in self.theme.iterdir()),
                         ["Другая.txt", "Решение.1.txt", "Решение.2.txt", "Решение.check.py", "Решение.txt", "заметки.md"])
        again = self.prompt("Решение")
        self.assertEqual(again.version_keys(), [None, 1, 2])
        self.assertEqual(again.read(2), "вторая")
        self.assertEqual(again.check_script, self.theme / "Решение.check.py")
        self.assertEqual(new.files(), again.files())                    # объект, который вернула функция, уже указывает на новые файлы

    def test_rename_to_existing_is_refused_and_changes_nothing(self):
        before = sorted(f.name for f in self.theme.iterdir())
        with self.assertRaises(AgentError):
            prompts.rename_prompt(self.prompt("Задача"), "другая")
        self.assertEqual(sorted(f.name for f in self.theme.iterdir()), before)

    def test_rename_rolls_back_on_failure(self):
        before = sorted(f.name for f in self.theme.iterdir())
        real = Path.rename
        calls = {"n": 0}

        def flaky(self_, target):
            calls["n"] += 1
            if calls["n"] == 3:
                raise OSError("файл занят")
            return real(self_, target)

        with mock.patch.object(Path, "rename", flaky):
            with self.assertRaises(AgentError):
                prompts.rename_prompt(self.prompt("Задача"), "Решение")
        self.assertEqual(sorted(f.name for f in self.theme.iterdir()), before)

    def test_rename_case_only(self):
        new = prompts.rename_prompt(self.prompt("Другая"), "ДРУГАЯ")
        self.assertEqual(new.name, "ДРУГАЯ")
        self.assertTrue((self.theme / "ДРУГАЯ.txt").is_file())

    def test_name_with_dots_keeps_versions_apart(self):
        with self.assertRaises(AgentError):                             # «Задача v1.5.txt» читалось бы как версия 5 промпта «Задача v1»
            prompts.rename_prompt(self.prompt("Задача"), "Задача v1.5")
        new = prompts.rename_prompt(self.prompt("Задача"), "Задача v1.5 вариант")
        self.assertEqual(self.prompt("Задача v1.5 вариант").version_keys(), [None, 1, 2])
        self.assertEqual(new.files()[0].name, "Задача v1.5 вариант.txt")

    def test_delete_copies_every_version_and_script(self):
        dest = prompts.delete_prompt(self.root, self.prompt("Задача"), self.trash)
        self.assertEqual(sorted(f.name for f in dest.iterdir()),
                         ["Задача.1.txt", "Задача.2.txt", "Задача.check.py", "Задача.txt"])
        self.assertEqual((dest / "Задача.2.txt").read_text(encoding="utf-8"), "вторая")
        self.assertEqual(dest.relative_to(self.trash).parts[1:], ("Курс", "Глава 9"))
        self.assertIsNone(self.prompt("Задача"))
        self.assertIsNotNone(self.prompt("Другая"))                     # соседи и чужие файлы остались
        self.assertTrue((self.theme / "заметки.md").is_file())

    def test_repeated_delete_in_one_second_keeps_both_copies(self):
        with mock.patch("time.strftime", return_value="2026-12-13_10-00-00"):
            first = prompts.delete_prompt(self.root, self.prompt("Другая"), self.trash)
            prompts.create_prompt(self.root, self.theme, "Другая", "новая")
            second = prompts.delete_prompt(self.root, self.prompt("Другая"), self.trash)
        self.assertNotEqual(first, second)
        self.assertEqual((first / "Другая.txt").read_text(encoding="utf-8"), "другая")
        self.assertEqual((second / "Другая.txt").read_text(encoding="utf-8"), "новая")

    def test_failed_copy_keeps_prompt(self):
        with mock.patch("shutil.copy2", side_effect=OSError("диск полон")):
            with self.assertRaises(AgentError):
                prompts.delete_prompt(self.root, self.prompt("Задача"), self.trash)
        self.assertEqual(len(list(self.theme.glob("Задача*"))), 4)


if __name__ == "__main__":
    unittest.main()
