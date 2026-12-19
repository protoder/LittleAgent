"""Цикл вайбкодинга (глава 8 курса): модель пишет программу -> запуск -> автоматическая проверка -> ошибка возвращается модели.

API модели не хранит диалог, поэтому каждая попытка — «новый чат» с кратким описанием задачи, текущим кодом и
полным сообщением об ошибке (именно так курс рекомендует действовать после трёх неудачных попыток подряд).
"""
from __future__ import annotations

import os
import re
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import pyrunner, textenc
from ..errors import AgentError, CancelledError
from . import text_tools as tt

VIBE_SYSTEM = (
    "Ты — старший Python-инженер, который помогает человеку без опыта программирования. Правила: сначала самая простая работающая "
    "версия; код понятный, с короткими комментариями на русском; никаких input() и интерактивных вопросов; ошибки обрабатывай и "
    "объясняй простым языком, возвращая ненулевой код; не вставляй в код пароли и ключи; не добавляй функций, которых не просили. "
    "Верни ТОЛЬКО программу целиком одним блоком ```python и после блока — не более трёх предложений пояснения."
)


@dataclass
class Attempt:
    n: int
    code: str
    ok: bool
    message: str
    log: str = ""
    dir: Path | None = None


@dataclass
class VibeResult:
    ok: bool
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def final(self) -> Attempt | None:
        return self.attempts[-1] if self.attempts else None


def extract_code(text: str) -> str:
    m = re.search(r"```(?:python|py)\s*\n(.*?)```", text, re.S | re.I)
    if m:
        return m.group(1).strip() + "\n"
    blk = tt.extract_code_block(text)
    return (blk if blk is not None else text).strip() + "\n"


def build_message(spec: dict, prev: Attempt | None) -> str:
    base = spec["task_text"] + "\n\n" + spec["contract"]
    if prev is None:
        return base + "\n\nВерни программу целиком одним блоком ```python."
    return (base + f"\n\nТекущий код:\n```python\n{prev.code}```\n\nРезультат автоматической проверки (сообщение целиком):\n```\n"
            f"{prev.message}\n{prev.log[-3000:]}\n```\nИсправь программу и верни её целиком одним блоком ```python.")


# ------------------------------------------------------------------ тестовые данные
def write_minimal_docx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f"<w:body>{body}</w:body></w:document>")


def _norm(s: str) -> str:
    return " ".join(s.split())


# ------------------------------------------------------------------ проверки результата
Verifier = Callable[[Path, Path, list[str], dict, "threading.Event | None"], tuple]


def _run(py, args, cwd, env, stop, timeout=120):
    lines: list[str] = []
    rc = pyrunner.run_streaming(py + args, cwd, lines.append, stop, extra_env=env, timeout=timeout)
    return rc, "\n".join(lines)


def verify_merge_texts(workdir: Path, script: Path, py: list[str], env: dict, stop) -> tuple[bool, str, str]:
    data = workdir / "data"
    data.mkdir(exist_ok=True)
    (data / "a_first.txt").write_text("Первый файл.\nВторая строка.", encoding="utf-8")
    write_minimal_docx(data / "b_second.docx", ["Документ Word.", "Второй абзац."])
    (data / "c_third.txt").write_bytes("Третий файл в кодировке Windows-1251.".encode("cp1251"))
    (data / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    rc, log = _run(py, [str(script), str(data)], workdir, env, stop, 60)
    if rc == -2:
        return False, "Программа не завершилась за 60 секунд.", log
    if rc != 0:
        return False, f"Программа завершилась с ошибкой (код {rc}).", log
    out = data / "merged.txt"
    if not out.exists():
        return False, "Файл merged.txt не создан в папке с исходными файлами.", log
    text = out.read_bytes().decode("utf-8-sig", errors="replace")
    segs, cur = [], []
    for line in text.splitlines():
        if line.strip() == "***":
            segs.append(_norm(" ".join(cur)))
            cur = []
        else:
            cur.append(line)
    segs.append(_norm(" ".join(cur)))
    segs = [s for s in segs if s]
    expected = ["Первый файл. Вторая строка.", "Документ Word. Второй абзац.", "Третий файл в кодировке Windows-1251."]
    if segs == expected:
        return True, "Все три файла объединены верно (txt в UTF-8, docx, txt в Windows-1251), разделитель *** на месте.", log
    return False, f"Результат не совпал. Ожидалось {expected}, получено {segs}. Проверьте разделитель *** между файлами, кодировку Windows-1251 и чтение docx.", log


def _tool_dir(env: dict) -> list[str]:
    return [d for d in env.get("PATH", "").split(os.pathsep) if d]


def _probe_duration(ffprobe: str, path: Path, env) -> float:
    import subprocess
    r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, env={**os.environ, **env}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return float(r.stdout.strip())


def verify_cut_pauses(workdir: Path, script: Path, py: list[str], env: dict, stop) -> tuple[bool, str, str]:
    import subprocess
    full_env = {**os.environ, **env}
    nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    src, dst = workdir / "input.mp4", workdir / "output.mp4"
    gen = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=160x120:r=15:d=8.5", "-f", "lavfi",
                          "-i", "sine=frequency=440:duration=8.5", "-af", "volume=0:enable='between(t,2,4)+between(t,6,7.5)'",
                          "-shortest", "-pix_fmt", "yuv420p", str(src)], capture_output=True, text=True, env=full_env, creationflags=nowin)
    if gen.returncode != 0:
        return False, "Не удалось создать тестовое видео (нужен ffmpeg).", gen.stderr[-500:]
    rc, log = _run(py, [str(script), str(src), str(dst)], workdir, env, stop, 300)
    if rc == -2:
        return False, "Программа не завершилась за 300 секунд.", log
    if rc != 0:
        return False, f"Программа завершилась с ошибкой (код {rc}).", log
    if not dst.exists():
        return False, "Выходной файл output.mp4 не создан.", log
    try:
        before, after = _probe_duration("ffprobe", src, env), _probe_duration("ffprobe", dst, env)
    except (ValueError, OSError) as e:
        return False, f"Выходной файл не читается как видео: {e}", log
    det = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(dst), "-af", "silencedetect=noise=-35dB:d=0.7", "-f", "null", "-"],
                         capture_output=True, text=True, env=full_env, creationflags=nowin)
    left = len(re.findall(r"silence_start", det.stderr))
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(dst)],
                             capture_output=True, text=True, env=full_env, creationflags=nowin).stdout
    problems = []
    if "video" not in streams or "audio" not in streams:
        problems.append("в результате нет видео или звука")
    if after > before - 1.5:
        problems.append(f"длительность почти не уменьшилась ({before:.1f} → {after:.1f} с; ожидалось около 5 с)")
    if after < 4.0:
        problems.append(f"вырезано слишком много ({before:.1f} → {after:.1f} с): пропал полезный звук")
    if left:
        problems.append(f"в результате осталось пауз длиннее 0,7 с: {left}")
    if problems:
        return False, "; ".join(problems) + ".", log
    return True, f"Паузы вырезаны: было {before:.1f} с, стало {after:.1f} с, пауз не осталось.", log


VERIFIERS: dict[str, Verifier] = {"merge_texts": verify_merge_texts, "cut_pauses": verify_cut_pauses}
REFERENCE = {"merge_texts": "merge_texts.py", "cut_pauses": "cut_pauses.py"}


def check_program(spec: dict, script: Path, workdir: Path, *, tools_dir: Path | None = None, stop=None) -> tuple[bool, str, str]:
    """Проверить готовую программу (написанную моделью или вручную) тестом задания."""
    env: dict = {}
    if tools_dir is not None:
        env["PATH"] = str(tools_dir) + os.pathsep + os.environ.get("PATH", "")
    workdir.mkdir(parents=True, exist_ok=True)
    return VERIFIERS[spec["verifier"]](workdir.resolve(), Path(script).resolve(), pyrunner.require_python(), env, stop)


def run_vibe(spec: dict, call, workdir: Path, *, temperature: float = 0.2, max_tokens: int = 6000,
             tools_dir: Path | None = None, cancel: threading.Event | None = None,
             progress: Callable[[int, int, str], None] | None = None,
             on_attempt: Callable[[Attempt], None] | None = None) -> VibeResult:
    """Цикл: сгенерировать -> проверить -> при неудаче вернуть ошибку модели. Не более spec['max_attempts'] попыток."""
    res = VibeResult(False)
    prev: Attempt | None = None
    total = int(spec.get("max_attempts", 6))
    for n in range(1, total + 1):
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        if progress:
            progress(n - 1, total, f"Попытка {n} из {total}: запрос к модели…")
        r = call(VIBE_SYSTEM, build_message(spec, prev), temperature, max_tokens)
        code = extract_code(r.text)
        adir = workdir / f"attempt_{n}"
        adir.mkdir(parents=True, exist_ok=True)
        script = adir / spec.get("script", "main.py")
        script.write_text(code, encoding="utf-8")
        if progress:
            progress(n - 1, total, f"Попытка {n} из {total}: проверка программы…")
        ok, message, log = check_program(spec, script, adir, tools_dir=tools_dir, stop=cancel)
        att = Attempt(n, code, ok, message, log, adir)
        res.attempts.append(att)
        if on_attempt:
            on_attempt(att)
        if ok:
            res.ok = True
            return res
        prev = att
    return res
