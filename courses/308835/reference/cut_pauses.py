"""Эталонное решение задания 8.4.5: python cut_pauses.py вход.mp4 выход.mp4 — вырезает паузы (тишину > 0,7 с тише −35 дБ) через ffmpeg."""
import re
import subprocess
import sys


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def duration(path):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).stdout.strip())


def silences(path, noise="-35dB", d=0.7):
    err = run(["ffmpeg", "-hide_banner", "-i", path, "-af", f"silencedetect=noise={noise}:d={d}", "-f", "null", "-"]).stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    return [(s, ends[i] if i < len(ends) else None) for i, s in enumerate(starts)]


def keep_intervals(total, sil):
    keep, cur = [], 0.0
    for s, e in sil:
        if s > cur + 0.05:
            keep.append((cur, s))
        cur = e if e is not None else total
    if cur < total - 0.05:
        keep.append((cur, total))
    return keep


def main():
    if len(sys.argv) < 3:
        print("Использование: python main.py вход.mp4 выход.mp4")
        return 2
    src, dst = sys.argv[1], sys.argv[2]
    total = duration(src)
    keep = keep_intervals(total, silences(src))
    if not keep:
        print("Во входном файле нет звука")
        return 1
    parts, labels = [], ""
    for i, (a, b) in enumerate(keep):
        parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}];[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
        labels += f"[v{i}][a{i}]"
    flt = ";".join(parts) + f";{labels}concat=n={len(keep)}:v=1:a=1[v][a]"
    r = run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-filter_complex", flt, "-map", "[v]", "-map", "[a]", dst])
    if r.returncode != 0:
        print("Ошибка ffmpeg:", r.stderr[-500:])
        return 1
    print(f"Было {total:.1f} с, стало {duration(dst):.1f} с")
    return 0


if __name__ == "__main__":
    sys.exit(main())
