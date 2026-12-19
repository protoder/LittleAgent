"""Инструмент издателя обновлений (запускается на машине разработчика, не входит в exe).

  python tools/make_update.py keygen [--out update_signing_key.txt]
      создаёт закрытый ключ (seed, hex) и печатает публичный ключ — его вписать в launcher/pubkey.py

  python tools/make_update.py build <каталог_с_файлами_app> --version 1.2.0 [--base-url https://host/files/]
                              --key update_signing_key.txt [--out update.json]
      [--archive LittleAgent.zip]
      строит подписанный update.json по содержимому каталога; с --archive кладёт его вместе с файлами в zip —
      этот архив и выкладывают по адресам обновления (myth.alexvr.ru/updates/ и GitHub-релиз)
"""
import argparse
import json
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from launcher import ed25519, manifest as mf  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--out", default="update_signing_key.txt")
    b = sub.add_parser("build")
    b.add_argument("folder")
    b.add_argument("--version", required=True)
    b.add_argument("--base-url", default=None)
    b.add_argument("--key", required=True)
    b.add_argument("--out", default="update.json")
    b.add_argument("--archive", default=None, help="дополнительно собрать zip (update.json + файлы) — его и выкладывают по адресу обновления")
    a = ap.parse_args()
    if a.cmd == "keygen":
        seed = secrets.token_bytes(32)
        Path(a.out).write_text(seed.hex(), encoding="ascii")
        print(f"Закрытый ключ записан в {a.out} (храните в секрете, не коммитьте!)")
        print("Публичный ключ для launcher/pubkey.py:\n" + ed25519.publickey(seed).hex())
        return 0
    seed = bytes.fromhex(Path(a.key).read_text(encoding="ascii").strip())
    root = Path(a.folder)
    files = []
    for dirpath, _d, names in os.walk(root):
        for n in sorted(names):
            p = Path(dirpath) / n
            files.append({"path": p.relative_to(root).as_posix(), "sha256": mf.sha256_file(p), "size": p.stat().st_size})
    manifest = {"version": a.version, "files": sorted(files, key=lambda f: f["path"])}
    if a.base_url:
        manifest["base_url"] = a.base_url
    doc = {"manifest": manifest, "signature": mf.sign_manifest(manifest, seed)}
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.out}: версия {a.version}, файлов {len(files)}")
    if a.archive:
        import zipfile
        with zipfile.ZipFile(a.archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(a.out, "update.json")
            for f in files:
                z.write(root / f["path"], f["path"])
        print(f"{a.archive}: архив для публикации")
    return 0


if __name__ == "__main__":
    sys.exit(main())
