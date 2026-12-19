"""Манифест обновления: каноническая форма, подпись Ed25519, проверка файлов. Только stdlib."""
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath

from . import ed25519


def canonical(manifest: dict) -> bytes:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_manifest(manifest: dict, seed: bytes) -> str:
    return base64.b64encode(ed25519.sign(canonical(manifest), seed)).decode("ascii")


def verify_manifest(manifest: dict, signature_b64: str, public_key: bytes | None) -> bool:
    if not public_key:
        return False
    try:
        sig = base64.b64decode(signature_b64, validate=True)
    except (ValueError, TypeError):
        return False
    return ed25519.verify(sig, canonical(manifest), public_key)


def parse_version(v: str) -> tuple:
    parts = []
    for p in str(v).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def safe_relpath(p: str) -> str | None:
    """Безопасный относительный путь (с '/'), иначе None: без '..', дисков и абсолютных путей."""
    s = str(p).replace("\\", "/")
    if not s or s.startswith("/") or (len(s) > 1 and s[1] == ":"):
        return None
    parts = PurePosixPath(s).parts
    if not parts or any(x in ("", ".", "..") for x in parts):
        return None
    return "/".join(parts)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def check_files(root: Path, manifest: dict) -> list[str]:
    """Сверяет файлы в каталоге root с манифестом. Возвращает список проблем (пусто — всё хорошо)."""
    problems = []
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        return ["в манифесте нет списка файлов"]
    for f in files:
        rel = safe_relpath(f.get("path", "")) if isinstance(f, dict) else None
        if rel is None:
            problems.append(f"недопустимый путь в манифесте: {f!r}")
            continue
        p = root / rel
        if not p.is_file():
            problems.append(f"нет файла {rel}")
        elif "size" in f and p.stat().st_size != int(f["size"]):
            problems.append(f"размер не совпал: {rel}")
        elif sha256_file(p) != str(f.get("sha256", "")).lower():
            problems.append(f"SHA-256 не совпал: {rel}")
    return problems
