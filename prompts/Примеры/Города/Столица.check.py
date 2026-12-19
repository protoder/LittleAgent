"""Скрипт-оценщик для промпта «Столица». Получает все ответы серии и возвращает текст оценки."""


def evaluate(answers):
    by_version = {}
    for a in answers:
        by_version.setdefault(a["version"], []).append(a["text"].strip().strip(".").lower())
    lines = []
    for version, texts in sorted(by_version.items(), key=lambda kv: (kv[0] is None, kv[0])):
        unique = sorted(set(texts))
        stable = max(texts.count(t) for t in unique) / len(texts)
        lines.append(f"Версия {version}: ответов {len(texts)}, разных ответов {len(unique)}, стабильность {stable:.0%} ({', '.join(unique)})")
    return "\n".join(lines) or "Нет ответов для оценки."
