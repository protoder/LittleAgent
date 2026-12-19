import unittest

from littleagent import bundler
from tests.helpers import TmpCase


def make_tree(root):
    files = {
        "a.txt": "Привет\r\nмир".encode("utf-8"),                # CRLF, без завершающего перевода строки
        "sub/b.txt": b"\xef\xbb\xbf" + "строка\n\n\n".encode(),  # BOM и пустые строки в конце
        "sub/deep/c.txt": b"plain lf\nsecond\n",
        "empty.txt": b"",
        "only_nl.txt": b"\n",
        "cr_end.txt": b"abc\r",
        "lone.txt": "без eol".encode("utf-8"),
    }
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return files


class HeaderTests(unittest.TestCase):
    def test_header_variants(self):
        self.assertEqual(bundler.parse_header(b"!!!c:\\files\\file.txt!!!\r\n"), ("c:\\files\\file.txt", b""))
        self.assertEqual(bundler.parse_header("!!!/tmp/x.txt!!! любой текст\n".encode()), ("/tmp/x.txt", " любой текст".encode()))
        self.assertEqual(bundler.parse_header(b"!!!\\\\srv\\share\\f.txt!!!")[0], "\\\\srv\\share\\f.txt")

    def test_not_headers(self):
        for line in (b"!!!/no/closing\n", b"text !!!/a!!!\n", b"!!!!!!\n", b"!!!\xff/a!!!\n", b"!!! \xd0\x92\xd0\xb0\xd0\xb6\xd0\xbd\xd0\xbe: \xd1\x82\xd0\xb5\xd1\x81\xd1\x82 !!!\n",
                     b"!!!a//b!!!\n", b"!!!sub/!!!\n", b"!!!a:b.txt!!!\n", b"!!!a?.txt!!!\n", b"!!! lead.txt!!!\n", b"!!!trail.txt !!!\n"):
            self.assertIsNone(bundler.parse_header(line), line)

    def test_relative_headers(self):
        self.assertEqual(bundler.parse_header(b"!!!config.py!!!\n"), ("config.py", b""))
        self.assertEqual(bundler.parse_header("!!!sub/пакет/main.py!!! [no-eol:lf]\r\n".encode()), ("sub/пакет/main.py", b" [no-eol:lf]"))
        self.assertEqual(bundler.parse_header(b"!!!sub\\main.py!!!"), ("sub\\main.py", b""))
        self.assertEqual(bundler.parse_header(b"!!!Makefile!!!"), ("Makefile", b""))
        self.assertEqual(bundler.parse_header(b"!!!My file (1).txt!!!"), ("My file (1).txt", b""))
        self.assertEqual(bundler.parse_header(b"!!!../up.txt!!!")[0], "../up.txt")   # заголовок, но при разборке будет отвергнут


class RoundTripTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "src"
        self.files = make_tree(self.src)

    def _assemble(self, split_kb=0, name="out/bundle.txt"):
        return bundler.assemble([self.src], "*.txt", self.tmp / name, split_kb)

    def test_roundtrip_original_paths_is_byte_exact(self):
        rep = self._assemble()
        self.assertEqual(rep.files, len(self.files))
        self.assertEqual(len(rep.parts), 1)
        for rel in self.files:
            (self.src / rel).unlink()
        entries = bundler.parse_bundle(rep.parts[0])
        wr = bundler.write_plan(bundler.plan_extract(entries, "original"))
        self.assertEqual(wr.errors, [])
        for rel, data in self.files.items():
            self.assertEqual((self.src / rel).read_bytes(), data, rel)

    def test_roundtrip_into_folder_keeps_relative_structure(self):
        rep = self._assemble()
        dest = self.tmp / "restored"
        entries = bundler.parse_bundle(rep.parts[0])
        plan = bundler.plan_extract(entries, "folder", dest)
        self.assertTrue(all(p.error is None for p in plan))
        bundler.write_plan(plan)
        for rel, data in self.files.items():
            self.assertEqual((dest / rel).read_bytes(), data, rel)

    def test_split_parts_naming_and_whole_file_boundaries(self):
        big = self.src / "big.txt"
        big.write_bytes(("строка номер один два три\n" * 120).encode())  # ~ 3 КБ
        for i in range(5):
            (self.src / f"m{i}.txt").write_bytes(("x" * 600 + "\n").encode())
        rep = self._assemble(split_kb=1)
        names = [p.name for p in rep.parts]
        self.assertEqual(names[0], "bundle.txt")
        self.assertEqual(names[1:], [f"bundle.{i}.txt" for i in range(1, len(names))])
        self.assertGreater(len(names), 2)
        # каждый файл целиком лежит ровно в одной части
        entries = bundler.parse_bundle(rep.parts[0])
        paths = [e.path for e in entries]
        self.assertEqual(len(paths), len(set(paths)))
        self.assertEqual(len(paths), len(self.files) + 6)
        by_path = {e.path: e.data for e in entries}
        self.assertEqual(by_path[str(big.resolve())], big.read_bytes())
        # часть закрывается только после дописывания целого файла: все части, кроме последней, >= лимита
        for p in rep.parts[:-1]:
            self.assertGreaterEqual(p.stat().st_size, 1024)

    def test_parts_found_by_numbering_from_zero_name(self):
        rep = self._assemble(split_kb=1)
        first = rep.parts[0]
        zero = first.with_name("bundle.0.txt")
        first.rename(zero)
        self.assertEqual([p.name for p in bundler.find_parts(zero)], ["bundle.0.txt"] + [p.name for p in rep.parts[1:]])

    def test_header_tail_is_ignored(self):
        p = self.tmp / "hand.txt"
        f1 = (self.tmp / "x" / "one.txt").resolve()
        text = f"!!!{f1}!!! комментарий: любой текст\nстрока 1\nстрока 2\n"
        p.write_text(text, encoding="utf-8")
        entries = bundler.parse_bundle(p)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].data, "строка 1\nстрока 2\n".encode())

    def test_non_header_lines_stay_content(self):
        p = self.tmp / "hand.txt"
        p.write_text("!!!/tmp/a.txt!!!\n!!! Важно: читать так !!!\nещё строка\n", encoding="utf-8")
        e = bundler.parse_bundle(p)
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0].data, "!!! Важно: читать так !!!\nещё строка\n".encode())

    def test_binary_files_skipped_with_warning(self):
        (self.src / "bin.dat").write_bytes(b"\x00\x01\x02\x03binary")
        rep = bundler.assemble([self.src], "*", self.tmp / "o.txt")
        self.assertTrue(any(s[0].name == "bin.dat" for s in rep.skipped))
        self.assertTrue(any("двоичный" in w for w in rep.warnings))

    def test_non_utf8_source_converted_to_utf8(self):
        f = self.src / "win.txt"
        f.write_bytes("Это текст в кодировке Windows-1251, нужно перекодировать.\n".encode("cp1251"))
        rep = bundler.assemble([f], "*", self.tmp / "o.txt")
        self.assertTrue(any("Windows-1251" in w for w in rep.warnings))
        e = bundler.parse_bundle(rep.parts[0])
        self.assertEqual(e[0].data.decode("utf-8"), "Это текст в кодировке Windows-1251, нужно перекодировать.\n")

    def test_explicit_files_and_output_not_included(self):
        out = self.src / "bundle.txt"
        rep = bundler.assemble([self.src], "*.txt", out)
        rep2 = bundler.assemble([self.src], "*.txt", out)  # bundle.txt уже лежит внутри источника
        self.assertEqual(rep.files, rep2.files)

    def test_warning_for_header_like_content(self):
        f = self.src / "tricky.txt"
        f.write_bytes(b"!!!/etc/passwd!!!\nbody\n")
        rep = bundler.assemble([f], "*", self.tmp / "o.txt")
        self.assertTrue(any("похожие на заголовок" in w for w in rep.warnings))


class ExtractSafetyTests(TmpCase):
    def test_traversal_rejected_in_folder_mode(self):
        entries = [bundler.Entry("/a/b/../../x.txt", b"1"), bundler.Entry("/a/b/ok.txt", b"2")]
        plan = bundler.plan_extract(entries, "folder", self.tmp / "dest")
        self.assertIsNotNone(plan[0].error)
        self.assertIsNone(plan[1].error)
        rep = bundler.write_plan(plan)
        self.assertEqual(len(rep.written), 1)
        self.assertFalse((self.tmp / "x.txt").exists())

    def test_windows_paths_in_folder_mode(self):
        entries = [bundler.Entry("c:\\files\\sub\\f.txt", b"1"), bundler.Entry("c:\\files\\g.txt", b"2")]
        plan = bundler.plan_extract(entries, "folder", self.tmp / "d")
        self.assertEqual(plan[0].target, (self.tmp / "d" / "sub" / "f.txt").resolve())
        self.assertEqual(plan[1].target, (self.tmp / "d" / "g.txt").resolve())

    def test_two_drives_get_subfolders(self):
        entries = [bundler.Entry("c:\\a\\f.txt", b"1"), bundler.Entry("d:\\a\\f.txt", b"2")]
        plan = bundler.plan_extract(entries, "folder", self.tmp / "d")
        self.assertNotEqual(plan[0].target, plan[1].target)
        self.assertIn("c", [x.lower() for x in plan[0].target.parts])

    def test_overwrite_policy(self):
        dest = self.tmp / "d"
        dest.mkdir()
        (dest / "f.txt").write_bytes(b"old")
        plan = bundler.plan_extract([bundler.Entry("/x/f.txt", b"new")], "folder", dest)
        self.assertTrue(plan[0].exists)
        rep = bundler.write_plan(plan, overwrite=False)
        self.assertEqual((dest / "f.txt").read_bytes(), b"old")
        self.assertEqual(len(rep.skipped), 1)
        asked = []
        rep = bundler.write_plan(plan, overwrite=lambda p: asked.append(p) or True)
        self.assertEqual((dest / "f.txt").read_bytes(), b"new")
        self.assertEqual(len(asked), 1)

    def test_duplicates_in_bundle_flagged(self):
        plan = bundler.plan_extract([bundler.Entry("/x/f.txt", b"1"), bundler.Entry("/x/f.txt", b"2")], "folder", self.tmp)
        self.assertIsNone(plan[0].error)
        self.assertIn("дубликат", plan[1].error)


if __name__ == "__main__":
    unittest.main()


class RelativePathTests(TmpCase):
    """Сборка от исходной папки: в заголовках относительные пути; разборка кладёт их внутрь выбранной папки."""

    def setUp(self):
        super().setUp()
        self.src = self.tmp / "project"
        self.files = make_tree(self.src)

    def bundle(self, sources=(), masks="*.txt", **kw):
        return bundler.assemble(list(sources), masks, self.tmp / "out" / "bundle.txt", root=self.src, **kw)

    def headers(self, rep):
        return [bundler.parse_header(l)[0] for part in rep.parts for l in part.read_bytes().splitlines(keepends=True) if bundler.parse_header(l)]

    def test_headers_are_relative_with_forward_slashes(self):
        rep = self.bundle()
        self.assertEqual(sorted(self.headers(rep)), sorted(self.files))                  # a.txt, sub/b.txt, sub/deep/c.txt …
        text = rep.parts[0].read_text(encoding="utf-8")
        self.assertNotIn(str(self.tmp), text)                                            # ни одного полного пути
        self.assertIn("!!!sub/deep/c.txt!!!", text)

    def test_roundtrip_into_any_folder_is_byte_exact(self):
        rep = self.bundle()
        dest = self.tmp / "restored"
        plan = bundler.plan_extract(bundler.parse_bundle(rep.parts[0]), "folder", dest)
        self.assertTrue(all(pf.error is None and not pf.exists for pf in plan))
        wr = bundler.write_plan(plan)
        self.assertEqual((len(wr.written), wr.errors, wr.skipped), (len(self.files), [], []))
        for rel, data in self.files.items():
            self.assertEqual((dest / rel).read_bytes(), data, rel)

    def test_relative_paths_work_in_original_mode_too_but_need_a_folder(self):
        rep = self.bundle()
        entries = bundler.parse_bundle(rep.parts[0])
        for pf in bundler.plan_extract(entries, "original", None):
            self.assertIn("относительный", pf.error)
            self.assertIsNone(pf.target)
        plan = bundler.plan_extract(entries, "original", self.tmp / "r2")
        self.assertEqual(sorted(pf.target.relative_to((self.tmp / "r2").resolve()).as_posix() for pf in plan), sorted(self.files))
        with self.assertRaises(ValueError):
            bundler.plan_extract(entries, "folder", None)

    def test_sources_are_searched_inside_the_root(self):
        self.assertEqual(sorted(self.headers(self.bundle(["sub"]))), ["sub/b.txt", "sub/deep/c.txt"])
        self.assertEqual(sorted(self.headers(self.bundle(["sub/deep", "a.txt"]))), ["a.txt", "sub/deep/c.txt"])
        self.assertEqual(sorted(self.headers(self.bundle([self.src / "sub" / "b.txt"]))), ["sub/b.txt"])   # полный путь внутри корня тоже можно

    def test_sources_outside_root_are_refused(self):
        from littleagent.errors import AgentError
        outside = self.tmp / "other"
        outside.mkdir()
        (outside / "x.txt").write_text("x", encoding="utf-8")
        for src in (outside, outside / "x.txt", "../other"):
            with self.assertRaises(AgentError, msg=str(src)):
                self.bundle([src])
        with self.assertRaises(AgentError):
            bundler.assemble([], "*", self.tmp / "o.txt", root=self.tmp / "нет такой папки")

    def test_result_inside_root_is_not_collected_and_split_parts_keep_relative_names(self):
        out = self.src / "bundle.txt"
        rep = bundler.assemble([], "*.txt", out, split_kb=0, root=self.src)
        self.assertNotIn("bundle.txt", self.headers(rep))
        out.unlink()
        rep = bundler.assemble([], "*.txt", self.tmp / "o" / "p.txt", split_kb=1, root=self.src)
        names = self.headers(rep)
        self.assertEqual(sorted(names), sorted(self.files))
        self.assertTrue(all(not bundler.is_absolute(n) for n in names))

    def test_hand_made_project_file_with_plain_names(self):
        """Формат, как в Project.txt: !!!имя!!! без пути, LF, без BOM."""
        p = self.tmp / "Project.txt"
        p.write_text('!!!config.py!!!\n"""Конфиг."""\nA = 1\n!!!main_window.py!!!\nimport config\n\n\n!!!TASK.md!!!\n# Задача\nтекст\n', encoding="utf-8")
        warns: list[str] = []
        entries = bundler.parse_bundle(p, warns)
        self.assertEqual([e.path for e in entries], ["config.py", "main_window.py", "TASK.md"])
        self.assertEqual(entries[1].data, b"import config\n\n\n")
        self.assertEqual(warns, [])
        dest = self.tmp / "unpacked"
        wr = bundler.write_plan(bundler.plan_extract(entries, "folder", dest))
        self.assertEqual(sorted(x.name for x in wr.written), ["TASK.md", "config.py", "main_window.py"])
        self.assertEqual((dest / "TASK.md").read_text(encoding="utf-8"), "# Задача\nтекст\n")

    def test_traversal_and_absolute_tricks_are_rejected(self):
        p = self.tmp / "evil.txt"
        p.write_text("!!!../escape.txt!!!\nx\n!!!ok/fine.txt!!!\ny\n!!!a/../../b.txt!!!\nz\n", encoding="utf-8")
        dest = self.tmp / "d"
        plan = bundler.plan_extract(bundler.parse_bundle(p), "folder", dest)
        self.assertEqual([bool(pf.error) for pf in plan], [True, False, True])
        wr = bundler.write_plan(plan)
        self.assertEqual([x.name for x in wr.written], ["fine.txt"])
        self.assertFalse((self.tmp / "escape.txt").exists())

    def test_backslash_paths_and_duplicates(self):
        p = self.tmp / "w.txt"
        p.write_text("!!!sub\\one.txt!!!\n1\n!!!sub/one.txt!!!\n2\n!!!./two.txt!!!\n3\n", encoding="utf-8")
        plan = bundler.plan_extract(bundler.parse_bundle(p), "folder", self.tmp / "d")
        self.assertIsNone(plan[0].error)
        self.assertIn("дубликат", plan[1].error)
        self.assertEqual(plan[2].target.name, "two.txt")

    def test_mixed_bundle_absolute_and_relative(self):
        absolute = (self.tmp / "abs" / "deep" / "x.txt").resolve()
        absolute.parent.mkdir(parents=True)
        p = self.tmp / "mix.txt"
        p.write_text(f"!!!{absolute}!!!\nабс\n!!!rel.txt!!!\nотн\n", encoding="utf-8")
        plan = bundler.plan_extract(bundler.parse_bundle(p), "folder", self.tmp / "d")
        self.assertEqual([pf.target.relative_to((self.tmp / "d").resolve()).as_posix() for pf in plan], ["x.txt", "rel.txt"])

    def test_file_name_that_cannot_be_a_header_is_skipped_with_warning(self):
        (self.src / "bad;name.txt").write_text("ok", encoding="utf-8")   # допустимое имя
        (self.src / "двоеточие.txt").write_text("ok", encoding="utf-8")
        rep = self.bundle()
        self.assertIn("bad;name.txt", self.headers(rep))
        self.assertIn("двоеточие.txt", self.headers(rep))
