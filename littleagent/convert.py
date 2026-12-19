"""Markdown -> DOCX (pandoc) и DOCX -> PDF (Word через COM или LibreOffice) — раздел 6 ТЗ."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

from . import pyrunner, tools_dl
from .errors import AgentError, CancelledError

MD_FORMAT = "markdown+tex_math_dollars+tex_math_single_backslash+pipe_tables+yaml_metadata_block"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_WORD_PS = r"""
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
$word.Visible = $false
try {
  $doc = $word.Documents.Open($env:LA_IN, $false, $true)
  $doc.ExportAsFixedFormat($env:LA_OUT, 17)
  $doc.Close($false)
} finally { $word.Quit() }
"""


def _run(cmd: list[str], cwd: Path, cancel: threading.Event | None, what: str, env: dict | None = None) -> None:
    lines: list[str] = []
    rc = pyrunner.run_streaming(cmd, cwd, lines.append, cancel, extra_env=env)
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    if rc != 0:
        raise AgentError(f"{what}: " + " | ".join(lines[-4:]))


def md_to_docx(md_path: Path | str, out_path: Path | str | None = None, pandoc: Path | None = None,
               cancel: threading.Event | None = None) -> Path:
    """Формулы $...$ и $$...$$ становятся формулами Word (OMML), таблицы и картинки переносятся."""
    md = Path(md_path)
    if not md.is_file():
        raise AgentError(f"Файл не найден: {md}")
    out = Path(out_path) if out_path else md.with_suffix(".docx")
    exe = pandoc or tools_dl.require_tool("pandoc")
    _run([str(exe), str(md), "-f", MD_FORMAT, "-t", "docx", "-o", str(out), f"--resource-path={md.parent}"],
         md.parent, cancel, "pandoc не смог преобразовать файл")
    if not out.exists():
        raise AgentError("pandoc не создал файл DOCX.")
    return out


def has_word() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application"))
        return True
    except OSError:
        return False


def find_libreoffice() -> Path | None:
    for name in ("soffice", "libreoffice"):
        w = shutil.which(name)
        if w:
            return Path(w)
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            p = Path(base) / "LibreOffice" / "program" / "soffice.exe"
            if p.exists():
                return p
    return None


def docx_to_pdf(docx: Path | str, out_path: Path | str | None = None, cancel: threading.Event | None = None) -> Path:
    docx = Path(docx).resolve()
    out = Path(out_path).resolve() if out_path else docx.with_suffix(".pdf")
    if has_word():
        _run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _WORD_PS],
             docx.parent, cancel, "Word не смог создать PDF", env={"LA_IN": str(docx), "LA_OUT": str(out)})
    else:
        lo = find_libreoffice()
        if lo is None:
            raise AgentError("Для создания PDF нужен Microsoft Word или LibreOffice — ни один не найден. "
                             "Установите один из них либо используйте DOCX.")
        tmpdir = out.parent / ".la_pdf_tmp"
        tmpdir.mkdir(exist_ok=True)
        try:
            _run([str(lo), "--headless", "--convert-to", "pdf", "--outdir", str(tmpdir), str(docx)], docx.parent,
                 cancel, "LibreOffice не смог создать PDF")
            produced = tmpdir / (docx.stem + ".pdf")
            if not produced.exists():
                raise AgentError("LibreOffice не создал PDF.")
            os.replace(produced, out)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
    if not out.exists():
        raise AgentError("PDF не был создан.")
    return out


def md_to_pdf(md_path: Path | str, out_path: Path | str | None = None, pandoc: Path | None = None,
              cancel: threading.Event | None = None) -> Path:
    """Markdown -> DOCX (во временную папку) -> PDF."""
    import tempfile
    md = Path(md_path)
    out = Path(out_path) if out_path else md.with_suffix(".pdf")
    tmp = Path(tempfile.mkdtemp(prefix="la_pdf_"))
    try:
        docx = md_to_docx(md, tmp / (md.stem + ".docx"), pandoc, cancel)
        return docx_to_pdf(docx, out, cancel)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
