"""Эталонное решение задания 9.1.4: python merge_texts.py ПАПКА -> ПАПКА/merged.txt (txt и docx, файлы разделены строкой ***)."""
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    return "\n".join("".join(t.text or "" for t in p.iter(W + "t")) for p in root.iter(W + "p"))


def read_txt(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("cp1251", errors="replace")


def main() -> int:
    if len(sys.argv) < 2:
        print("Использование: python main.py ПАПКА")
        return 2
    folder = Path(sys.argv[1])
    files = sorted(f for f in folder.iterdir() if f.suffix.lower() in (".txt", ".docx") and f.name != "merged.txt")
    parts = [(read_docx(f) if f.suffix.lower() == ".docx" else read_txt(f)).strip() for f in files]
    (folder / "merged.txt").write_text("\n***\n".join(parts) + "\n", encoding="utf-8")
    print(f"Объединено файлов: {len(files)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
