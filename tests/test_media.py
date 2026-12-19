import shutil
import subprocess
import threading
import unittest
import zipfile

from littleagent import convert, tools_dl, transcribe
from littleagent.errors import AgentError, AuthError, CancelledError
from tests.fakeserver import FakeServer
from tests.helpers import TmpCase
from tests.test_ads import PNG

HAS_FFMPEG = shutil.which("ffmpeg") is not None
HAS_PANDOC = shutil.which("pandoc") is not None


def make_media(path, video=False, seconds=4):
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    if video:
        cmd += ["-f", "lavfi", "-i", f"color=c=blue:s=64x64:d={seconds}", "-shortest"]
    subprocess.run(cmd + [str(path)], check=True)


class FakeTranscriber(transcribe.Transcriber):
    def __init__(self, max_bytes=24_000_000):
        self.max_bytes = max_bytes
        self.calls = []

    def transcribe(self, audio_path, language=None, cancel=None):
        self.calls.append((audio_path.name, language))
        return f"текст {len(self.calls)}"


@unittest.skipUnless(HAS_FFMPEG, "нет ffmpeg")
class TranscribePipelineTests(TmpCase):
    def test_audio_file_single_chunk(self):
        src = self.tmp / "a.wav"
        make_media(src)
        t = FakeTranscriber()
        self.assertEqual(transcribe.transcribe_media(src, t, "ru"), "текст 1")
        self.assertEqual(t.calls, [("audio.mp3", "ru")])

    def test_video_is_split_into_chunks_and_joined_in_order(self):
        src = self.tmp / "v.mp4"
        make_media(src, video=True, seconds=6)
        t = FakeTranscriber(max_bytes=8000)  # 8000*0.9/4000 = 1 с на фрагмент
        progress = []
        text = transcribe.transcribe_media(src, t, progress=lambda *a: progress.append(a))
        n = len(t.calls)
        self.assertGreaterEqual(n, 4)
        self.assertEqual([c[0] for c in t.calls], sorted(c[0] for c in t.calls))  # по порядку
        self.assertEqual(text, "\n".join(f"текст {i}" for i in range(1, n + 1)))
        self.assertEqual(progress[-1][:2], (n, n))

    def test_temp_dir_cleaned(self):
        import tempfile, pathlib
        before = set(pathlib.Path(tempfile.gettempdir()).glob("la_audio_*"))
        src = self.tmp / "a.wav"
        make_media(src, seconds=1)
        transcribe.transcribe_media(src, FakeTranscriber())
        self.assertEqual(set(pathlib.Path(tempfile.gettempdir()).glob("la_audio_*")), before)

    def test_cancel(self):
        src = self.tmp / "a.wav"
        make_media(src, seconds=1)
        ev = threading.Event()
        ev.set()
        with self.assertRaises(CancelledError):
            transcribe.transcribe_media(src, FakeTranscriber(), cancel=ev)

    def test_file_without_audio_gives_readable_error(self):
        src = self.tmp / "bad.txt"
        src.write_text("это не медиафайл")
        with self.assertRaises(AgentError):
            transcribe.transcribe_media(src, FakeTranscriber())


class ToolLookupTests(TmpCase):
    def test_missing_tool_offers_download(self):
        with self.assertRaises(tools_dl.ToolMissing) as cm:
            tools_dl.require_tool("нет_такой_утилиты_xyz", self.tmp)
        self.assertEqual(cm.exception.tool, "нет_такой_утилиты_xyz")

    def test_finds_tool_in_tools_dir_including_nested_bin(self):
        (self.tmp / "ffmpeg-7" / "bin").mkdir(parents=True)
        exe = self.tmp / "ffmpeg-7" / "bin" / ("ffmpeg" + tools_dl.EXE)
        exe.write_bytes(b"x")
        self.assertEqual(tools_dl.find_tool("ffmpeg", self.tmp), exe)

    def test_download_and_extract_from_zip(self):
        zp = self.tmp / "src.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("ffmpeg-7.0-essentials/bin/ffmpeg.exe", b"FF")
            z.writestr("ffmpeg-7.0-essentials/bin/ffprobe.exe", b"FP")
            z.writestr("ffmpeg-7.0-essentials/doc/readme.txt", b"no")
        data = zp.read_bytes()
        tools = self.tmp / "tools"
        with FakeServer(lambda m, p, h, b: (200, data)) as srv:
            got = []
            exe = tools_dl.download_tool("ffmpeg", tools, progress=lambda d, t: got.append((d, t)), url=srv.url + "/f.zip")
        self.assertEqual(exe.name, "ffmpeg.exe")
        self.assertEqual(exe.read_bytes(), b"FF")
        self.assertTrue((tools / "ffprobe.exe").exists())
        self.assertFalse((tools / "readme.txt").exists())
        self.assertFalse(list(tools.glob("*.zip")))  # архив удалён
        self.assertTrue(got and got[-1][0] == len(data))


class WhisperTests(TmpCase):
    def test_multipart_request_and_text(self):
        audio = self.tmp / "a.mp3"
        audio.write_bytes(b"ID3fake-audio")
        with FakeServer(lambda m, p, h, b: (200, {"text": " Привет, мир "})) as srv:
            w = transcribe.ProxyApiWhisper("KEY123456", base_url=srv.url + "/v1")
            self.assertEqual(w.transcribe(audio, "ru"), "Привет, мир")
        method, path, headers, body = srv.requests[0]
        self.assertEqual(path, "/v1/audio/transcriptions")
        self.assertEqual(headers["Authorization"], "Bearer KEY123456")
        self.assertTrue(headers["Content-Type"].startswith("multipart/form-data; boundary="))
        self.assertIn(b'name="model"\r\n\r\nopenai/gpt-4o-mini-transcribe', body)
        self.assertIn(b'name="language"\r\n\r\nru', body)
        self.assertIn(b'filename="a.mp3"', body)
        self.assertIn(b"ID3fake-audio", body)

    def test_bad_key(self):
        audio = self.tmp / "a.mp3"
        audio.write_bytes(b"x")
        with FakeServer(lambda m, p, h, b: (401, {"error": {"message": "bad key"}})) as srv:
            with self.assertRaises(AuthError):
                transcribe.ProxyApiWhisper("K", base_url=srv.url).transcribe(audio)


@unittest.skipUnless(HAS_PANDOC, "нет pandoc")
class ConvertTests(TmpCase):
    MD = ("# Заголовок\n\nФормула в тексте $E=mc^2$ и отдельная:\n\n$$\\int_0^1 x^2\\,dx=\\frac13$$\n\n"
          "| а | б |\n|---|---|\n| 1 | 2 |\n\n![картинка](pic.png)\n")

    def test_formulas_tables_images(self):
        (self.tmp / "pic.png").write_bytes(PNG)
        md = self.tmp / "doc.md"
        md.write_text(self.MD, encoding="utf-8")
        out = convert.md_to_docx(md)
        self.assertEqual(out, self.tmp / "doc.docx")
        with zipfile.ZipFile(out) as z:
            xml = z.read("word/document.xml").decode("utf-8")
            names = z.namelist()
        self.assertIn("<m:oMath", xml)       # настоящие формулы Word
        self.assertIn("<m:oMathPara", xml)   # отдельная формула
        self.assertIn("<w:tbl>", xml)
        self.assertTrue(any(n.startswith("word/media/") for n in names))
        self.assertIn("Заголовок", xml)

    def test_missing_input(self):
        with self.assertRaises(AgentError):
            convert.md_to_docx(self.tmp / "нет.md")

    def test_pdf_without_word_or_libreoffice_gives_readable_message(self):
        from unittest import mock
        docx = self.tmp / "d.docx"
        docx.write_bytes(b"x")
        with mock.patch.object(convert, "has_word", return_value=False), \
                mock.patch.object(convert, "find_libreoffice", return_value=None):
            with self.assertRaises(AgentError) as cm:
                convert.docx_to_pdf(docx)
        self.assertIn("Word или LibreOffice", str(cm.exception))

    @unittest.skipUnless(convert.find_libreoffice(), "нет LibreOffice")
    def test_md_to_pdf_via_libreoffice(self):
        md = self.tmp / "doc.md"
        md.write_text("# Привет\n\nТекст и формула $a^2+b^2=c^2$.\n", encoding="utf-8")
        out = convert.md_to_pdf(md, self.tmp / "out.pdf")
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
