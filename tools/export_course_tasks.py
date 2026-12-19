"""Список практических заданий курса и механизм их выполнения -> docs/COURSE_TASKS.md (генерируется из каталога)."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from littleagent.practicum import catalog  # noqa: E402

KIND = {"experiment": "эксперимент с моделью", "calc": "расчёт на компьютере", "vibe": "вайбкодинг (цикл «модель → код → проверка»)"}


def mechanism(t: dict) -> tuple[str, str, str]:
    """-> (что отправляется модели, как контролируется результат, что делает человек)"""
    if t["kind"] == "calc":
        c = t["calc"]
        what = {"cost": "Формула: токены ÷ 1000 × цена", "utf8_bytes": "Подсчёт байтов слова в UTF-8", "median": "Медиана набора чисел"}[c["type"]]
        return "Модели ничего не отправляется. " + what, f"Сравнение с ответом курса: {t['expected']}", "—"
    if t["kind"] == "vibe":
        v = t["vibe"]
        what = (f"Описание задачи + контракт проверки; до {v['max_attempts']} попыток: при неудаче модели возвращаются её код и полный текст ошибки. "
                "Запросы идут с системным промптом «старший Python-инженер».")
        ver = {"merge_texts": "Тестовая папка: txt (UTF-8), docx, txt (Windows-1251) → ожидаются 3 фрагмента, разделённые строкой «***», кириллица без искажений",
               "cut_pauses": "Тестовое видео 8,5 с с двумя паузами (ffmpeg) → ожидается ≈5 с, видео и звук на месте, пауз >0,7 с не осталось"}.get(v["verifier"], "")
        return what, ver, "Оценить, незаметны ли склейки / описать трудности; можно проверить свою программу или эталонное решение"
    arms = [a for s in t["stages"] for a in s["arms"]]
    runs, temp = t["settings"].get("runs"), t["settings"].get("temperature")
    stages = len(t["stages"])
    sent = []
    for s in t["stages"]:
        parts = []
        for a in s["arms"]:
            r = a.get("runs") or runs
            parts.append(f"«{a['label']}» × {r}")
        sent.append((f"Этап «{s.get('title', s['id'])}»: " if stages > 1 else "") + "; ".join(parts))
    inputs = "; ".join(i["label"] for i in t["inputs"])
    what = " | ".join(sent) + f". Каждый запуск — отдельный запрос без истории («новый чат»), температура {temp}"
    if stages > 1 and any("{{stage:" in a["prompt"] for a in arms):
        what += "; ответ предыдущего этапа подставляется в следующий запрос автоматически"
    if inputs:
        what += f". Нужны данные: {inputs}"
    checks = []
    for a in arms:
        for c in a["checks"]:
            if c["label"] not in checks:
                checks.append(c["label"])
    for g in t.get("aggregates", []):
        checks.append(f"медиана ответов против справочного значения {g['reference']}")
    ctl = "; ".join(checks) if checks else "автоматических проверок нет — результаты выводятся для сравнения"
    if any(c["type"] == "judge" for a in arms for c in a["checks"]):
        ctl += " (проверки «судья» — по желанию, моделью)"
    man = "; ".join(m["text"].rstrip(".?") for m in t["manual"]) or "—"
    if t.get("artifacts"):
        man += ". Файлы-результаты: " + ", ".join(a["file"] for a in t["artifacts"])
    return what, ctl, man


def main() -> None:
    cat = catalog.load_catalog(root=ROOT / "courses")
    kinds = Counter(t["kind"] for t in cat.tasks)
    st = cat.course["stats"]
    L = [f"# Практические задания курса «{cat.course['title']}» и как LittleAgent их выполняет", "",
         "Файл создаётся программой (`python tools/export_course_tasks.py`) из каталога `courses/308835/tasks.json`; вкладка «Практикум» работает с тем же каталогом.", "",
         f"Всего в каталоге: **{len(cat.tasks)}** практических заданий — экспериментов с моделью: {kinds['experiment']}, вайбкодинга: {kinds['vibe']}.", "",
         f"Как это получилось из {st['assignments']} заданий курса: тестов с вариантами ответов — {st['quizzes']} (теория, проверяет платформа курса; в каталог не входят); "
         f"один вопрос на термин ({'; '.join(st['theory_not_in_catalog'])}); остальные {st['assignments'] - st['quizzes'] - len(st['theory_not_in_catalog'])} практических "
         "(задания 7.3.1 и 7.3.2 — две части одного эксперимента, они сведены в одну запись `7.3.1`). Ещё две практики (`7.1.P1`, `7.4.P1`) даны в тексте уроков "
         "вне раздела «Задания по уроку» — они тоже включены. Три расчётных задания (2.2.6, 5.1.5, 7.2.4) из каталога исключены.", ""
         "## Как выполняется любое задание", "",
         "1. Выбираете задание на вкладке «Практикум» (список «урок / задание»).",
         "2. Программа подставляет ваши данные в промпты курса (взяты из курса дословно) и отправляет модели, выбранной на вкладке «Запрос». "
         "Запуски независимы, идут параллельно, при 429/502 повторяются автоматически.",
         "3. Каждый ответ проверяется автоматически (формат JSON/CSV/RTF, число, длина, наличие фактов, классификация…). По варианту считается сводка: "
         "сколько запусков прошли каждую проверку, мин/макс/среднее/медиана.",
         "4. Шаги, которые нельзя автоматизировать (открыть файл в Excel/Word, проверить факт в поиске, сформулировать вывод), оформлены как «Ручные шаги» — "
         "с кнопками и полями для наблюдений.",
         "5. Всё собирается в отчёт («Что написать в ответе»): цифры подставлены, поля ручных шагов — тоже; можно скопировать или сохранить. "
         "Кнопка «Предложить вывод» просит модель набросать вывод по цифрам — проверьте его сами.",
         "6. Результаты (`run.json`, `answers.csv`, `report.txt`, файлы) лежат в `data/practicum/<задание>/<время>/`.", "",
         "Автоматические проверки — эвристики (например, «нет вступления» или «извинение в первой фразе»); спорные случаи смотрите по самим ответам.", ""]
    for chapter, lessons in cat.grouped():
        L += [f"## Глава {chapter}", ""]
        for ln, title, tasks in lessons:
            for t in tasks:
                what, ctl, man = mechanism(t)
                L += [f"### Урок {chapter}.{ln}. {title} — {catalog.task_label(t)} (`{t['id']}`)", "",
                      f"**{t['title']}** · {KIND[t['kind']]}", "",
                      f"- **Цель:** {t['goal']}" if t["goal"] else "",
                      f"- **Что отправляется модели:** {what}",
                      f"- **Контроль результата:** {ctl}",
                      f"- **Ручные шаги и ваши ответы:** {man}"]
                if t["note"]:
                    L.append(f"- **Ограничение:** {t['note']}")
                L.append("")
    out = ROOT / "docs" / "COURSE_TASKS.md"
    out.write_text("\n".join(x for x in L if x is not None).replace("\n\n\n", "\n\n"), encoding="utf-8")
    print(f"{out}: {len(cat.tasks)} заданий")


if __name__ == "__main__":
    main()
