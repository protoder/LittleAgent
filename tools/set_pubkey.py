"""Вписывает публичный ключ в launcher/pubkey.py по закрытому ключу (его создаёт `python tools/make_update.py keygen`).

  python tools/set_pubkey.py [update_signing_key.txt]

Запускается из make_keys.bat. Повторный запуск безопасен: значение просто перезаписывается.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from launcher import ed25519  # noqa: E402

PUBKEY_FILE = ROOT / "launcher" / "pubkey.py"
_LINE = re.compile(r'^(PUBLIC_KEY_HEX\s*=\s*)(["\'])[0-9A-Fa-f]*\2', re.M)


def public_hex(key_file: Path) -> str:
    seed = bytes.fromhex(key_file.read_text(encoding="ascii").strip())
    if len(seed) != 32:
        raise ValueError("закрытый ключ должен быть 64 hex-символа (32 байта)")
    return ed25519.publickey(seed).hex()


def set_pubkey(key_file: Path, target: Path = PUBKEY_FILE) -> str:
    pub = public_hex(key_file)
    text = target.read_text(encoding="utf-8")
    new, n = _LINE.subn(lambda m: f'{m.group(1)}"{pub}"', text, count=1)
    if n != 1:
        raise ValueError(f"в {target} не найдена строка PUBLIC_KEY_HEX = \"...\"")
    target.write_text(new, encoding="utf-8", newline="")
    return pub


def main() -> int:
    key_file = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "update_signing_key.txt"
    try:
        pub = set_pubkey(key_file)
    except (OSError, ValueError) as e:
        print(f"Не удалось записать публичный ключ: {e}")
        return 1
    print(f"Публичный ключ записан в {PUBKEY_FILE}:\n{pub}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
