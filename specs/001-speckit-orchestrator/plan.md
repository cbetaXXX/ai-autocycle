# Implementation Plan: Speckit Orchestrator

**Branch**: `001-speckit-orchestrator` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md)

**Note**: This plan is produced by the `/speckit.plan` command and describes the
implementation design for `speckit-orchestrator`.

## Summary

`speckit-orchestrator` — отдельный Python CLI для последовательного ночного
выполнения задач из `tasks.md` (spec-kit) через OpenCode. Один запуск создаёт
изолированный `git worktree`, проводит каждую задачу через router → executor →
gates → reviewer, коммитит только `approved`-задачи вместе с отметкой `[x]` в
`tasks.md`, а для `denied`/ошибок сохраняет доказательства в `rejected.json`,
`state.json` и `RUN_REPORT.md`.

Реализация намеренно плоская: профильные модули без подпакетов, стандартная
библиотека Python, без сервисного слоя, DI-контейнеров, плагинов и
дополнительных абстракций. Приватные хелперы вынесены в `cli_support.py`,
`dependencies.py` и `schema_primitives.py`, чтобы соблюсти цель ≤ 500 строк без
изменения публичных импортов. Внешние зависимости — только уже установленные
`git` и `opencode` CLI; секреты читаются исключительно из переменных окружения.

**Важное расхождение по лицензии**: в запросе на план указано `LICENSE (MIT)`, но
действующий `LICENSE` репозитория — GPL-3.0, и конституция проекта требует
GPL-3.0. Этот план сохраняет `LICENSE` без изменений (GPL-3.0). Переход на MIT
требует отдельного MAJOR-изменения конституции и последующего изменения
лицензии; до этого MIT в проекте не используется.

## Technical Context

**Language/Version**: Python 3.11+ (используются только возможности стандартной
библиотеки).

**Primary Dependencies**: runtime-зависимостей нет. Внешние исполняемые файлы:
`git` и `opencode` в `PATH`. Для тестов — `unittest`, `unittest.mock`,
`tempfile`, `subprocess` из стандартной библиотеки. `jsonschema`, `pytest`,
`click`/`typer`, `pydantic` не добавляются.

**Storage**: файлы в каталоге состояния прогона (по умолчанию
`.speckit-orchestrator/` в корне репозитория): `state.json`, `rejected.json`,
`RUN_REPORT.md`; рабочая копия задач — `tasks.md` внутри `git worktree`.
Базы данных и внешнего хранилища нет.

**Testing**: `python -m unittest discover -s tests -v`. 8 тестовых модулей,
включая `tests/test_state_machine.py` и `tests/test_regressions.py`: unit-тесты
с моками CLI/процессов, интеграционные сценарии на временных git-репозиториях и
регрессии контрактов, документации и бюджетов размера.

**Target Platform**: кроссплатформенный CLI (Linux, macOS, Windows) при
установленных `git` и `opencode`; корректное завершение дерева процессов на
POSIX и Windows.

**Project Type**: одиночный CLI-инструмент (single project, `src/`-layout).

**Performance Goals**: одна задача и один вызов OpenCode одновременно;
накладные расходы оркестратора вне вызовов OpenCode и gate-команд — менее 1
секунды на задачу; пакет до 100 задач без накопления состояния в памяти.

**Constraints**: строгий JSON без дополнительных полей; жёсткий лимит 800 строк
на написанный вручную файл (цель 500); изменения только в `scope_files`;
секреты только через env; атомарные записи JSON/Markdown; таймаут на каждый
вызов OpenCode и каждую gate-команду; отсутствие правил аудио-проекта; GPL-3.0.

**Scale/Scope**: один репозиторий, один активный worktree прогона,
последовательная обработка задач; 9 профильных модулей в `src/orchestrator/`,
8 тестовых модулей в `tests/` (включая `tests/test_state_machine.py` и
`tests/test_regressions.py`), пример конфигурации и README.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

### Pre-Phase 0

| Принцип / ограничение конституции | Проверка | Статус |
|---|---|---|
| Отдельный Python CLI, задачи из `tasks.md`, 3 роли, изолированный `git worktree` | `cli.py` + `runner_opencode.py` + worktree-хелперы в `gates.py`; задачи только из `spec_bridge.py` | PASS |
| Изменения только в `scope_files`, откат при нарушении | `gates.py` проверяет staged diff относительно базовой точки; `denied` вызывает `git reset --hard` + `git clean -fd`; gate-команды исполняются только как argv без shell | PASS |
| Без самовольных зависимостей | Только stdlib; внешние `git`/`opencode` уже требуются условиями задачи; `dependencies.py` извлекает и сверяет новые пакеты с `dependencies.approved` + текстом задачи, а `gates.py` выдаёт `unapproved_dependency` | PASS |
| Секреты только через env | `config.json` без секретов; `.env.example` без значений; добавлен gate-сканер секретов в diff | PASS |
| Нет правил аудио-проекта | В коде и тестах аудио-домен не зашит; `gates.py` содержит только опциональный гейт `gates.audio_domain` (по умолчанию `enabled: false`), маркеры передаются через конфиг/фикстуры | PASS |
| Вердикты только `approved`/`again`/`denied` | `schemas.py` валидирует reviewer JSON со строгим полем `verdict`; поле `status` запрещено; невалидный ответ → `denied`/`invalid_review` | PASS |
| Лимиты `max_again`/`max_denied`, `rejected.json` | `config.json`/CLI задают глобальные лимиты до старта; router только сужает их; главный цикл в `cli.py` ведёт накопительные счётчики; `state_store.py` атомарно добавляет записи с diff, gate_log, last_prompt | PASS |
| Обязательные тесты | `test_spec_bridge.py`, `test_schemas.py`, `test_gates.py`, `test_runner_opencode.py`, `test_state_store.py`, `test_cli_flow.py`, `test_state_machine.py` покрывают все обязательные группы, включая лимиты, router invalid JSON, STOP из подкаталога и внутреннее исключение | PASS |
| Лимит файла 500–800 строк | `cli.py`, `schemas.py`, `gates.py` разгружены до цели ≤ 500; профильные хелперы также ≤ 500; жёсткий максимум 800 проверяется регрессионным тестом | PASS |
| GPL-3.0 | `LICENSE` остаётся GPL-3.0; запрос MIT не выполняется без поправки конституции | PASS |

Нарушений, требующих обоснования в Complexity Tracking, нет.

### Post-Phase 1

После проектирования контрактов, модели данных и quickstart проверка повторена:
все принципы по-прежнему соблюдены. Контракты reviewer/router, схема состояния и
отказной очереди соответствуют конституции; `LICENSE` не меняется; новых
зависимостей и абстракций не появилось. **PASS**.

## Project Structure

### Documentation (this feature)

```text
specs/001-speckit-orchestrator/
├── plan.md              # Этот файл
├── research.md          # Phase 0: решения и альтернативы
├── data-model.md        # Phase 1: сущности, поля, переходы состояний
├── quickstart.md        # Phase 1: сценарии проверки
├── contracts/
│   ├── cli.md           # Команды run/status/retry-rejected, флаги, коды возврата
│   ├── router.schema.json
│   ├── reviewer.schema.json
│   ├── state.schema.json
│   └── rejected.schema.json
├── checklists/
│   └── requirements.md  # Создан на этапе /speckit.specify
└── tasks.md             # Phase 2 (/speckit.tasks) — не создаётся этим планом
```

### Source Code (repository root)

```text
pyproject.toml                     # Минимальная упаковка, console script, без runtime-зависимостей
README.md                          # Установка, запуск, конфиг, артефакты, безопасность, GPL-3.0
LICENSE                            # Существующий GPL-3.0, не изменяется
.env.example                       # Имена env-переменных без значений и секретов
config.example.json                # Пример моделей/роутинга/таймаута без ключей и локальных путей
src/
└── orchestrator/
    ├── __init__.py                # Версия пакета
    ├── __main__.py                # python -m orchestrator → cli.main()
    ├── cli.py                     # run/status/retry-rejected, главный цикл задач
    ├── cli_support.py             # argparse, пути, status и начальный RunState
    ├── spec_bridge.py             # tasks.md: парсинг, обновление [x], выжимка constitution.md
    ├── schemas.py                 # Модели и валидаторы router/reviewer/state/rejected/config
    ├── schema_primitives.py       # Общие строгие JSON-примитивы и SchemaError
    ├── runner_opencode.py         # subprocess-раннер, таймаут, дерево процессов, retry 429
    ├── dependencies.py            # Детерминированный разбор manifest/lock-файлов
    ├── gates.py                   # worktree/commit/rollback, scope check, gate-команды
    └── state_store.py             # Атомарные state.json, rejected.json, RUN_REPORT.md
tests/
├── helpers.py                     # Временный git-репозиторий, фабрики JSON, моки OpenCode
├── test_spec_bridge.py
├── test_schemas.py
├── test_runner_opencode.py
├── test_gates.py
├── test_state_store.py
├── test_cli_flow.py
├── test_state_machine.py          # Отдельные unit-тесты конечного автомата и лимитов
└── test_regressions.py            # Пути, чек-лист, worktree docs и размер модулей
```

**Structure Decision**: выбран single-project `src/`-layout. Все модули лежат
непосредственно в `src/orchestrator/`; подпакетов, слоёв `domain/application/
infrastructure`, интерфейсов и реестров нет. `gates.py` содержит git-хелперы
(worktree, staged diff, rollback, commit) и запуск gate-команд, а формат-specific
разбор зависимостей находится в `dependencies.py`. `cli_support.py` и
`schema_primitives.py` содержат только приватные хелперы соответствующих
контрактов; `cli.py`, `gates.py` и `schemas.py` сохраняют прежние публичные
импорты. `runner_opencode.py` предоставляет один низкоуровневый `run_process`,
который используют и OpenCode, и gate-команды, и git-вызовы, чтобы таймаут и
завершение дерева процессов были реализованы в одном месте.

### Module Responsibilities and Size Budget

| Файл | Ответственность | Бюджет строк |
|---|---|---|
| `cli.py` | `run`/`retry-rejected`, выбор задач, главный цикл, STOP-check, обработка вердиктов, коды возврата | ≤ 500 |
| `cli_support.py` | Парсинг аргументов, нормализация путей, read-only `status`, начальный `RunState`, redaction | ≤ 300 |
| `spec_bridge.py` | `Task`, парсинг `- [ ]`/`- [x]`, сохранение порядка/переводов строк, замена только нужного маркера, детерминированная выжимка конституции | ≤ 250 |
| `schemas.py` | `RouterDecision`, `ReviewerDecision`, `Config`, строгие валидаторы контрактов | ≤ 450 |
| `schema_primitives.py` | `SchemaError`, общие проверки типов/ключей/путей, парсинг только «сырого» JSON | ≤ 250 |
| `runner_opencode.py` | `ProcessResult`, `run_process`, `run_opencode`, таймаут, kill tree, классификация 429/таймаута/падения, 3 попытки | ≤ 260 |
| `dependencies.py` | Извлечение и нормализация пакетов из всех поддерживаемых manifest/lock-форматов | ≤ 350 |
| `gates.py` | `create_worktree`, staging, scope/secrets/line-limit, `run_gate_commands`, rollback/commit, единый gate-пайплайн | ≤ 400 |
| `state_store.py` | Атомарная запись, валидация существующих файлов, `append_rejected`, рендер `RUN_REPORT.md` | ≤ 260 |
| `tests/*.py` | Обязательные unit/integration/regression-сценарии | без жёсткого лимита |

Если модуль приближается к 500 строкам, приватные хелперы выносятся в профильный
модуль без смены публичных импортов. Жёсткий предел 800 и цель 500 для трёх
исходно превышенных модулей закреплены в `tests/test_regressions.py`.

## Implementation Plan

1. **Каркас проекта и документация**
   - `pyproject.toml`: Python `>=3.11`, console script
     `speckit-orchestrator = orchestrator.cli:main`, без runtime-зависимостей.
   - `README.md`: установка, требования (`git`, `opencode`), примеры `run`,
     `status`, `retry-rejected`, описание артефактов и кодов возврата, политика
     секретов, лицензия GPL-3.0; трассировка FR-041 (готовность к публикации на
     GitHub).
   - `config.example.json`, `.env.example`, `.gitignore`; `LICENSE` остаётся
     GPL-3.0 (FR-041).
   - `__init__.py`, `__main__.py`.

2. **`spec_bridge.py`**
   - `parse_tasks(path)` возвращает `Task(id, line_index, title, checked)`.
   - ID: spec-kit `T\d{3,}` из строки, иначе `task-<номер>`.
   - `mark_task_done(path, task_id)` заменяет ровно `- [ ]` на `- [x]` в нужной
     строке, сохраняя остальной текст, кодировку UTF-8 и переводы строк.
   - `build_constitution_digest(path)` убирает HTML-комментарии, примеры и
     обоснования, сохраняя все `NON-NEGOTIABLE`-правила, запреты, лимиты и
     governance; если обязательные правила не извлечены — ошибка входа.

3. **`schemas.py`, `schema_primitives.py` и контракты**
   - Общие примитивы валидации вынесены в `schema_primitives.py`; публичные
     `SchemaError` и `parse_json_object` по-прежнему импортируются из `schemas.py`.
   - Строгие валидаторы без внешних библиотек: точный набор ключей, типы
     (`bool` не считается `int`), `enum`, `minLength`, `minimum`, запрет
     `NaN`/`Infinity` при `json.loads`.
   - `parse_json_object(text)` принимает только «сырой» JSON-объект; Markdown-
     fences и поясняющий текст вокруг JSON считаются невалидным ответом.
   - Config: `models.router`, `routes`, `limits.max_again`, `limits.max_denied`,
     `timeout_seconds`, `opencode_bin`, `worktree`, `state_dir`; опциональные
     `dependencies.approved` (по умолчанию `[]`), `gates.audio_domain.enabled`
     (по умолчанию `false`) и `gates.audio_domain.markers` (по умолчанию `[]`,
     обязателен непустой список при `enabled: true`); fallback-поля
     `models.executor`, `models.reviewer`, `routing.default` запрещены.
   - Router: `executor`, `reviewer`, `gate`, `scope_files`, `max_again`,
     `max_denied`; `executor`/`reviewer` — строго ключи `config.routes` без
     fallback; `gate` — непустой массив непустых argv-массивов (строки и shell
     запрещены); `max_again`/`max_denied` только сужают глобальные лимиты и
     ранее зафиксированные эффективные лимиты задачи; безопасные относительные
     `scope_files` без `..` и абсолютных путей.
   - Reviewer: строго `verdict`, `fix_prompt`, `reason` с условными правилами:
     `reason` непустой всегда; `fix_prompt` непустой только при `again`, пустой
     при `approved`/`denied`; поле `status` запрещено.
   - `validate_state`, `validate_rejected`, `validate_config` используются перед
     записью и при чтении существующих файлов; `RunState.run_options` хранит
     глобальные `max_again`/`max_denied`. Все шесть path-полей state
     (`repo_root`, `worktree_path`, `tasks_path`, `config_path`,
     `constitution_path`, `stop_file`) обязаны быть абсолютными.

4. **`runner_opencode.py`**
   - `run_process(argv, cwd, timeout, env=None)` запускает процесс без `shell=True`,
     захватывает stdout/stderr, при таймауте завершает дерево процессов
     (`start_new_session` + `killpg` на POSIX; `taskkill /T /F` на Windows).
   - `run_opencode(binary, model, prompt, cwd, timeout)` вызывает
     `opencode run --standalone --archived --auto --model <model>` и передаёт
     prompt через stdin, не помещая его в лимитированную командную строку.
   - Классификация: `429`/`rate limit` по выводу/коду, `timeout`,
     `opencode_crash`; всего не более 3 попыток; экспоненциальная задержка,
     `Retry-After` учитывается, если присутствует.
   - Возвращается `ProcessResult`; решение об остановке/откате принимает
     `cli.py`, а не раннер.

5. **`gates.py` и `dependencies.py`**
   - `dependencies.py` инкапсулирует формат-specific разбор манифестов;
     `gates.check_dependencies` сохраняет прежний API и `GateViolation`.
   - `create_worktree(repo_root, path, branch, base_ref)` через
     `git worktree add -b`; существующие path/branch — ошибка до изменений.
   - После работы executor: `git add -A`; `staged_paths(baseline)` через
     `git diff --cached --name-only --no-renames <baseline>`;
     `staged_diff(baseline)` через `git diff --cached --no-color --no-ext-diff`.
   - `check_scope` сравнивает нормализованные POSIX-пути с `scope_files`
     (точное совпадение или glob); дополнительно проверяет секреты и лимит
     800 строк.
   - **`unapproved_dependency` (детерминированно, T016/T017):** manifest-файлы —
     `pyproject.toml`, `requirements*`, `Cargo.toml`, `Cargo.lock`,
     `package.json`, `package-lock.json`, `npm-shrinkwrap.json`,
     `pnpm-lock.yaml`, `yarn.lock`, `*.csproj`, `Directory.Packages.props`,
     `build.gradle`, `build.gradle.kts`, `libs.versions.toml`, `go.mod`,
     `go.sum` (по имени файла в любом каталоге worktree). Из добавленных строк
     staged diff извлекаются имена пакетов по формату (Python — до
     extras/версии/оператора/маркера; Cargo — ключи зависимостей и
     `[[package]] name`; npm — секции зависимостей и lock-пакеты; .NET —
     `PackageReference Include`/`PackageVersion Include`; Gradle/Version
     Catalog — `group:artifact`/`module`; Go — пути модулей без версии). Имена
     нормализуются: trim + lower; Python `[-_.]+` → `-`; npm сохраняет
     `@scope/name`. Разрешённые = нормализованные `dependencies.approved` ∪
     токены имени пакета, явно присутствующие в тексте задачи (символы
     `@A-Za-z0-9._/-`, допускаются backticks/кавычки/пунктуация вокруг).
     Непустая разница `added - allowed` → `denied`/`unapproved_dependency`;
     `gate_log` перечисляет новые пакеты и отсутствующие разрешения.
   - **`audio_domain_violation` (опциональный гейт):** `gates.audio_domain.enabled`
     по умолчанию `false`; при `false` проверка пропускается (`skip`/`pass`);
     при `true` требуется непустой `markers`, поиск идёт по добавленным строкам
     staged diff без учёта регистра, совпадение → `denied`/
     `audio_domain_violation`, `gate_log` фиксирует сработавший маркер. Маркеры
     передаются только из конфига/тестовых фикстур; в коде оркестратора нет
     зашитых правил аудио-проекта.
   - `run_gate_commands` запускает каждый argv из router по очереди из корня
     worktree через `run_process` без shell. Ненулевой код — `gate_failed`;
     таймаут команды завершает её дерево процессов, не повторяется,
     останавливает оставшиеся команды и даёт `denied`/`gate_timeout` (не
     инфраструктурный `failed`).
   - `rollback(worktree, baseline)`: `git reset --hard <baseline>` +
     `git clean -fd`; `commit_task`: коммит staged изменений и `tasks.md` с
     сообщением `task(<id>): <title>`.

6. **`state_store.py`**
   - Атомарная запись: временный файл в том же каталоге, `flush` + `fsync`,
     `os.replace`; при ошибке временный файл удаляется.
   - `load_state` / `load_rejected` валидируют существующие файлы; повреждённый
     JSON — ошибка запуска без перезаписи. `load_state` дополнительно разрешает
     относительные входные пути старого state v1 от `repo_root` только в памяти,
     сохраняя read-only поведение `status` и совместимость следующего запуска.
   - `append_rejected(entry)` читает массив, добавляет запись, валидирует и
     атомарно заменяет файл.
   - `write_report(state, rejected)` рендерит `RUN_REPORT.md` с итоговым
     статусом, временем, таблицей задач, коммитами, причинами и ссылками на
     отказы.

7. **`cli.py` и `cli_support.py`: команды и главный цикл**
   - `cli_support.py` содержит argparse, разрешение входных путей, read-only
     `status`, redaction и создание начального state; входные пути сохраняются
     нормализованными абсолютными и без изменений попадают в report/JSON.
   - `run`: валидация входов и глобальных лимитов `limits`/CLI (CLI имеет
     приоритет) → dry-run (план в stdout, без записи) → проверка существующих
     state/rejected → создание worktree только при наличии выбранных задач →
     цикл задач → итоговые state/report. Пустой не-dry-run прогон не создаёт
     ветку/worktree и завершается как `completed` с кодом `0` и записью
     `No tasks selected.` в `RUN_REPORT.md`.
   - Один цикл задачи: STOP-check (`<repo_root>/STOP`; `repo_root` из
     `git rev-parse --show-toplevel`, запуск из подкаталога проверяет тот же
     файл) → router (до 3 попыток при невалидном JSON; после исчерпания —
     `router_invalid_json`, executor не стартует, код `3`, предыдущие коммиты
     сохраняются) → проверка, что `max_again`/`max_denied` router не превышают
     глобальные и ранее зафиксированные эффективные лимиты → фиксация
     эффективных лимитов до executor → executor → stage/scope/gate → reviewer →
     вердикт. Во все промпты router/executor/reviewer передаётся только сжатая
     выжимка конституции, полный текст `constitution.md` не включается.
   - `approved`: отметить `[x]` в `tasks.md` worktree, закоммитить, обновить
     state/отчёт, перейти к следующей задаче.
   - `again`: `again_count += 1` при `again_count < max_again` (эффективный
     лимит задачи), передать `fix_prompt` executor в тот же worktree; при
     исчерпании — принудительный `denied`/`max_again_exhausted`.
   - `denied` (reviewer, gate, `gate_timeout`, `unapproved_dependency`,
     `audio_domain_violation`): снять diff/gate_log/last_prompt до отката,
     откатить worktree, добавить запись в `rejected.json`, увеличить
     `denied_count`; при `denied_count >= max_denied` закрыть задачу окончательно,
     иначе вернуть причину router.
   - `STOP`: проверка `<repo_root>/STOP` перед задачей, каждым вызовом OpenCode
     и коммитом; незакоммиченная задача откатывается, `[x]` не ставится, `STOP`
     не удаляется.
   - Необработанное внутреннее исключение: откатить незакоммиченную задачу,
     записать `failed` и ошибку в state/report, вернуть код `4`; частичный
     коммит не допускается.
   - `status` (FR-039): определяет `repo_root` через
     `git rev-parse --show-toplevel`, разрешает относительный `--state-dir` от
     него так же, как `run`, только читает `state.json`, выводит
     человекочитаемую сводку или JSON (`--json`), без побочных эффектов;
     отсутствующий или повреждённый state — код `2`.
   - `retry-rejected` (FR-040): читает `rejected.json`, выбирает указанные
     `--task` ID (или все уникальные ID из очереди), оставляет только всё ещё
     `- [ ]` в `tasks.md`, запускает для них новый прогон `mode:
     "retry-rejected"` с нулевыми счётчиками, глобальными лимитами и новым
     worktree только при наличии выбранных задач; история `rejected.json` не
     удаляется и только дополняется. Пустая очередь финализируется как
     `completed` с кодом `0`, state/report и записью `No tasks selected.`, без
     ветки/worktree. Явно указанная отсутствующая/уже `[x]` задача — ошибка
     входа; `--dry-run` ничего не пишет.

8. **Обязательные тесты**
   - `test_spec_bridge.py`: парсинг `- [ ]`/`- [x]`, ID и порядок, неизменность
     прочих строк, CRLF/LF, обновление только целевой отметки, выжимка
     конституции содержит все `NON-NEGOTIABLE`.
   - `test_schemas.py`: router/reviewer/state/rejected/config — валидные и
     невалидные payload, лишние поля (включая запрещённые fallback-поля config и
     поле `status` reviewer), неверные типы, границы и сужение лимитов,
     условные поля reviewer, `invalid_review`-основа.
   - `test_runner_opencode.py`: моки `subprocess.Popen`; проверка argv/cwd,
     успешного ответа, таймаута с kill tree, `429` + `Retry-After`, трёх попыток
     и исчерпания, падения CLI.
   - `test_gates.py`: временный git-репозиторий и worktree; `scope_files`
     (изменение, создание, удаление, untracked вне scope), argv-команды без
     shell/инъекций, `unapproved_dependency` (fail/pass: новый пакет из
     manifest-файлов без разрешения и пакет, явно указанный в задаче или
     `dependencies.approved`), `audio_domain_violation` (fail/pass при
     `enabled: true` с маркерами из фикстуры; skip/pass при
     `enabled: false`/по умолчанию), `gate_timeout` без повтора и без запуска
     оставшихся команд, rollback к baseline, коммит с `tasks.md`, отсутствие
     служебных файлов в коммите.
   - `test_state_store.py`: атомарность и валидность `state.json`,
     `rejected.json`, `RUN_REPORT.md`; добавление записи без потери прежних;
     повреждённый существующий JSON не перезаписывается.
   - `test_cli_flow.py`: сквозные сценарии на временном git-репозитории с
     моком OpenCode: `approved` (коммит + `[x]`), `again` до лимита и
     принудительный `denied`, `denied` с diff/gate_log/last_prompt, `max_denied`,
     невалидный JSON router (3 попытки → `router_invalid_json`, код `3`, executor
     не стартует, предыдущие коммиты сохранены) и reviewer, передача только
     выжимки конституции без полного текста, `STOP` из подкаталога
     (`<repo_root>/STOP`), `gate_timeout`, `unapproved_dependency`,
     `audio_domain_violation` (fail/pass при включённом гейте и skip/pass при
     выключенном), необработанное внутреннее исключение (откат, `failed`, код
     `4`), `--dry-run`, `--max-tasks`, `status`, `retry-rejected`.
   - `test_state_machine.py`: отдельные unit-тесты переходов `approved`/`again`/
     `denied`, лимитов `max_again`/`max_denied` и неизменяемости эффективных
     лимитов при повторном вызове router (значения выше глобальных или ранее
     зафиксированных отклоняются как невалидный router JSON), а также
     `router_invalid_json`, `STOP` из подкаталога, `gate_timeout`,
     `unapproved_dependency` fail/pass, `audio_domain_violation` (fail/pass при
     `enabled: true`, skip/pass при `enabled: false`) и внутреннего исключения с
     кодом `4`.

   - `test_regressions.py`: абсолютные пути в state/report/`status --json`,
     read-only нормализация legacy state v1, отклонение пустых путей и замена
     legacy state следующим прогоном, фактические отметки всех 36 задач и совместимость с `parse_tasks`, единый
     путь worktree в research/README, жёсткий лимит 800 и цель 500 строк.

9. **Проверка и приёмка**
   - `python -m unittest discover -s tests -v` — все тесты зелёные.
   - Проверка размера файлов: ни один рукописный файл не превышает 800 строк
     (цель 500).
   - Проверка, что в коммитах/логах/примерах нет ключей и локальных путей.
   - Проверка FR-041: README, `config.example.json`, `.env.example`,
     `.gitignore` и неизменность `LICENSE` GPL-3.0.
   - Ручной smoke по `quickstart.md` на временном репозитории.

## Complexity Tracking

> Нарушений конституции нет; таблица не заполняется.

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Нет | — | — |
