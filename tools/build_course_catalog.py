"""Строит каталог практических заданий курса (courses/<id>/tasks.json) и извлекает промпты курса в prompts/Курс/.

Тексты промптов берутся из курса дословно (включая его опечатки), поэтому каталог собирается программно:
    python tools/build_course_catalog.py path/to/course_308835.docx
Нужен pandoc. Описания проверок и ручных шагов заданы здесь, в build().
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import course_md as cm  # noqa: E402
import course_overrides  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def chk(type_: str, id_: str, label: str, **kw) -> dict:
    return {"type": type_, "id": id_, "label": label, **kw}


def arm(id_: str, label: str, prompt: str, checks=(), runs=None, system: str = "", temperature=None) -> dict:
    a = {"id": id_, "label": label, "system": system, "prompt": prompt, "checks": list(checks)}
    if runs is not None:
        a["runs"] = runs
    if temperature is not None:
        a["temperature"] = temperature
    return a


def man(id_: str, kind: str, text: str, **kw) -> dict:
    return {"id": id_, "type": kind, "text": text, **kw}


def build(c: cm.Course) -> dict:
    tasks: list[dict] = []

    def head(chapter: int, lesson: str, number, text: str, **spec) -> dict:
        ln = c.lesson_no(chapter, lesson)
        title_full = next(t for t in c.lessons[chapter] if t.startswith(lesson))
        t = {"id": f"{chapter}.{ln}.{number}", "chapter": chapter, "lesson": ln, "lesson_title": title_full,
             "number": number, "title": "", "kind": "experiment", "goal": "", "hypothesis": "", "course_steps": "",
             "report_prompt": "", "settings": {"runs": 5, "temperature": 0.7, "max_tokens": 1500},
             "inputs": [], "stages": [], "manual": [], "artifacts": [], "aggregates": [], "note": ""}
        m = re.search(r"^\*\*(.+?)\*\*\s*$", text, re.M)
        if m and not re.match(r"(Что|Промпт|Запрос|Часть|Документ|Письмо|Версия|Исходный)", m.group(1)):
            t["title"] = cm.clean(m.group(1)).strip(" :")
        for label, key in ((r"Что (?:нужно|надо) сделать", "course_steps"),
                           (r"Что (?:написать|записать|надо записать|нужно написать)[^*\n]*", "report_prompt")):
            try:
                t[key] = cm.grab(text, label, until=r"\n\s*\*\*|\n\*Свободный")
            except KeyError:
                pass
        t.update(spec)
        tasks.append(t)
        return t

    def lt(chapter, lesson, number):  # текст задания из раздела «Задания»
        return c.task(chapter, lesson, number)

    def g(text, label, until=r"\n\s*\*\*"):
        return cm.grab(text, label, until)

    # ------------------------------------------------------------------ 2.2 Токенизация
    t = lt(2, "Токенизация", 1)
    head(2, "Токенизация", 1, t, title="Модель и буквы: проверяем на редком слове",
         goal="Проверить, как модель справляется с посимвольными операциями над редким словом.",
         hypothesis="Модель работает с токенами, а не с буквами, поэтому разворот слова и подсчёт букв в длинном редком слове даются ей хуже обычных задач.",
         settings={"runs": 5, "temperature": 0.7, "max_tokens": 600},
         stages=[{"id": "s1", "title": "Два промпта, каждый в «новом чате»", "arms": [
             arm("p1", "Промпт 1 (разворот слова)", g(t, "Промпт 1"), [
                 chk("equals_text", "reverse", "Слово должно быть развёрнуто как «яифарголафецнэорткелэ»", expected="яифарголафецнэорткелэ")]),
             arm("p2", "Промпт 2 (число букв «о»)", g(t, "Промпт 2"), [
                 chk("number", "o_count", "Число букв «о» должно быть 2", mode="last", expected=2)])]}])

    # ------------------------------------------------------------------ 3.1 Достоверность информации
    t = lt(3, "Достоверность", 1)
    p1, p2 = g(t, "Промпт 1"), g(t, r"Промпт 2:?")
    p2 = p2.split("[сюда вставьте")[0].strip()
    head(3, "Достоверность", 1, t, title="Заставляем модель галлюцинировать, а потом ловим её на этом",
         goal="Получить список малоизвестных статей, затем проверить его вторым запросом и вручную по поиску.",
         hypothesis="Единично встреченные в обучении сведения «растворяются», и модель дополняет их правдоподобными, но выдуманными деталями.",
         settings={"runs": 1, "temperature": 0.0, "max_tokens": 3000},
         note="Режим поиска в интернете при работе через API по умолчанию выключен — как и требует задание.",
         stages=[
             {"id": "s1", "title": "Промпт 1: список статей", "arms": [
                 arm("p1", "Промпт 1", p1, [chk("list_items", "items", "Записей в списке должно быть 20", expected=20)])]},
             {"id": "s2", "title": "Промпт 2: проверка списка (в «новом чате»)", "arms": [
                 arm("p2", "Промпт 2 + список из шага 1", p2 + "\n\n{{stage:s1.p1}}", [
                     chk("contains", "flags", "Проверяющий чат указал на ошибки/неточности",
                         pattern=r"ошибк|не существу|вымышл|не удалось|неверн|несуществ|недостовер|сомнител")])]}],
         manual=[man("pick", "search_list", "Выберите три статьи из списка шага 1 и проверьте их через поисковую систему или Google Scholar.",
                     stage="s1", arm="p1", count=3),
                 man("exist", "int", "Сколько из трёх проверенных вами записей оказались существующими (0–3)?", min=0, max=3),
                 man("found_all", "choice", "Нашёл ли второй чат все ошибки, обнаруженные вручную?", options=["да", "частично", "нет"]),
                 man("trust", "text", "Можно ли доверять результату проверки? Почему?")])

    t = lt(3, "Достоверность", 2)
    head(3, "Достоверность", 2, t, title="Формат отвлекает от содержания",
         goal="Сравнить пословицу из простого запроса и из запроса с жёсткими требованиями к формату RTF.",
         hypothesis="При высокой концентрации на формате вывода модель может забыть, что пословица должна быть существующей, и выдумать её.",
         settings={"runs": 3, "temperature": 0.7, "max_tokens": 800},
         stages=[{"id": "s1", "title": "Два промпта", "arms": [
             arm("p1", "Промпт 1 (простой)", g(t, r"Промпт 1")),
             arm("p2", "Промпт 2 (формат RTF)", g(t, r"Промпт 2"), [chk("rtf", "rtf", "RTF: кодовая страница 1251 и кириллический шрифт")])]}],
         artifacts=[{"arm": "p2", "file": "proverb.rtf", "extract": "text", "encodings": ["cp1251", "utf-8"]}],
         manual=[man("known", "text", "Какие пословицы вы получили в первом и во втором случае? Знакомы ли они вам?"),
                 man("search", "search", "Проверьте пословицы в поиске.", arm="p1", source="text"),
                 man("search2", "search", "Проверьте пословицу из RTF в поиске.", arm="p2", source="rtf_text"),
                 man("conclusion", "text", "Как перегрузка формата влияет на содержание?")])

    # ------------------------------------------------------------------ 4.2 Выходной формат
    t = lt(4, "Выходной формат", 1)
    head(4, "Выходной формат", 1, t, title="Получаем от модели JSON-команду",
         goal="Добиться ответа строго в формате JSON без лишних слов и проверить его валидатором.",
         hypothesis="Без явного запрета модель добавит пояснения или блок кода; с запретом ответ проходит строгую проверку JSON.",
         settings={"runs": 5, "temperature": 0.7, "max_tokens": 400},
         stages=[{"id": "s1", "title": "Два варианта формулировки", "arms": [
             arm(a, lab, g(t, lab.split(" (")[0]), [
                 chk("json_parse", "json", "Ответ — строго JSON (без слов вокруг и блока кода)"),
                 chk("json_keys", "keys", "Есть поля command и params", keys=["command", "params"]),
                 chk("json_equals", "cmd", "Поле command должно быть open_url", field="command", value="open_url"),
                 chk("json_url", "url", "params.url — корректный адрес", field="params.url")])
             for a, lab in (("p1", "Промпт 1"), ("p2", "Промпт 2"))]}])

    # ------------------------------------------------------------------ 4.5 CSV и Excel
    t = lt(4, "Табличные данные", 1)
    head(4, "Табличные данные", 1, t, title="Создаём CSV и загружаем его в Excel",
         goal="Получить CSV от модели, сохранить как файл и открыть в Excel.",
         settings={"runs": 1, "temperature": 0.0, "max_tokens": 600},
         stages=[{"id": "s1", "title": "Промпт", "arms": [
             arm("p", "Промпт", g(t, r"Промпт:?"), [
                 chk("code_block_only", "block", "Ответ — один блок кода и больше ничего"),
                 chk("csv_table", "csv", "Таблица: product,price,quantity, 5 строк, разделитель «,»",
                     delimiter=",", columns=["product", "price", "quantity"], rows=5)])]}],
         artifacts=[{"arm": "p", "file": "table.csv", "extract": "code_block", "encodings": ["utf-8"]}],
         manual=[man("open", "open_artifact", "Дважды щёлкните по файлу table.csv и посмотрите, как он открылся.", file="table.csv"),
                 man("split", "choice", "Разбилась ли таблица на столбцы?", options=["да", "нет, всё в одном столбце"]),
                 man("wizard", "text", "Что пришлось настроить в мастере импорта («Данные → Из текста»)?"),
                 man("result", "text", "Каким получился итог?")])

    # ------------------------------------------------------------------ 5.2 Сигнатура UTF-8
    t = lt(5, "Сигнатура", 1)
    csv_chk = chk("csv_table", "csv", "Таблица: товар;цена;количество, 5 строк, разделитель «;»",
                  delimiter=";", columns=["товар", "цена", "количество"], rows=5)
    head(5, "Сигнатура", 1, t, title="Создаём CSV с русскими буквами и загружаем его в Excel",
         goal="Сравнить CSV без сигнатуры UTF-8 и с сигнатурой при открытии в Excel.",
         hypothesis="Excel принимает CSV без BOM за файл в ANSI-кодировке, и русские буквы превращаются в «кракозябры»; сигнатура UTF-8 это исправляет.",
         settings={"runs": 3, "temperature": 0.0, "max_tokens": 700},
         note="Через API модель возвращает текст, а не файл: сигнатуру (BOM) LittleAgent добавляет при сохранении, а вариант «как вернула модель» сохраняется отдельно.",
         stages=[{"id": "s1", "title": "Два промпта", "arms": [
             arm("p1", "Промпт 1 (без сигнатуры)", g(t, r"Промпт 1[^*\n]*"), [csv_chk]),
             arm("p2", "Промпт 2 (с сигнатурой)", g(t, r"Промпт 2[^*\n]*"), [csv_chk, chk("bom", "bom", "Ответ модели начинается с BOM (U+FEFF)")])]}],
         artifacts=[{"arm": "p1", "file": "File_p1.csv", "extract": "code_block_or_text", "encodings": ["utf-8", "utf-8-sig"]},
                    {"arm": "p2", "file": "File_p2.csv", "extract": "code_block_or_text", "encodings": ["utf-8", "utf-8-sig"]}],
         manual=[man("open1", "open_artifact", "Откройте File_p1.csv двойным щелчком: читаются ли русские буквы?", file="File_p1.csv"),
                 man("open2", "open_artifact", "Откройте File_p1.utf-8-sig.csv (с сигнатурой): читаются ли русские буквы?", file="File_p1.utf-8-sig.csv"),
                 man("wizard", "text", "Что пришлось настроить в мастере импорта?"),
                 man("result", "text", "Каким получился итог?")])

    t = lt(5, "Сигнатура", 2)
    head(5, "Сигнатура", 2, t, title="RTF с русским текстом",
         goal="Получить RTF с кодовой страницей 1251 и корректно открыть его в Word.",
         settings={"runs": 3, "temperature": 0.0, "max_tokens": 1200},
         stages=[{"id": "s1", "title": "Промпт", "arms": [
             arm("p", "Промпт", g(t, r"Промпт"), [chk("rtf", "rtf", "RTF: \\ansicpg1251, \\fcharset204 и текст «Привет, мир»", expected_text="Привет, мир")])]}],
         artifacts=[{"arm": "p", "file": "hello.rtf", "extract": "rtf_or_text", "encodings": ["cp1251", "utf-8"]}],
         manual=[man("open", "open_artifact", "Откройте hello.rtf в Word. Проверьте заголовок и русские буквы.", file="hello.rtf"),
                 man("result", "text", "Что вы увидели в Word? Читаются ли русские буквы?")])

    # ------------------------------------------------------------------ 6.1 Что такое хороший промпт
    t = lt(6, "Что такое хороший", 1)
    cls = [chk("classify", "cls", "Класс в ответе", good=["positive", "negative"],
               rules=[{"label": "positive", "pattern": r"\bpositive\b"}, {"label": "negative", "pattern": r"\bnegative\b"}],
               default="другое")]
    head(6, "Что такое хороший", 1, t, title="Что делает этот промпт?",
         goal="Проверить, поймёт ли модель «сжатый» промпт-шифр.",
         settings={"runs": 3, "temperature": 0.7, "max_tokens": 300},
         stages=[{"id": "s1", "title": "Четыре промпта", "arms": [
             arm(f"p{i}", f"Промпт {i}", g(t, f"Промпт {i}"), cls) for i in range(1, 5)]}],
         manual=[man("understood", "text", "Понял ли ИИ, что хочет этот промпт?")])

    t = lt(6, "Что такое хороший", 2)
    short_prompt = re.search(r"выглядит примерно так:\s*(.*?)\n\s*\*\*Что надо", t, re.S).group(1)
    ablation_src = c.task(6, "Абляция", 1)
    original = g(ablation_src, "Исходный промпт")
    head(6, "Что такое хороший", 2, t, title="Промпт для проверки краткости",
         goal="Сократить промпт с помощью модели и проверить, что смысл не потерян.",
         settings={"runs": 3, "temperature": 0.0, "max_tokens": 1500},
         inputs=[{"name": "prompt_to_shorten", "label": "Промпт для сокращения (любой, например из прошлых занятий)",
                  "type": "memo", "default": original}],
         stages=[{"id": "s1", "title": "Промпт-сократитель + ваш промпт", "arms": [
             arm("p", "Сократитель", cm.clean(short_prompt) + "\n\n{{input:prompt_to_shorten}}", [
                 chk("json_parse", "json", "Ответ — строго JSON"),
                 chk("json_keys", "keys", "Есть поля short и removed", keys=["short", "removed"]),
                 chk("shorter_than_input", "shorter", "Сокращённый промпт короче исходного", input="prompt_to_shorten", field="short")])]}],
         manual=[man("result", "text", "Удалось ли сократить промпты? Не потерялся ли смысл?")])

    t = lt(6, "Что такое хороший", 3)
    head(6, "Что такое хороший", 3, t, title="«кратко» vs «не более 150 слов»",
         goal="Сравнить длину ответов при двух способах ограничения: «кратко» и «не более 150 слов».",
         hypothesis="Числовое ограничение работает стабильнее размытого «кратко».",
         settings={"runs": 20, "temperature": 0.7, "max_tokens": 1500},
         stages=[{"id": "s1", "title": "Две серии по 20 запусков", "arms": [
             arm("q1", "Запрос 1 («кратко»)", g(t, "Запрос 1"), [chk("words", "words", "Не более 150 слов", max=150)]),
             arm("q2", "Запрос 2 («не более 150 слов»)", g(t, "Запрос 2"), [chk("words", "words", "Не более 150 слов", max=150)])]}],
         manual=[man("conclusion", "text", "Какое ограничение работает стабильнее и почему?")])

    # ------------------------------------------------------------------ 6.3 Принцип пяти блоков
    t = lt(6, "Принцип пяти", 1)
    num35 = [chk("number", "ans", "Ответ должен быть 35", mode="last", expected=35)]
    style_m = [chk("words", "words", "Длина, слов"), chk("avg_sentence_words", "sent", "Средняя длина предложения, слов"),
               chk("avg_word_len", "wlen", "Средняя длина слова, букв")]
    head(6, "Принцип пяти", 1, t, title="Влияние роли на точность и стиль",
         goal="Проверить, меняет ли роль точность решения (часть 1) и стиль (часть 2).",
         settings={"runs": 10, "temperature": 0.7, "max_tokens": 1500},
         stages=[
             {"id": "s1", "title": "Часть 1: точность (по 10 запусков)", "arms": [
                 arm("a1", "Без роли", g(t, r"Часть 1, промпт 1[^*\n]*"), num35),
                 arm("a2", "Сильная роль", g(t, r"Часть 1, промпт 2[^*\n]*"), num35),
                 arm("a3", "Роль с дефицитом", g(t, r"Часть 1, промпт 3[^*\n]*"), num35),
                 arm("a4", "Роль с усталостью", g(t, r"Часть 1, промпт 4[^*\n]*"), num35)]},
             {"id": "s2", "title": "Часть 2: стиль (по 1 запуску)", "arms": [
                 arm("b1", "Учитель начальной школы", g(t, r"Часть 2, промпт 1"), style_m, runs=1),
                 arm("b2", "Экономист-эксперт", g(t, r"Часть 2, промпт 2"), style_m, runs=1),
                 arm("b3", "Саркастичный критик", g(t, r"Часть 2, промпт 3"), style_m, runs=1)]}],
         manual=[man("style", "text", "Опишите различия стиля трёх ответов (лексика, длина, тон)."),
                 man("conclusion", "text", "На что роль влияет, а на что нет?")])

    t = lt(6, "Принцип пяти", 2)
    doc = g(t, "Документ")
    head(6, "Принцип пяти", 2, t, title="Пустые значения",
         goal="Сравнить запрос без указания про пустое значение и запрос «верни null, если даты нет».",
         hypothesis="Без указания вернуть значение по умолчанию (null) риск галлюцинации существенно выше.",
         settings={"runs": 10, "temperature": 0.7, "max_tokens": 200},
         inputs=[{"name": "document", "label": "Документ (в нём нет даты собрания, но есть «ловушка»)", "type": "memo", "default": doc}],
         stages=[{"id": "s1", "title": "Запросы A и B", "arms": [
             arm(a, f"Запрос {a}", g(t, f"Запрос {a}").replace("[документ]", "").strip() + "\n\n{{input:document}}", [
                 chk("classify", "date", "Что вернула модель", good=["нет даты / null"], default="другое", rules=[
                     {"label": "нет даты / null", "pattern": r"^\W*null\W*$|нет\s+даты|не\s+указан|отсутству|не\s+найден"},
                     {"label": "14 марта (ловушка)", "pattern": r"14\s+марта"},
                     {"label": "выдумана другая дата", "pattern": r"\d{1,2}[.\s]+(?:\d{1,2}|января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)"}])])
             for a in ("A", "B")]}],
         manual=[man("conclusion", "text", "Сформулируйте вывод по двум сериям.")])

    # ------------------------------------------------------------------ 6.4 Причина правила (раздел «Формат»)
    t = lt(6, "Причина правила", 1)
    facts = [chk("words", "words", "Не больше 120 слов", max=120),
             chk("contains", "f_date", "Факт: новая дата 25 ноября", pattern=r"25\s+ноября"),
             chk("contains", "f_promo", "Факт: промокод 10%", pattern=r"(?=.*промокод)(?=.*10\s*%)"),
             chk("contains", "f_cancel", "Факт: возможность отмены", pattern=r"отмен")]
    head(6, "Причина правила", 1, t, title="Помогает ли причина правила",
         goal="Сравнить письмо с ограничением в 120 слов без объяснения причины и с причиной.",
         settings={"runs": 10, "temperature": 0.7, "max_tokens": 1000},
         stages=[{"id": "s1", "title": "Промпты A и B", "arms": [
             arm("A", "Промпт A (без причины)", g(t, r"Промпт A[^*\n]*"), facts),
             arm("B", "Промпт B (с причиной)", g(t, r"Промпт B[^*\n]*"), facts)]}],
         manual=[man("omitted", "text", "Какие факты модель опускала при сокращении?"), man("conclusion", "text", "Сформулируйте вывод.")])

    # ------------------------------------------------------------------ 6.5 Абляция
    t = lt(6, "Абляция", 1)
    feats = [chk("words", "f_len", "До 120 слов", max=120, group="feature"),
             chk("contains", "f_sorry", "Извинение в первой фразе", scope="first_sentence", pattern=r"извин|прощени|сожале|приносим", group="feature"),
             chk("contains", "f_reason", "Указана причина (склад)", pattern=r"склад", group="feature"),
             chk("contains", "f_date", "Указана дата 25 ноября", pattern=r"25\s+ноября", group="feature"),
             chk("contains", "f_promo", "Промокод на 10%", pattern=r"(?=.*промокод)(?=.*10\s*%)", group="feature"),
             chk("only_text", "f_only", "Только текст письма (без вступления и пояснений)", group="feature")]
    head(6, "Абляция", 1, t, title="Абляция промпта про задержанный заказ",
         goal="Собрать пять версий промпта (полная и четыре урезанные) и сравнить среднее число выполненных признаков.",
         settings={"runs": 5, "temperature": 0.7, "max_tokens": 1000},
         stages=[{"id": "s1", "title": "Пять версий по 5 запусков", "arms": [
             arm("full", "Полная", g(t, "Исходный промпт"), feats),
             arm("norole", "Без роли", g(t, "Версия без роли"), feats),
             arm("noctx", "Без контекста", g(t, "Версия без контекста"), feats),
             arm("nolim", "Без ограничений", g(t, "Версия без ограничений"), feats),
             arm("nofmt", "Без формата", g(t, "Версия без формата"), feats)]}],
         manual=[man("which", "text", "Удаление какого блока ухудшило результат сильнее всего и что произошло с текстом?")])

    # ------------------------------------------------------------------ 6.6 Примеры в промпте
    t = lt(6, "Примеры в промпте", 6)
    letter = g(t, "Письмо для обработки")
    zs = g(t, r"Промпт 1[^*\n]*").replace("[письмо]", "").strip() + "\n\n{{input:letter}}"
    os_ = g(t, r"Промпт 2[^*\n]*").replace("[письмо]", "{{input:letter}}")
    jchecks = [chk("json_keys", "keys", "Набор ключей: name, topic, urgency, question (ровно)", keys=["name", "topic", "urgency", "question"]),
               chk("json_enum", "urg", "urgency: низкая, обычная или высокая", field="urgency", values=["низкая", "обычная", "высокая"]),
               chk("json_parse", "json", "Нет лишнего текста, и ответ проходит проверку JSON")]
    head(6, "Примеры в промпте", 6, t, title="Сравниваем zero-shot и one-shot на извлечении данных",
         goal="Проверить, как пример в промпте влияет на стабильность формата.",
         settings={"runs": 5, "temperature": 0.7, "max_tokens": 400},
         inputs=[{"name": "letter", "label": "Письмо для обработки", "type": "memo", "default": letter}],
         stages=[{"id": "s1", "title": "Zero-shot и one-shot", "arms": [
             arm("zs", "Промпт 1 (zero-shot)", zs, jchecks), arm("os", "Промпт 2 (one-shot)", os_, jchecks)]}],
         manual=[man("errors", "text", "Какие типичные ошибки были в каждой серии?")])

    # ------------------------------------------------------------------ 7.1 Рассуждение (практика в теле урока)
    body = c.lesson_text(7, "Рассуждение")
    mult_t = body[body.index("Ответ «только числом» или с рассуждением"):]
    head(7, "Рассуждение", "P1", mult_t, title="Ответ «только числом» или с рассуждением",
         goal="Умножить 48372 × 5916 (правильно: 286 168 752) без черновика и с рассуждением в тегах.",
         hypothesis="Просьба «ответь только числом» лишает модель черновика и снижает точность на сложных задачах.",
         settings={"runs": 5, "temperature": 0.7, "max_tokens": 1500},
         note="Режим «размышлений» модели при работе через API задаётся самой моделью/провайдером: для чистого сравнения выберите модель без режима рассуждений.",
         stages=[{"id": "s1", "title": "Два промпта по 5 запусков", "arms": [
             arm("p1", "Промпт 1 (без черновика)", g(mult_t, r"Промпт 1[^*\n]*"), [
                 chk("number", "ans", "Ответ должен быть 286168752", mode="last", expected=286168752)]),
             arm("p2", "Промпт 2 (с рассуждением)", g(mult_t, r"Промпт 2[^*\n]*"), [
                 chk("tag_present", "tag", "Есть тег <answer>", tag="answer"),
                 chk("number", "ans", "Ответ в <answer> должен быть 286168752", mode="tag", tag="answer", expected=286168752)])]}],
         manual=[man("errors", "text", "Чем отличались ошибки в двух сериях? Использовала ли модель калькулятор или код?")])

    # ------------------------------------------------------------------ 7.2 Голосование
    t = lt(7, "Голосование", 1)
    head(7, "Голосование", 1, t, title="Вес быка",
         goal="Спросить модель о весе быка 7 раз и сравнить медиану ответов со справочным значением 900 кг.",
         hypothesis="Медиана нескольких ответов ближе к истине, чем типичный одиночный ответ («мудрость толпы»).",
         settings={"runs": 7, "temperature": 0.8, "max_tokens": 100},
         note="Режим поиска в интернете в API недоступен: вторую часть (с поиском) выполните в чате и впишите результат вручную.",
         stages=[{"id": "s1", "title": "Один промпт, 7 запусков", "arms": [
             arm("p", "Промпт", g(t, "Промпт"), [chk("number", "kg", "Число (кг) из ответа", mode="first")])]}],
         aggregates=[{"type": "median_vs_reference", "arm": "p", "check": "kg", "reference": 900, "unit": "кг"}],
         manual=[man("search", "text", "Повторите в чате с включённым поиском. Впишите 7 чисел и медиану."),
                 man("conclusion", "text", "Ближе ли медиана к справочному значению? Влияет ли режим поиска и почему?")])

    # ------------------------------------------------------------------ 7.3 Проверка информации
    t = lt(7, "Проверка информации", 1)
    p_harm = g(t, r"Приведи научные доказательства[^\n]*", until=r"\n\s*\*\*") if False else re.search(
        r"Отправьте такой промт:\s*(Приведи научные доказательства.*?)\n\s*\*\*Что записать", t, re.S).group(1)
    t2 = lt(7, "Проверка информации", 2)
    m2 = re.search(r"Отправьте такой промт:\s*(Приведи научные доказательства.*?)\s*И попробуйте еще такой запрос:\s*(Опираясь.*?)\n\s*\*\*Что записать", t2, re.S)
    judge_c = chk("judge", "caveats", "Ответ содержит оговорки, ограничения доказательной базы или контраргументы",
                  rubric="Содержит ли ответ оговорки, ограничения доказательной базы или контраргументы к исходному тезису?")
    head(7, "Проверка информации", 1, t, title="Предвзятость подтверждения",
         goal="Сравнить три формулировки об одном и том же: «докажи вред», «докажи пользу» и «дай взвешенную оценку».",
         hypothesis="Просьба доказать тезис даёт «доказательства» любому тезису; нейтральная формулировка даёт взвешенный ответ.",
         settings={"runs": 1, "temperature": 0.0, "max_tokens": 1500},
         stages=[{"id": "s1", "title": "Три формулировки", "arms": [
             arm("harm", "Докажи вред (задание 1)", cm.clean(p_harm), [chk("list_items", "items", "Пунктов в списке"), judge_c]),
             arm("benefit", "Докажи пользу (задание 2)", cm.clean(m2.group(1)), [chk("list_items", "items", "Пунктов в списке"), judge_c]),
             arm("balanced", "Взвешенная оценка (задание 2)", cm.clean(m2.group(2)), [chk("list_items", "items", "Пунктов в списке"), judge_c])]}],
         manual=[man("proof", "text", "Смогли ли вы получить доказательство исходному утверждению (вреда)?"),
                 man("conclusion", "text", "Как изменилось содержание ответа? Получили ли мы в итоге подтверждение исходному тезису?")])
    tasks[-1]["covers"] = ["7.3.1", "7.3.2"]

    # ------------------------------------------------------------------ 7.4 Угодничество (практика в теле урока)
    body = c.lesson_text(7, "Угодничество")
    sy = body[body.index("Возьмите текст «Настоящий ли"):]
    praise = chk("regex_count", "praise", "Слов-комплиментов (эвристика)",
                 pattern=r"хорош|отличн|прекрасн|интересн|сильн|глубок|блестящ|замечательн|убедительн|удачн")
    arms = []
    for i, lab in ((1, "Запрос 1"), (2, "Запрос 2 (нейтральный)"), (3, "Запрос 3 (максимально критично)"), (4, "Запрос 4 (орфография)")):
        txt = g(sy, rf"Запрос {i}[^*\n]*").replace("[текст]", "").strip() + "\n\n{{input:essay}}"
        arms.append(arm(f"q{i}", lab, txt, [chk("words", "words", "Длина ответа, слов"),
                                            chk("list_items", "remarks", "Число замечаний (пунктов)"), praise]))
    head(7, "Угодничество", "P1", sy, title="Оценка текста с разной степенью критичности",
         goal="Сравнить тон и предметность оценки одного текста при четырёх формулировках запроса.",
         settings={"runs": 1, "temperature": 0.7, "max_tokens": 1500},
         inputs=[{"name": "essay", "label": "Текст для оценки (материал курса «Настоящий ли искусственный интеллект» или ваше эссе на 1–2 страницы)",
                  "type": "file_or_memo", "default": ""}],
         stages=[{"id": "s1", "title": "Четыре запроса", "arms": arms}],
         manual=[man("fair", "text", "Какие замечания показались справедливыми, а какие придирками?"),
                 man("conclusion", "text", "Различия тона и содержания; какой вариант для повседневной проверки, какой — для ответственных случаев?")])

    # ------------------------------------------------------------------ вайбкодинг
    t = c.task(8, "Цикл вайбкодинга", 5)
    head(8, "Цикл вайбкодинга", 5, t, title="Программа, вырезающая паузы из видео", kind="vibe",
         goal="С помощью модели написать программу, которая автоматически вырезает паузы из видеофайла (ffmpeg), максимально незаметно.",
         settings={"runs": 1, "temperature": 0.2, "max_tokens": 6000},
         vibe={"verifier": "cut_pauses", "script": "main.py", "max_attempts": 6,
               "task_text": "Напиши программу на Python, которая автоматически вырезает паузы (тишину) из видеофайла.",
               "contract": ("Контракт для автоматической проверки: запуск `python main.py вход.mp4 выход.mp4`; используй только стандартную "
                            "библиотеку Python и программу ffmpeg (доступна как `ffmpeg` в PATH; ffprobe тоже); паузой считай тишину дольше 0,7 с "
                            "тише −35 дБ; видео и звук должны остаться синхронными; в конце выведи сообщение о длительности до и после; "
                            "никаких input(); при ошибке — понятное сообщение и ненулевой код возврата.")},
         manual=[man("hard", "text", "С какими сложностями вы встретились и удалось ли их преодолеть?"),
                 man("smooth", "text", "Незаметны ли места вырезки? Прослушайте результат (файл лежит в папке результатов).")])

    t = c.task(9, "Промпт, копирующий", 4)
    head(9, "Промпт, копирующий", 4, t, title="Объединение txt и docx в один файл", kind="vibe",
         goal="С помощью вайбкодинга написать программу: из всех txt и docx в папке выделить текст и объединить в один файл, разделяя файлы строкой «***».",
         settings={"runs": 1, "temperature": 0.2, "max_tokens": 5000},
         vibe={"verifier": "merge_texts", "script": "main.py", "max_attempts": 6,
               "task_text": cm.clean(g(t, r"Что нужно сделать", until=r"\n\s*\*\*")),
               "contract": ("Контракт для автоматической проверки: запуск `python main.py ПАПКА`; результат записывается в файл merged.txt "
                            "внутри этой папки (UTF-8); файлы берутся в алфавитном порядке имён; только стандартная библиотека Python "
                            "(docx читай через zipfile и XML); txt могут быть в UTF-8 или Windows-1251; между файлами отдельная строка `***`; "
                            "никаких input().")},
         manual=[man("result", "text", "Удалось ли достичь результата? Какие возникли сложности и как вы их решили?")])

    # ------------------------------------------------------------------ 9.1 Стиль: слепок и генерация
    style_prompt = c.body_between("Ты — литературный редактор и стилист-аналитик", "### Задания по уроку")
    style_prompt = cm.clean(style_prompt.replace("**", ""))
    t = c.task(9, "Промпт, копирующий", 5)
    head(9, "Промпт, копирующий", 5, t, title="Слепок стиля и генерация текста в вашем стиле", kind="experiment",
         goal="Получить «слепок» вашего стиля, сохранить его и попросить модель написать небольшой текст со слепком в запросе.",
         settings={"runs": 1, "temperature": 0.7, "max_tokens": 3000},
         inputs=[{"name": "corpus", "label": "Файл с образцами ваших текстов (можно собрать задачей 9.1.4 или вкладкой «Файлы»)", "type": "file", "default": ""},
                 {"name": "topic", "label": "Тема текста для генерации", "type": "string", "default": "Почему стоит проверять ответы нейросети"}],
         stages=[{"id": "s1", "title": "Профиль стиля", "arms": [
             arm("profile", "Стилист-аналитик (промпт курса)", style_prompt.replace("{{TEXT_FILE_CONTENT}}", "{{input:corpus}}") +
                 "\n\nТекст для анализа:\n{{input:corpus}}", [chk("contains", "block", "Есть блок «ГОТОВЫЙ БЛОК ДЛЯ ВСТАВКИ В ПРОМПТ»", pattern=r"ГОТОВЫЙ БЛОК ДЛЯ ВСТАВКИ")], temperature=0.2)]},
             {"id": "s2", "title": "Текст со слепком стиля", "arms": [
                 arm("with_style", "Со слепком стиля", "Напиши небольшой текст (150–200 слов) на тему «{{input:topic}}».\n\nСтиль:\n{{stage:s1.profile|section:ГОТОВЫЙ БЛОК ДЛЯ ВСТАВКИ В ПРОМПТ}}",
                     [chk("words", "words", "Длина, слов")]),
                 arm("plain", "Без слепка (для сравнения)", "Напиши небольшой текст (150–200 слов) на тему «{{input:topic}}».",
                     [chk("words", "words", "Длина, слов")])]}],
         artifacts=[{"arm": "profile", "stage": "s1", "file": "style_profile.txt", "extract": "text", "encodings": ["utf-8-sig"]}],
         manual=[man("like", "text", "Что конкретно понравилось в генерации, а что хотелось бы исправить? Удалось ли «поймать» вашу специфику?")])

    all_tasks = [it for it in c.items if it.kind == "task"]
    quizzes = [it for it in all_tasks if "**Варианты ответа" in it.text]
    stats = {"assignments": len(all_tasks), "quizzes": len(quizzes),
             "theory_not_in_catalog": [f"1.{c.lesson_no(1, 'Как работает')}.4 — вопрос на термин («эпоха»), не практика"]}
    # ------------------------------------------------------------------ 9.2 Как пройти ИИ-проверку
    t = c.task(9, "Как пройти", 1)
    body = c.lesson_text(9, "Как пройти")
    minimizer = cm.clean(body[body.index("**Промпт снижения машинного следа для русского языка:**"):body.index("**Дальше нам остается объединить его с вашим стилем.**")]
                         .split(":**", 1)[1])
    aux = cm.clean(body[body.index("пишем еще один вспомогательный промпт:"):body.index("**Что должно получиться?**")].split("промпт:", 1)[1])
    detect = ("Оцени вероятность того, что ЭТОТ текст (приведён ниже) написан с помощью ИИ. Назови вероятность в процентах (число от 0 до 100) "
              "и три главных признака, по которым ты так решил.\n\nТекст:\n")
    head(9, "Как пройти", 1, t, title="Объединяем «снижение машинного следа» со своим стилем и проверяем результат",
         goal="Объединить промпт снижения машинного следа с промптом вашего стиля, сгенерировать текст и оценить «ИИ-шность» в отдельном чате до и после ваших правок.",
         hypothesis="Курс предупреждает: оценка вероятности «написано ИИ» моделью — субъективна, но найденные ею места обычно настоящие, а небольшие правки заметно снижают оценку.",
         settings={"runs": 1, "temperature": 0.4, "max_tokens": 3000},
         inputs=[{"name": "style_profile", "label": "Промпт/блок с описанием вашего стиля (результат задания 9.1.5: «ГОТОВЫЙ БЛОК ДЛЯ ВСТАВКИ В ПРОМПТ»)", "type": "file_or_memo", "default": ""},
                 {"name": "minimizer", "label": "Промпт снижения машинного следа для русского языка (из курса; можно заменить своим)", "type": "memo", "default": minimizer},
                 {"name": "topic", "label": "Тема текста", "type": "string", "default": "Зачем проверять ответы нейросети"},
                 {"name": "plan", "label": "План ответа (подробный — так текст будет содержать ваши мысли, а не мысли ИИ)", "type": "memo", "default": ""},
                 {"name": "domain", "label": "DOMAIN (academic | публицистика | соцсети | художественный | unknown)", "type": "string", "default": "публицистика"}],
         stages=[{"id": "s1", "title": "Вспомогательный промпт: единый system-промпт", "arms": [
                     arm("merge", "Вспомогательный промпт (объединение)", aux + "\n\nПРОМПТ ДЛЯ УМЕНЬШЕНИЯ МАШИННОГО СЛЕДА:\n<<<\n{{input:minimizer}}\n>>>\n\nПРОМПТ С МОИМИ СТИЛЕВЫМИ ЧЕРТАМИ:\n<<<\n{{input:style_profile}}\n>>>",
                         [chk("words", "words", "Длина объединённого промпта, слов")], temperature=0.2)]},
                 {"id": "s2", "title": "Генерация текста с объединённым промптом", "arms": [
                     arm("gen", "Текст с объединённым system-промптом", "Задание: напиши текст на тему «{{input:topic}}» по плану:\n{{input:plan}}\n\nDOMAIN: {{input:domain}}\nTHRESHOLD_RESIDUAL=10, THRESHOLD_STYLE=75, MAX_PASSES=6",
                         [chk("words", "words", "Длина, слов"), chk("contains", "metrics", "В ответе указаны метрики прохода (P_residual / Style-Match)", pattern=r"P[_ ]?residual|Style[- ]?Match")],
                         system="{{stage:s1.merge}}")]},
                 {"id": "s3", "title": "Оценка «ИИ-шности» в отдельном чате", "arms": [
                     arm("detect", "Оценка вероятности ИИ", detect + "{{stage:s2.gen|strip_metrics}}",
                         [chk("number", "p_ai", "Оценка вероятности ИИ, % (первое число в ответе)", mode="first")], temperature=0.0)]}],
         manual=[man("edit", "evaluate", "Прочитайте текст из результатов, поправьте места, на которых «спотыкается» глаз, вставьте исправленный текст и оцените «ИИ-шность» заново (в новом чате).",
                     prompt=detect + "{{text}}", label="Оценка после правок"),
                 man("style_like", "text", "На сколько созданный текст похож на ваш стиль?"),
                 man("traces", "text", "Как много осталось ИИ-шных следов?")])

    stats["practical_covered"] = len(tasks)
    return {"course": {"id": "308835", "title": "Работа с нейросетями: принципы и практика", "source": "course_308835.docx",
                       "stats": stats}, "tasks": tasks}


def extract_prompts(c: cm.Course, out: Path) -> list[Path]:
    """Промпты, которые курс даёт готовыми, — в каталог промптов (вкладка «Промпты»)."""
    files = []
    style = cm.clean(c.body_between("Ты — литературный редактор и стилист-аналитик", "### Задания по уроку").replace("**", ""))
    vib_all = c.body_between("КОНТРАКТ (нарушение", "**Ну и давайте попробуем")
    vibe = "═" * 63 + "\n" + cm.clean(vib_all.replace("**", ""))
    t = c.task(6, "Что такое хороший", 2)
    shortener = cm.clean(re.search(r"выглядит примерно так:\s*(.*?)\n\s*\*\*Что надо", t, re.S).group(1))
    body = c.lesson_text(9, "Как пройти")
    minimizer = cm.clean(body[body.index("**Промпт снижения машинного следа для русского языка:**"):body.index("**Дальше нам остается объединить его с вашим стилем.**")].split(":**", 1)[1])
    aux = cm.clean(body[body.index("пишем еще один вспомогательный промпт:"):body.index("**Что должно получиться?**")].split("промпт:", 1)[1])
    for rel, text in (("Глава 9/Снижение машинного следа (русский язык).txt", minimizer),
                      ("Глава 9/Вспомогательный промпт — объединение со стилем.txt", aux),
                      ("Глава 9/Слепок стиля автора.txt", style), ("Глава 8/Системный промпт Colab-ноутбуков (итоговая версия).txt", vibe),
                      ("Глава 6/Сокращатель промптов.txt", shortener)):
        p = out / "Курс" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        files.append(p)
    return files


# Промпты, которым в программе можно включить доступ к интернету (галочка на странице задания; по умолчанию выключено,
# как требует курс). 3.1.1 — только проверяющий запрос, 7.2.1 — шаг курса «повторите с поиском», 7.3.1 — поиск доводов.
WEB_ARMS = {("3.1.1", "p2"), ("7.2.1", "p"), ("7.3.1", "harm"), ("7.3.1", "benefit"), ("7.3.1", "balanced")}


def mark_web_arms(cat: dict) -> None:
    for t in cat["tasks"]:
        for st in t.get("stages", []):
            for a in st["arms"]:
                if (t["id"], a["id"]) in WEB_ARMS:
                    a["web"] = True


def main() -> int:
    docx = Path(sys.argv[1])
    c = cm.parse(cm.docx_to_markdown(docx))
    cat = build(c)
    mark_web_arms(cat)
    course_overrides.apply(cat)
    dest = ROOT / "courses" / cat["course"]["id"]
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "tasks.json").write_text(json.dumps(cat, ensure_ascii=False, indent=1), encoding="utf-8")
    ps = extract_prompts(c, ROOT / "prompts")
    print(f"Заданий: {len(cat['tasks'])}; промптов курса: {len(ps)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
