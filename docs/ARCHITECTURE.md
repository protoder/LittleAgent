# LittleAgent — архитектура и интерфейсы модулей

Документ написан на этапе 1 и обновляется по ходу работы. Состояние реализации — в `docs/PROGRESS.md`.

## Принцип

Вся логика лежит в пакете `littleagent/` **без зависимости от tkinter** и покрыта тестами.
Пакет `littleagent/gui/` — тонкий слой: формы, фоновые задачи (`gui/tasks.py`), вызовы ядра.
Лаунчер (`launcher/`) использует только стандартную библиотеку и не импортирует `littleagent`.

## Дерево проекта

```
LittleAgent/
  version.py                 версия (единственное место)
  main.py                    точка входа основной программы
  build.py                   сборка PyInstaller (лаунчер + app onedir + встроенный Python)
  requirements.txt / requirements-dev.txt
  launcher/                  ТОЛЬКО stdlib
    launcher.py              main(): применить start/ -> app/, запустить app/LittleAgent.exe
    apply.py                 apply_start_dir(): копирование с резервной копией и откатом
    manifest.py              verify_manifest(): Ed25519 + SHA-256
    ed25519.py               чистый Python (RFC 8032): sign/verify/publickey
    pubkey.py                вшитый публичный ключ
  littleagent/
    paths.py                 base_dir(), start_dir(), app_dir(), data_dir() ...
    settings.py              Settings (JSON, атомарная запись)
    logsetup.py              логирование с ротацией и маскированием ключей
    secrets.py               SecretStore (Windows Credential Manager через ctypes)
    netio.py                 тонкая обёртка urllib: запросы, multipart, понятные ошибки
    errors.py                иерархия понятных пользователю ошибок
    textenc.py               определение кодировки русского текста
    bom.py                   автодобавление BOM
    bundler.py               сборка/разборка файлов в один текст
    web.py                   поиск (DuckDuckGo/Википедия) и чтение страниц, защита адресов
    webagent.py              режим «Доступ к интернету» для любой модели: цикл <search>/<open>, системный промпт режима
    prompts.py               каталог промптов, переменные, версии, оценщик, управление каталогом (создать/переименовать/удалить с копией в deleted_prompts)
    series.py                серии запусков, сохранение результатов
    ads.py                   загрузка рекламы, ротатор, очередь кликов
    updater.py               клиент автообновления (скачивание в start/)
    tools_dl.py              поиск/скачивание ffmpeg и pandoc в tools/
    transcribe.py            Transcriber (ABC) + ProxyAPI Whisper
    convert.py               Markdown -> DOCX/PDF
    pyrunner.py              venv, запуск, тесты; встроенный Python
    services.py              Services: настройки, ключи, реестр моделей, фабрики (без GUI)
    geometry.py              расчёт положения/размера окон (без tkinter, тестируется)
    models/                  base.py, registry (__init__), gigachat.py, proxyapi.py
    practicum/               catalog, engine, checks, report, artifacts, vibe, runners, text_tools (задания курса)
    gui/                     app.py, banner.py, common.py, dialogs.py, tasks.py,
                             tab_request.py, tab_prompts.py, tab_practicum.py, tab_media.py, tab_text.py, tab_python.py
  tests/                     unittest-совместимые (запускаются и pytest)
  docs/                      ARCHITECTURE.md, PROGRESS.md
```

## Ключевые интерфейсы

```python
# models/base.py
@dataclass
class ChatResult: text: str; tokens: int | None
class BaseModel(ABC):
    provider_id: str; title: str; key_label: str; known_models: list[str]; default_model: str
    def __init__(self, api_key: str, model: str, *, options: dict | None = None, cancel: Event | None = None)
    @abstractmethod
    def chat(self, system: str, user: str, temperature: float, max_tokens: int) -> ChatResult
# models/__init__.py:  discover() -> dict[provider_id, type[BaseModel]]   (pkgutil, без правки кода)

# prompts.py
load_catalog(root) -> CatalogNode;   parse_variables(text) -> list[Variable];   render(text, values) -> str
run_check(script, answers, timeout) -> CheckResult
create_folder / rename_folder / delete_folder(root, ..., trash_root);  create_prompt / rename_prompt / delete_prompt;  find_prompt(folder, name)

# series.py
run_series(jobs, call, workers, on_result, cancel) -> list[RunResult];   save_results(...)

# bundler.py
assemble(sources, masks, out_path, split_kb, root=None) -> AssembleReport;  # root — исходная папка: заголовки с относительными путями
  parse_bundle(first_part) -> list[Entry]
plan_extract(entries, mode, dest) -> list[PlannedFile];  write_plan(plan, overwrite) -> WriteReport

# ads.py
sync_ads(url, cache_dir, cancel) ; AdRotator(ads, clock, rng, interval) ; ClickQueue(path).flush(sender)

# transcribe.py
class Transcriber(ABC): def transcribe(self, audio_path, language, cancel, progress) -> str
```

## Потоки

GUI-поток ничего не блокирует. `gui/tasks.py: BackgroundTask` запускает функцию в потоке,
передаёт ей `cancel: threading.Event` и `progress(done, total, message)`, результат/ошибка возвращаются
в GUI через очередь и `root.after`. Кнопка «Отмена» ставит событие.

## Лаунчер и обновления

```
сервер отдаёт update.json = {"manifest": {...}, "signature": "<base64 Ed25519>"}
manifest = {"version": "1.2.0", "base_url": "https://.../files/",
            "files": [{"path": "относительный путь внутри app/", "sha256": "...", "size": N}]}
подпись — по каноническому JSON манифеста (sort_keys, separators=(",",":"), ensure_ascii=False, utf-8)
app:      скачивает в start/.download/ -> проверка SHA-256 и подписи -> перенос в start/ -> последним пишет start/update.json
launcher: проверка (если есть update.json) -> копия в app/ с бэкапом в data/backup/<время>/ -> откат при ошибке
          -> очистка start/ -> запуск app/LittleAgent.exe
```

## Что изменилось по сравнению с первоначальным планом
* HTTP-слой назван `netio.py` (имя `http.py` затеняло бы стандартный модуль).
* `launcher_entry.py` — точка входа PyInstaller для лаунчера (пакетные импорты `launcher.*`).
* `main.py --selftest` — проверка собранного exe без GUI (используется `build.py`).
* Фоновые задачи: `UiBridge` (очередь + опрос из главного потока), `BackgroundTask`, `TaskBar` (прогресс + «Отмена»).
* Модели можно добавлять и без пересборки: файлы `*.py` в `models_ext/` рядом с программой подхватываются реестром.
