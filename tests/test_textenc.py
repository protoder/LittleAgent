import unittest

from littleagent import textenc

TEXT = ("Русский язык — один из восточнославянских языков. Он используется в быту, науке и литературе; "
        "в этом абзаце есть заглавные Буквы, цифры 12345 и знаки препинания: «кавычки», тире — и многоточие…")
# для KOI8-R и CP866 — без символов, которых нет в этих кодировках («», —, …)
PLAIN = ("Русский язык - один из восточнославянских языков. Он используется в быту, науке и литературе; "
         "в этом абзаце есть заглавные Буквы, цифры 12345 и знаки препинания: \"кавычки\", тире - и точки...")
SHORT = "Привет, мир! Это проверка кодировки."


class DetectTests(unittest.TestCase):
    def check(self, data, expected, text=TEXT):
        cands = textenc.detect_candidates(data)
        self.assertEqual(cands[0].encoding, expected, [(c.encoding, round(c.score, 2)) for c in cands])
        self.assertEqual(textenc.decode_bytes(data, cands[0].encoding), text)
        self.assertAlmostEqual(sum(c.probability for c in cands), 1.0, places=6)

    def test_utf8(self):
        self.check(TEXT.encode("utf-8"), "utf-8")

    def test_utf8_bom(self):
        self.check(b"\xef\xbb\xbf" + TEXT.encode("utf-8"), "utf-8-sig")

    def test_cp1251(self):
        self.check(TEXT.encode("cp1251"), "cp1251")

    def test_koi8r(self):
        self.check(PLAIN.encode("koi8-r"), "koi8-r", PLAIN)

    def test_cp866(self):
        self.check(PLAIN.encode("cp866"), "cp866", PLAIN)

    def test_utf16_bom(self):
        self.check(TEXT.encode("utf-16"), "utf-16")

    def test_utf16_no_bom(self):
        self.check(TEXT.encode("utf-16-le"), "utf-16-le")
        self.check(TEXT.encode("utf-16-be"), "utf-16-be")

    def test_maccyrillic_is_offered(self):
        data = TEXT.encode("mac_cyrillic")
        encs = [c.encoding for c in textenc.detect_candidates(data)]
        self.assertIn("mac_cyrillic", encs)

    def test_short_texts(self):
        for enc in ("utf-8", "cp1251", "koi8-r", "cp866"):
            with self.subTest(enc=enc):
                self.assertEqual(textenc.detect_best(SHORT.encode(enc)).encoding, enc)

    def test_ascii_is_utf8(self):
        c = textenc.detect_candidates(b"just ascii, 123")
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0].encoding, "utf-8")

    def test_preview_present(self):
        c = textenc.detect_candidates(TEXT.encode("cp1251"))
        self.assertTrue(all(x.preview for x in c))
        self.assertTrue(c[0].preview.startswith("Русский язык"))

    def test_encode_text_error_is_readable(self):
        with self.assertRaises(ValueError) as cm:
            textenc.encode_text("日本", "cp1251")
        self.assertIn("Windows-1251", str(cm.exception))
        self.assertEqual(textenc.encode_text("а", "utf-8-sig"), b"\xef\xbb\xbf\xd0\xb0")

    def test_binary(self):
        self.assertTrue(textenc.looks_binary(b"\x00\x01\x02binary\x00"))
        self.assertFalse(textenc.looks_binary(TEXT.encode("cp1251")))
        self.assertFalse(textenc.looks_binary(TEXT.encode("utf-16")))


if __name__ == "__main__":
    unittest.main()
