# Tasks: Speckit Orchestrator

**Input**: [Design documents](./)

**Prerequisites**: [plan.md](./plan.md) (required), [spec.md](./spec.md) (required),
[research.md](./research.md), [data-model.md](./data-model.md),
[contracts/](./contracts/), [quickstart.md](./quickstart.md)

**Tests**: REQUIRED. Каждая задача с тестами сначала добавляет падающий тест,
затем минимальную реализацию; коммит задачи содержит и тест, и код, а gate
задачи зелёный. Отдельная фаза unit-тестов конечного автомата выделена ниже.

**Organization**: Phase 1 — каркас; Phase 2 — общие модули (блокируют все
истории); Phase 3–5 — пользовательские истории P1/P2/P3 (CLI); Phase 6 —
отдельные unit-тесты конечного автомата; Phase 7 — подготовка публикации на
GitHub.

**License note**: `LICENSE` остаётся GPL-3.0. Запрос `LICENSE (MIT)` не
выполняется: он противоречит конституции и существующей лицензии. Для MIT нужно
отдельное MAJOR-изменение конституции; до него задачи публикации проверяют
GPL-3.0.

## Format: `[ID] [P?] [Story] Description`

- Каждая задача начинается с `- [ ] Txxx` или `- [x] Txxx` и содержит точные
  пути файлов.
- На 2026-12-30 все задачи T001–T036 фактически реализованы и отмечены `[x]`;
  незавершённых или отложенных задач нет. Отметки проверены через
  `spec_bridge.parse_tasks`, поэтому повторный `run` не выбирает их заново.
- `[P]` — задача может выполняться параллельно с другими задачами фазы.
- `[US1]`, `[US2]`, `[US3]` — принадлежность пользовательской истории; у
  Setup/Foundational/финальных фаз метки истории нет.
- Под каждой задачей указаны обязательные поля: `id`, `scope_files`, `gate`,
  `approved`; для задач, реализующих сущности, добавлена привязка к
  `data-model.md`.
- `scope_files` — полный список файлов, которые задача вправе менять. Всё
  остальное — нарушение scope и повод для `denied`.
- `gate` выполняется из корня worktree; для тестовых модулей используется
  `unittest` (без `pytest` и других зависимостей).

## Path Conventions

- Single project: `src/orchestrator/`, `tests/`, документация и примеры в корне
  репозитория.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Минимальный каркас пакета и общие тестовые хелперы.

- [x] T001 [P] Создать минимальный каркас пакета в `pyproject.toml`, `src/orchestrator/__init__.py`, `src/orchestrator/__main__.py`
  - **id**: `T001`
  - **scope_files**: `pyproject.toml`, `src/orchestrator/__init__.py`, `src/orchestrator/__main__.py`
  - **gate**: `python -m compileall -q src && python -c "import sys; sys.path.insert(0, 'src'); import orchestrator; assert orchestrator.__version__"`
  - **approved**: `pyproject.toml` объявляет Python `>=3.11`, console script `speckit-orchestrator = orchestrator.cli:main` и не содержит runtime-зависимостей; `__init__.py` содержит версию; `__main__.py` вызывает `orchestrator.cli.main()`; gate зелёный, изменены только файлы из `scope_files`.

- [x] T002 [P] Добавить тестовые хелперы в `tests/helpers.py`: вставку `src` в `sys.path`, временный git-репозиторий, запуск git и фабрику моков OpenCode
  - **id**: `T002`
  - **scope_files**: `tests/helpers.py`
  - **gate**: `python -m compileall -q tests && python -c "import sys; sys.path.insert(0, 'tests'); import helpers; assert hasattr(helpers, 'make_git_repo') and hasattr(helpers, 'run_git')"`
  - **approved**: helper импортируется без установленного пакета, `make_git_repo()` создаёт временный репозиторий с начальным коммитом и удаляет его в `cleanup`; тестовые модули могут импортировать `helpers` и локальный `src` имеет приоритет над установленным пакетом; gate зелёный, изменён только `tests/helpers.py`.

**Checkpoint**: Каркас и тестовые хелперы готовы.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Общие модули `spec_bridge`, `schemas`, `runner_opencode`, `gates`,
`state_store` и их unit-тесты. Без этой фазы нельзя начинать CLI-истории.

**⚠️ CRITICAL**: Пользовательские истории начинаются только после T021.

### `src/orchestrator/spec_bridge.py` (3 задачи)

- [x] T003 [P] Реализовать `Task` и `parse_tasks` для чекбоксов `- [ ]`/`- [x]` в `src/orchestrator/spec_bridge.py` и тесты парсинга в `tests/test_spec_bridge.py`
  - **id**: `T003`
  - **scope_files**: `src/orchestrator/spec_bridge.py`, `tests/test_spec_bridge.py`
  - **data-model**: `data-model.md` — `Task.id`, `Task.line_index`, `Task.line_number`, `Task.title`, `Task.checked`
  - **gate**: `python -m unittest discover -s tests -p "test_spec_bridge.py" -v`
  - **approved**: `parse_tasks` возвращает задачи в порядке файла, распознаёт `- [ ]` и `- [x]`, берёт `T\d{3,}` как ID иначе `task-<line_number>`, игнорирует не-чекбоксы; тесты покрывают порядок, ID, checked, пустой файл и отсутствие файла; gate зелёный, изменены только файлы из `scope_files`.

- [x] T004 Обновление отметки `- [ ]` → `- [x]` в `src/orchestrator/spec_bridge.py` и тесты `mark_task_done` в `tests/test_spec_bridge.py`
  - **id**: `T004`
  - **scope_files**: `src/orchestrator/spec_bridge.py`, `tests/test_spec_bridge.py`
  - **data-model**: `data-model.md` — `Task.line_index`, `Task.line_number`, `Task.checked`, `Task.title`
  - **gate**: `python -m unittest discover -s tests -p "test_spec_bridge.py" -v`
  - **approved**: `mark_task_done(path, task_id)` меняет только маркер нужной невыполненной задачи, сохраняет остальной текст, UTF-8 и CRLF/LF; неизвестный или уже отмеченный ID — ошибка без записи; запись атомарная; тесты покрывают CRLF, LF, повторный вызов и неизменность остальных строк; gate зелёный.

- [x] T005 Детерминированная выжимка `constitution.md` в `src/orchestrator/spec_bridge.py` и тесты `tests/test_spec_bridge.py`
  - **id**: `T005`
  - **scope_files**: `src/orchestrator/spec_bridge.py`, `tests/test_spec_bridge.py`
  - **gate**: `python -m unittest discover -s tests -p "test_spec_bridge.py" -v`
  - **approved**: `build_constitution_digest(path)` удаляет HTML-комментарии, примеры и обоснования, сохраняет все `NON-NEGOTIABLE`-правила, запреты, лимиты и разделы `Additional Constraints`, `Development Workflow`, `Governance`; при отсутствии `NON-NEGOTIABLE`-правил возвращает ошибку; исходный файл не меняется; тесты проверяют наличие каждого обязательного правила; gate зелёный.

### `src/orchestrator/schemas.py` (5 задач)

- [x] T006 [P] Реализовать `SchemaError`, `parse_json_object` и строгие примитивы валидации в `src/orchestrator/schemas.py` и тесты в `tests/test_schemas.py`
  - **id**: `T006`
  - **scope_files**: `src/orchestrator/schemas.py`, `tests/test_schemas.py`
  - **gate**: `python -m unittest discover -s tests -p "test_schemas.py" -v`
  - **approved**: `parse_json_object` принимает только сырой JSON-объект, отклоняет Markdown-ограждения, текст вокруг JSON, массивы, `NaN`/`Infinity`; `SchemaError` содержит путь поля; проверка целых отвергает `bool`; тесты покрывают все случаи; gate зелёный.

- [x] T007 Реализовать `Config` и `validate_config` в `src/orchestrator/schemas.py` и тесты в `tests/test_schemas.py`
  - **id**: `T007`
  - **scope_files**: `src/orchestrator/schemas.py`, `tests/test_schemas.py`
  - **data-model**: `data-model.md` — `Configuration.models.router`, `Configuration.routes`, `Configuration.limits.max_again`, `Configuration.limits.max_denied`, `Configuration.dependencies.approved`, `Configuration.gates.audio_domain.enabled`, `Configuration.gates.audio_domain.markers`, `Configuration.timeout_seconds`, `Configuration.opencode_bin`, `Configuration.worktree.base_ref`, `Configuration.worktree.path`, `Configuration.worktree.branch`, `Configuration.state_dir`
  - **gate**: `python -m unittest discover -s tests -p "test_schemas.py" -v`
  - **approved**: `validate_config` проверяет все поля `Configuration`, не допускает лишние ключи (включая fallback-поля `models.executor`, `models.reviewer`, `routing.default`), пустые модели/маршруты, `limits.max_again < 1`, `limits.max_denied < 1`, `timeout_seconds < 1`, абсолютные пути worktree/state; отсутствие `dependencies.approved`/`gates.audio_domain` даёт значения по умолчанию `[]`/`false`/`[]`; элементы `dependencies.approved` и `markers` — непустые строки; при `gates.audio_domain.enabled: true` пустой `markers` — ошибка конфига; валидный пример принимается; тесты покрывают каждое нарушение; gate зелёный.

- [x] T008 Реализовать `RouterDecision` и `validate_router` в `src/orchestrator/schemas.py` и тесты в `tests/test_schemas.py`
  - **id**: `T008`
  - **scope_files**: `src/orchestrator/schemas.py`, `tests/test_schemas.py`
  - **data-model**: `data-model.md` — `RouterDecision.executor`, `RouterDecision.reviewer`, `RouterDecision.gate`, `RouterDecision.scope_files`, `RouterDecision.max_again`, `RouterDecision.max_denied`
  - **gate**: `python -m unittest discover -s tests -p "test_schemas.py" -v`
  - **approved**: `validate_router(data, config, effective_limits=None)` требует все 6 полей, запрещает лишние, проверяет непустые строки, что `executor`/`reviewer` строго существуют в `config.routes` (fallback отсутствует), что `gate` — непустой массив непустых argv-массивов (строковые команды и пустые argv запрещены), непустые `scope_files`, безопасные относительные POSIX-пути без `..` и абсолютных путей, целые `max_again`/`max_denied >= 1`, не превышающие глобальные `config.limits` и ранее зафиксированные эффективные лимиты; тесты покрывают лишнее поле, неверный тип, строковую команду, пустой argv, границы и превышение глобального/эффективного лимита; gate зелёный.

- [x] T009 Реализовать `ReviewerDecision` и `validate_reviewer` в `src/orchestrator/schemas.py` и тесты в `tests/test_schemas.py`
  - **id**: `T009`
  - **scope_files**: `src/orchestrator/schemas.py`, `tests/test_schemas.py`
  - **data-model**: `data-model.md` — `ReviewerDecision.verdict`, `ReviewerDecision.fix_prompt`, `ReviewerDecision.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_schemas.py" -v`
  - **approved**: `validate_reviewer` принимает только поле `verdict` со значениями `approved|again|denied`, требует непустой `reason`, непустой `fix_prompt` только при `again` и пустой при `approved`/`denied`, запрещает лишние поля (включая `status`); тесты покрывают все нарушения и валидные варианты; gate зелёный.

- [x] T010 Реализовать `validate_state` и `validate_rejected` в `src/orchestrator/schemas.py` и тесты в `tests/test_schemas.py`
  - **id**: `T010`
  - **scope_files**: `src/orchestrator/schemas.py`, `tests/test_schemas.py`
  - **data-model**: `data-model.md` — `TaskState.task_id`, `TaskState.line_number`, `TaskState.title`, `TaskState.status`, `TaskState.again_count`, `TaskState.denied_count`, `TaskState.max_again`, `TaskState.max_denied`, `TaskState.baseline_commit`, `TaskState.last_commit`, `TaskState.history`, `HistoryEntry.timestamp`, `HistoryEntry.event`, `HistoryEntry.verdict`, `HistoryEntry.reason`, `RunState.schema_version`, `RunState.run_id`, `RunState.mode`, `RunState.status`, `RunState.started_at`, `RunState.updated_at`, `RunState.finished_at`, `RunState.repo_root`, `RunState.worktree_path`, `RunState.branch`, `RunState.tasks_path`, `RunState.config_path`, `RunState.constitution_path`, `RunState.stop_file`, `RunState.run_options`, `RunState.current_task_id`, `RunState.exit_code`, `RunState.error`, `RunState.tasks`, `RejectedEntry.task_id`, `RejectedEntry.verdict`, `RejectedEntry.reason`, `RejectedEntry.again_count`, `RejectedEntry.denied_count`, `RejectedEntry.timestamp`, `RejectedEntry.diff`, `RejectedEntry.gate_log`, `RejectedEntry.last_prompt`
  - **gate**: `python -m unittest discover -s tests -p "test_schemas.py" -v`
  - **approved**: `validate_state` и `validate_rejected` строго проверяют все поля, enum, границы счётчиков, положительные глобальные `run_options.max_again`/`run_options.max_denied`, `verdict: "denied"` и отсутствие лишних ключей; тесты покрывают валидные объекты, пропущенное поле, лишнее поле, неверный enum и `denied_count < 1`; gate зелёный.

### `src/orchestrator/runner_opencode.py` (3 задачи)

- [x] T011 [P] Реализовать `ProcessResult` и `run_process` с таймаутом и завершением дерева процессов в `src/orchestrator/runner_opencode.py` и тесты в `tests/test_runner_opencode.py`
  - **id**: `T011`
  - **scope_files**: `src/orchestrator/runner_opencode.py`, `tests/test_runner_opencode.py`
  - **gate**: `python -m unittest discover -s tests -p "test_runner_opencode.py" -v`
  - **approved**: `run_process(argv, cwd, timeout, env=None)` запускает процесс без `shell=True`, захватывает stdout/stderr/returncode/длительность, при таймауте завершает дерево процессов (ветки POSIX `killpg` и Windows `taskkill /T /F` покрыты моками); тесты проверяют успех, ненулевой код и таймаут; gate зелёный.

- [x] T012 Реализовать `run_opencode` в `src/orchestrator/runner_opencode.py` и тесты в `tests/test_runner_opencode.py`
  - **id**: `T012`
  - **scope_files**: `src/orchestrator/runner_opencode.py`, `tests/test_runner_opencode.py`
  - **gate**: `python -m unittest discover -s tests -p "test_runner_opencode.py" -v`
  - **approved**: `run_opencode` формирует argv `[binary, "run", "--standalone", "--archived", "--auto", "--model", model]`, передаёт prompt через stdin (включая prompt длиннее лимита командной строки Windows), `cwd` worktree и `env` без логирования секретов; тесты проверяют точный argv, stdin, cwd, возврат `ProcessResult` и отсутствие `shell=True`; gate зелёный.

- [x] T013 Реализовать повторы для `429`/таймаута/падения OpenCode CLI в `src/orchestrator/runner_opencode.py` и тесты в `tests/test_runner_opencode.py`
  - **id**: `T013`
  - **scope_files**: `src/orchestrator/runner_opencode.py`, `tests/test_runner_opencode.py`
  - **gate**: `python -m unittest discover -s tests -p "test_runner_opencode.py" -v`
  - **approved**: не более 3 попыток суммарно; `429`/`rate limit` определяется по коду/выводу, учитывается `Retry-After` (если есть) и экспоненциальная задержка; таймаут и падение классифицируются как `timeout`/`opencode_crash`; тесты проверяют успех со 2-й попытки, исчерпание 3 попыток и отсутствие скрытых исключений; gate зелёный.

### `src/orchestrator/gates.py` (5 задач)

- [x] T014 [P] Реализовать `create_worktree` и `current_head` в `src/orchestrator/gates.py` и тесты в `tests/test_gates.py`
  - **id**: `T014`
  - **scope_files**: `src/orchestrator/gates.py`, `tests/test_gates.py`
  - **data-model**: `data-model.md` — `RunState.worktree_path`, `RunState.branch`, `TaskState.baseline_commit`
  - **gate**: `python -m unittest discover -s tests -p "test_gates.py" -v`
  - **approved**: `create_worktree(repo_root, path, branch, base_ref)` создаёт ветку и отдельный worktree через `git worktree add -b`, не меняет основную ветку, возвращает абсолютный путь и SHA; существующие ветка/путь → ошибка без изменений; `current_head` возвращает SHA; тесты на временном git-репозитории; gate зелёный.

- [x] T015 Реализовать `stage_all`, `staged_paths`, `staged_diff` в `src/orchestrator/gates.py` и тесты в `tests/test_gates.py`
  - **id**: `T015`
  - **scope_files**: `src/orchestrator/gates.py`, `tests/test_gates.py`
  - **gate**: `python -m unittest discover -s tests -p "test_gates.py" -v`
  - **approved**: `stage_all` индексирует изменения и untracked-файлы в worktree; `staged_paths(baseline)` возвращает нормализованные POSIX-пути через `git diff --cached --name-only --no-renames <baseline>`; `staged_diff(baseline)` возвращает унифицированный diff, включая новые файлы; тесты покрывают изменение, создание, удаление и untracked; gate зелёный.

- [x] T016 Реализовать проверку `scope_files`, секретов, лимита строк, детерминированный `unapproved_dependency` и опциональный `audio_domain_violation` в `src/orchestrator/gates.py` и тесты в `tests/test_gates.py`
  - **id**: `T016`
  - **scope_files**: `src/orchestrator/gates.py`, `tests/test_gates.py`
  - **data-model**: `data-model.md` — `RouterDecision.scope_files`, `RejectedEntry.reason`, `Configuration.dependencies.approved`, `Configuration.gates.audio_domain.enabled`, `Configuration.gates.audio_domain.markers`
  - **gate**: `python -m unittest discover -s tests -p "test_gates.py" -v`
  - **approved**: `check_scope` разрешает точные пути и glob, отклоняет выход за scope, `..` и абсолютные пути; проверка секретов находит типовые ключи/токены в diff и даёт `secret_detected`; проверка лимита строк даёт `line_limit_exceeded` при >800 строках. `unapproved_dependency` реализует алгоритм из `data-model.md`: manifest-файлы (`pyproject.toml`, `requirements*`, `Cargo.toml`, `Cargo.lock`, `package.json`, `package-lock.json`, `npm-shrinkwrap.json`, `pnpm-lock.yaml`, `yarn.lock`, `*.csproj`, `Directory.Packages.props`, `build.gradle`, `build.gradle.kts`, `libs.versions.toml`, `go.mod`, `go.sum`), извлечение добавленных пакетов из добавленных строк staged diff по формату, нормализация имён (trim/lower; Python `[-_.]+` → `-`; npm `@scope/name`) и сверка с `dependencies.approved` ∪ токенами пакетов из текста задачи; тесты в `tests/test_gates.py` MUST покрывать fail/pass-фикстурами каждое семейство manifest-файлов: Python (`pyproject.toml`/`requirements*`), Rust (`Cargo.toml`/`Cargo.lock`), npm (`package.json`), lock-файлы (`package-lock.json`/`npm-shrinkwrap.json`/`pnpm-lock.yaml`/`yarn.lock`), .NET (`*.csproj`/`Directory.Packages.props`), Gradle/Version Catalog (`build.gradle`/`build.gradle.kts`/`libs.versions.toml`) и Go (`go.mod`/`go.sum`). `audio_domain_violation` — опциональный гейт: при `enabled: false` (по умолчанию) проверка пропускается (`skip`/pass); при `enabled: true` с непустым `markers` из конфига/фикстуры совпадение в добавленных строках staged diff (без учёта регистра) даёт `denied`/`audio_domain_violation`, несовпадение — pass; зашитых в код аудио-маркеров нет; тесты покрывают fail/pass при включённом гейте и skip/pass при выключенном; gate зелёный.

- [x] T017 Реализовать `run_gate_commands` и единый gate-пайплайн (проверки T016 + argv-команды) в `src/orchestrator/gates.py` и тесты в `tests/test_gates.py`
  - **id**: `T017`
  - **scope_files**: `src/orchestrator/gates.py`, `tests/test_gates.py`
  - **data-model**: `data-model.md` — `RouterDecision.gate`, `RejectedEntry.gate_log`, `RejectedEntry.reason`, `Configuration.dependencies.approved`, `Configuration.gates.audio_domain.enabled`, `Configuration.gates.audio_domain.markers`
  - **gate**: `python -m unittest discover -s tests -p "test_gates.py" -v`
  - **approved**: перед запуском команд пайплайн применяет проверки T016 (scope, секреты, лимит строк, `unapproved_dependency`, `audio_domain_violation`) с передачей текста задачи и конфига; каждый argv из `RouterDecision.gate` запускается последовательно из корня worktree через `run_process` без `shell=True`, строковые команды и shell-инъекции запрещены; первый ненулевой код останавливает оставшиеся команды и даёт `gate_failed`; таймаут команды завершает её дерево процессов, не повторяется, останавливает оставшиеся команды и даёт `gate_timeout` (не `timeout` инфраструктурного OpenCode); `gate_log` содержит argv, коды возврата, stdout, stderr и признак таймаута; тесты покрывают успех, падение, `gate_timeout`, отсутствие повтора/запуска оставшихся команд, `unapproved_dependency` fail/pass, `audio_domain_violation` fail/pass при `enabled: true` и skip/pass при `enabled: false`; gate зелёный.

- [x] T018 Реализовать `rollback` и `commit_task` в `src/orchestrator/gates.py` и тесты в `tests/test_gates.py`
  - **id**: `T018`
  - **scope_files**: `src/orchestrator/gates.py`, `tests/test_gates.py`
  - **data-model**: `data-model.md` — `TaskState.baseline_commit`, `TaskState.last_commit`, `HistoryEntry.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_gates.py" -v`
  - **approved**: `rollback(worktree, baseline)` выполняет `git reset --hard <baseline>` и `git clean -fd`, возвращая worktree к базовой точке; `commit_task(worktree, task_id, title)` коммитит staged-изменения и `tasks.md` с сообщением `task(<id>): <title>` и возвращает SHA; служебные файлы вне worktree в коммит не попадают; тесты проверяют откат изменённых/новых файлов и состав коммита; gate зелёный.

### `src/orchestrator/state_store.py` (3 задачи)

- [x] T019 [P] Реализовать атомарные `load_state`, `save_state` и валидацию существующего `state.json` в `src/orchestrator/state_store.py` и тесты в `tests/test_state_store.py`
  - **id**: `T019`
  - **scope_files**: `src/orchestrator/state_store.py`, `tests/test_state_store.py`
  - **data-model**: `data-model.md` — `RunState.schema_version`, `RunState.run_id`, `RunState.mode`, `RunState.status`, `RunState.started_at`, `RunState.updated_at`, `RunState.finished_at`, `RunState.repo_root`, `RunState.worktree_path`, `RunState.branch`, `RunState.tasks_path`, `RunState.config_path`, `RunState.constitution_path`, `RunState.stop_file`, `RunState.run_options`, `RunState.current_task_id`, `RunState.exit_code`, `RunState.error`, `RunState.tasks`
  - **gate**: `python -m unittest discover -s tests -p "test_state_store.py" -v`
  - **approved**: `save_state` пишет через временный файл в том же каталоге + `fsync` + `os.replace`; `load_state` валидирует схему и при повреждённом/отсутствующем файле поднимает ошибку без перезаписи; тесты проверяют валидный round-trip, повреждённый JSON, отсутствие временных файлов и атомарность; gate зелёный.

- [x] T020 Реализовать `load_rejected` и `append_rejected` в `src/orchestrator/state_store.py` и тесты в `tests/test_state_store.py`
  - **id**: `T020`
  - **scope_files**: `src/orchestrator/state_store.py`, `tests/test_state_store.py`
  - **data-model**: `data-model.md` — `RejectedEntry.task_id`, `RejectedEntry.verdict`, `RejectedEntry.reason`, `RejectedEntry.again_count`, `RejectedEntry.denied_count`, `RejectedEntry.timestamp`, `RejectedEntry.diff`, `RejectedEntry.gate_log`, `RejectedEntry.last_prompt`
  - **gate**: `python -m unittest discover -s tests -p "test_state_store.py" -v`
  - **approved**: `rejected.json` создаётся как JSON-массив при первом отказе; `append_rejected` валидирует запись, атомарно добавляет её в конец и сохраняет прежние записи; повреждённый существующий файл не перезаписывается; тесты проверяют создание, два последовательных добавления, сохранность истории и отказ при невалидной записи; gate зелёный.

- [x] T021 Реализовать `write_report` и рендер `RUN_REPORT.md` в `src/orchestrator/state_store.py` и тесты в `tests/test_state_store.py`
  - **id**: `T021`
  - **scope_files**: `src/orchestrator/state_store.py`, `tests/test_state_store.py`
  - **data-model**: `data-model.md` — `RunState.run_id`, `RunState.status`, `TaskState.status`, `TaskState.again_count`, `TaskState.denied_count`, `TaskState.last_commit`, `HistoryEntry.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_state_store.py" -v`
  - **approved**: `write_report(state, rejected)` атомарно пишет `RUN_REPORT.md` с `run_id`, режимом, статусом, временем, сводкой, таблицей задач (ID, статус, счётчики, коммит, причина), ссылками на отказы и причиной остановки/ошибки; тесты проверяют наличие разделов, статусы `completed`/`stopped`/`failed` и отсутствие секретов; gate зелёный.

**Checkpoint**: Общие модули готовы; `python -m unittest discover -s tests -v` зелёный.

---

## Phase 3: User Story 1 - Ночной пакетный прогон с коммитами и отчётом (Priority: P1) 🎯 MVP

**Goal**: CLI `run` выполняет выбранные `- [ ]` задачи, коммитит только
`approved` вместе с `[x]` в `tasks.md`, поддерживает `--dry-run` и
`--max-tasks`, формирует `state.json` и `RUN_REPORT.md`.

**Independent Test**: Временный git-репозиторий + мок OpenCode: две задачи
`- [ ]`, одна `- [x]`, `--max-tasks 1`, dry-run и успешный прогон; проверить
коммит, `[x]`, state и отчёт.

### `src/orchestrator/cli.py` (7 задач на модуль, эта история — 3)

- [x] T022 [US1] Реализовать каркас `cli.py`: `argparse` для `run`/`status`/`retry-rejected`, `main` и read-only `status` по FR-039 в `src/orchestrator/cli.py` и тесты в `tests/test_cli_flow.py`
  - **id**: `T022`
  - **scope_files**: `src/orchestrator/cli.py`, `tests/test_cli_flow.py`
  - **spec**: FR-039
  - **data-model**: `data-model.md` — `RunState.run_id`, `RunState.mode`, `RunState.status`, `RunState.current_task_id`, `RunState.exit_code`, `RunState.error`, `TaskState.task_id`, `TaskState.status`, `TaskState.again_count`, `TaskState.denied_count`
  - **gate**: `python -m unittest discover -s tests -p "test_cli_flow.py" -v`
  - **approved**: `main(['status', ...])` определяет `repo_root` через `git rev-parse --show-toplevel`, разрешает относительный `--state-dir` от него как `run`, читает и валидирует `state.json`, печатает сводку или JSON (`--json`) с `run_id`, режимом, статусом, текущей задачей, счётчиками, `exit_code`, ошибкой/остановкой и нормализованными абсолютными путями, не изменяет файлы; отсутствующий/повреждённый state → код `2`; все три подкоманды и их флаги распознаются; тесты покрывают human/JSON вывод, ошибки и `run` + `status` из подкаталога без явного `--state-dir`; gate зелёный.

- [x] T023 [US1] Реализовать инициализацию `run`: валидацию входов, `--dry-run`, `--max-tasks`, worktree и начальный `state.json` в `src/orchestrator/cli.py` и тесты в `tests/test_cli_flow.py`
  - **id**: `T023`
  - **scope_files**: `src/orchestrator/cli.py`, `tests/test_cli_flow.py`
  - **data-model**: `data-model.md` — `RunState.run_id`, `RunState.mode`, `RunState.status`, `RunState.repo_root`, `RunState.worktree_path`, `RunState.branch`, `RunState.tasks_path`, `RunState.config_path`, `RunState.constitution_path`, `RunState.stop_file`, `RunState.run_options`, `RunState.tasks`
  - **gate**: `python -m unittest discover -s tests -p "test_cli_flow.py" -v`
  - **approved**: `run` валидирует `tasks.md`, `config.json`, `constitution.md`, глобальные `max_again`/`max_denied` (CLI `--max-again`/`--max-denied` переопределяют `config.limits`) и существующие state/rejected до изменений; `RunState.stop_file` фиксируется как абсолютный `<repo_root>/STOP` (корень из `git rev-parse --show-toplevel`, одинаков при запуске из подкаталога); `--dry-run` печатает выбранные ID с учётом `--max-tasks` и не вызывает OpenCode/не пишет файлы/не создаёт worktree/коммиты; без dry-run при наличии выбранных задач создаёт уникальные ветку/worktree и валидный начальный `state.json` с нормализованными абсолютными `tasks_path`/`config_path`/`constitution_path` и `run_options.max_again`/`run_options.max_denied`; нет задач → код `0`, итоговый `state.json` со статусом `completed` и `RUN_REPORT.md` с `No tasks selected.`, без создания ветки/worktree и вызовов OpenCode; ошибка входа → код `2`; тесты покрывают все ветки, включая запуск из подкаталога; gate зелёный.

- [x] T024 [US1] Реализовать цикл `approved`: router → executor → gates → reviewer → коммит + `[x]` + state/report в `src/orchestrator/cli.py` и тесты в `tests/test_cli_flow.py`
  - **id**: `T024`
  - **scope_files**: `src/orchestrator/cli.py`, `tests/test_cli_flow.py`
  - **data-model**: `data-model.md` — `RouterDecision.executor`, `RouterDecision.reviewer`, `RouterDecision.gate`, `RouterDecision.scope_files`, `RouterDecision.max_again`, `RouterDecision.max_denied`, `ReviewerDecision.verdict`, `ReviewerDecision.fix_prompt`, `ReviewerDecision.reason`, `TaskState.status`, `TaskState.max_again`, `TaskState.max_denied`, `TaskState.baseline_commit`, `TaskState.last_commit`, `TaskState.history`, `HistoryEntry.timestamp`, `HistoryEntry.event`, `HistoryEntry.verdict`, `HistoryEntry.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_cli_flow.py" -v`
  - **approved**: успешный сценарий вызывает router/executor/reviewer через моки, проверяет, что router только сужает глобальные лимиты и получает валидный `verdict`, проходит gates (argv-команды без shell), создаёт ровно один коммит с изменениями задачи и `[x]` в `tasks.md`, записывает SHA в `state.json`, историю `approved`, `RUN_REPORT.md` со статусом `completed`; `[x]`-задачи пропускаются, следующая `- [ ]` обрабатывается после коммита; служебные файлы не в коммите; невалидный JSON router (включая строковый `gate`) повторяется не более 3 раз, затем `failed`/`router_invalid_json` с кодом `3`, executor не стартует, предыдущие коммиты сохраняются; во все промпты router/executor/reviewer передаётся только сжатая выжимка конституции, полный текст `constitution.md` не включается; тесты проверяют это на временном git-репозитории; gate зелёный.

**Checkpoint**: MVP US1 работает независимо.

---

## Phase 4: User Story 2 - Безопасные отказы и отклонения (Priority: P2)

**Goal**: `again`/`denied`, жёсткие gates, лимиты `max_again`/`max_denied`,
откат и запись доказательств в `rejected.json`.

**Independent Test**: Мок reviewer последовательно возвращает `again`, `denied`,
невалидный JSON; проверить откат, отсутствие коммита, лимиты и состав
`rejected.json`.

- [x] T025 [US2] Реализовать обработку `again` и лимита `max_again` в `src/orchestrator/cli.py` и тесты в `tests/test_cli_flow.py`
  - **id**: `T025`
  - **scope_files**: `src/orchestrator/cli.py`, `tests/test_cli_flow.py`
  - **data-model**: `data-model.md` — `ReviewerDecision.verdict`, `ReviewerDecision.fix_prompt`, `ReviewerDecision.reason`, `TaskState.again_count`, `TaskState.max_again`, `HistoryEntry.event`, `HistoryEntry.verdict`, `HistoryEntry.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_cli_flow.py" -v`
  - **approved**: `verdict: "again"` не создаёт коммит, увеличивает `again_count`, передаёт `fix_prompt` executor в тот же worktree с сохранением изменений; новый промпт executor также содержит только сжатую выжимку конституции без полного текста; при `again_count == max_again` (эффективный лимит задачи) следующее `again` превращается в `denied`/`max_again_exhausted` с откатом, записью в `rejected.json` и инкрементом `denied_count`; тесты покрывают границу и превышение; gate зелёный.

- [x] T026 [US2] Реализовать `denied`, `gate_failed`, `gate_timeout`, `unapproved_dependency`, `audio_domain_violation`, `invalid_review`, откат, `rejected.json` и `max_denied` в `src/orchestrator/cli.py` и тесты в `tests/test_cli_flow.py`
  - **id**: `T026`
  - **scope_files**: `src/orchestrator/cli.py`, `tests/test_cli_flow.py`
  - **data-model**: `data-model.md` — `ReviewerDecision.verdict`, `ReviewerDecision.reason`, `RejectedEntry.task_id`, `RejectedEntry.verdict`, `RejectedEntry.reason`, `RejectedEntry.again_count`, `RejectedEntry.denied_count`, `RejectedEntry.timestamp`, `RejectedEntry.diff`, `RejectedEntry.gate_log`, `RejectedEntry.last_prompt`, `TaskState.denied_count`, `TaskState.max_denied`, `TaskState.status`
  - **gate**: `python -m unittest discover -s tests -p "test_cli_flow.py" -v`
  - **approved**: `verdict: "denied"`/`scope_violation`/`gate_failed`/`gate_timeout`/`unapproved_dependency`/`audio_domain_violation`/`invalid_review` не создают коммит, откатывают worktree, оставляют `- [ ]`, увеличивают `denied_count`, добавляют в `rejected.json` запись со всеми обязательными полями (diff снят до отката, gate_log и last_prompt заполнены); невалидный reviewer (включая поле `status` или отсутствие `verdict`) не повторяется; при `denied_count >= max_denied` (эффективный лимит задачи) задача становится `final_rejected` без возврата router, иначе причина передаётся router; тесты покрывают каждый путь, включая `gate_timeout` без повтора и без инфраструктурного кода `3`; gate зелёный.

**Checkpoint**: US1 и US2 работают; отказы не оставляют следов в коммитах.

---

## Phase 5: User Stories 3–4 - Устойчивость к сбоям, чистая остановка и повтор отклонённых (Priority: P3)

**Goal**: `STOP`-файл, повторы `429`/таймаут/падение OpenCode CLI, корректные
коды возврата, `retry-rejected` (FR-040); `status` реализуется в T022 по
FR-039.

**Independent Test**: Мок OpenCode отвечает `429`/таймаутом/падением; создать
`STOP` на разных этапах; проверить откат, state/report, коды возврата и
`retry-rejected`.

- [x] T027 [US3] Реализовать `STOP`-checkpoints, инфраструктурные повторы, обработку внутренних исключений и коды возврата в `src/orchestrator/cli.py` и тесты в `tests/test_cli_flow.py`
  - **id**: `T027`
  - **scope_files**: `src/orchestrator/cli.py`, `tests/test_cli_flow.py`
  - **data-model**: `data-model.md` — `RunState.status`, `RunState.finished_at`, `RunState.exit_code`, `RunState.error`, `RunState.stop_file`, `TaskState.status`, `HistoryEntry.event`, `HistoryEntry.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_cli_flow.py" -v`
  - **approved**: `STOP` проверяется по каноническому `<repo_root>/STOP` перед задачей, каждым вызовом OpenCode и коммитом, в том числе при запуске из подкаталога (корень из `git rev-parse --show-toplevel`); остановка откатывает незакоммиченную задачу, не ставит `[x]`, не удаляет `STOP`, пишет `stopped` в state/report; `429`/таймаут/падение OpenCode после 3 попыток откатывают задачу, не пишут в `rejected.json`, не меняют `denied_count`, дают `failed` и код `3`; `gate_timeout` обрабатывается как `denied` (T026), а не как инфраструктурный `failed`; `router_invalid_json` после 3 попыток даёт `failed` и код `3`; необработанное внутреннее исключение откатывает незакоммиченную задачу, пишет `failed`/ошибку в state/report и даёт код `4`; коды `0/1/2/3/4` соответствуют контракту; тесты покрывают каждый сценарий; gate зелёный.

- [x] T028 [US4] Реализовать `retry-rejected` по FR-040 в `src/orchestrator/cli.py` и тесты в `tests/test_cli_flow.py`
  - **id**: `T028`
  - **scope_files**: `src/orchestrator/cli.py`, `tests/test_cli_flow.py`
  - **spec**: FR-040
  - **data-model**: `data-model.md` — `RunState.mode`, `RunState.run_id`, `RunState.worktree_path`, `RunState.run_options`, `TaskState.again_count`, `TaskState.denied_count`, `TaskState.status`, `RejectedEntry.task_id`
  - **gate**: `python -m unittest discover -s tests -p "test_cli_flow.py" -v`
  - **approved**: `retry-rejected` читает и валидирует `rejected.json` (отсутствие файла — пустая очередь), выбирает все уникальные ID или только указанные `--task`, оставляет задачи, которые всё ещё `- [ ]` в `tasks.md`, создаёт новый прогон (`mode: "retry-rejected"`) с нулевыми счётчиками, глобальными `run_options.max_again`/`max_denied` (config/CLI) и новым worktree при наличии выбранных задач, только дополняет `rejected.json` и не очищает его, атомарно заменяет `state.json`/`RUN_REPORT.md`; пустая очередь → код `0`, `completed`, `No tasks selected.` в отчёте и отсутствие новых ветки/worktree; явный отсутствующий или уже `[x]` ID → код `2` без изменений; `--dry-run` печатает выбранные ID и ничего не пишет; тесты покрывают все ветки; gate зелёный.

**Checkpoint**: Все четыре пользовательские истории независимо проверяемы; `status` реализован в T022 (FR-039), `retry-rejected` — в T028 (FR-040).

---

## Phase 6: Отдельные unit-тесты конечного автомата

**Purpose**: Выделенная фаза unit-тестов переходов состояний, лимитов,
откатов и `rejected.json` на `tests/test_state_machine.py` (без реального
OpenCode и сети, с временным git-репозиторием и моками).

**Prerequisite**: T022–T028 завершены. Все задачи меняют один файл, поэтому
выполняются последовательно (без `[P]`).

- [x] T029 Unit-тесты `approved` и `again`: коммит/`[x]`, отсутствие коммита при `again`, `fix_prompt`, тот же worktree, счётчики и история в `tests/test_state_machine.py`
  - **id**: `T029`
  - **scope_files**: `tests/test_state_machine.py`
  - **data-model**: `data-model.md` — `TaskState.status`, `TaskState.again_count`, `TaskState.denied_count`, `TaskState.last_commit`, `HistoryEntry.event`, `HistoryEntry.verdict`, `HistoryEntry.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_state_machine.py" -v`
  - **approved**: unit-тесты изолированно проверяют переходы `approved` (ровно один коммит, `[x]`, `last_commit`, история) и `again` (`again_count + 1`, нет коммита, `fix_prompt` передан executor, worktree не пересоздан); промпты всех ролей содержат сжатую выжимку конституции и не содержат полный текст `constitution.md`; тесты не обращаются к сети/реальному OpenCode; gate зелёный, изменён только `tests/test_state_machine.py`.

- [x] T030 Unit-тесты `denied`/`invalid_review`/`gate_failed`/`gate_timeout`/`unapproved_dependency`/`audio_domain_violation`: откат, отсутствие коммита, запись `rejected.json` с diff, gate_log и last_prompt в `tests/test_state_machine.py`
  - **id**: `T030`
  - **scope_files**: `tests/test_state_machine.py`
  - **data-model**: `data-model.md` — `RejectedEntry.task_id`, `RejectedEntry.verdict`, `RejectedEntry.reason`, `RejectedEntry.again_count`, `RejectedEntry.denied_count`, `RejectedEntry.timestamp`, `RejectedEntry.diff`, `RejectedEntry.gate_log`, `RejectedEntry.last_prompt`, `TaskState.status`, `TaskState.denied_count`
  - **gate**: `python -m unittest discover -s tests -p "test_state_machine.py" -v`
  - **approved**: тесты проверяют для каждого пути отказа (включая `gate_timeout` без повтора, `unapproved_dependency` fail/pass и `audio_domain_violation`: fail/pass при `enabled: true`, skip/pass при `enabled: false`) откат к baseline, отсутствие коммита и `[x]`, `denied_count + 1`, запись в `rejected.json` со всеми полями и непустыми diff/gate_log/last_prompt там, где применимо; невалидный JSON reviewer не вызывает повторный reviewer; gate зелёный.

- [x] T031 Unit-тесты лимитов `max_again` и `max_denied`: граница, превышение, накопительные счётчики, неизменяемость лимитов при повторном вызове router, отсутствие бесконечного цикла в `tests/test_state_machine.py`
  - **id**: `T031`
  - **scope_files**: `tests/test_state_machine.py`
  - **data-model**: `data-model.md` — `RunState.run_options`, `TaskState.again_count`, `TaskState.denied_count`, `TaskState.max_again`, `TaskState.max_denied`, `TaskState.status`, `HistoryEntry.event`
  - **gate**: `python -m unittest discover -s tests -p "test_state_machine.py" -v`
  - **approved**: тесты подтверждают, что глобальные лимиты заданы до старта и зафиксированы в `run_options`; router может только сужать их (`1 <= router <= global`); значения выше глобального или ранее зафиксированного эффективного лимита при повторном вызове router отклоняются как невалидный router JSON и не меняют `TaskState.max_again`/`max_denied`; ровно `max_again` принятых `again` и принудительный `denied`/`max_again_exhausted` на следующем; `max_denied` отказов до `final_rejected`; счётчики не сбрасываются после отката/возврата router; после `final_rejected` router не вызывается; все циклы завершаются за конечное число шагов; gate зелёный.

- [x] T032 Unit-тесты `STOP`, `router_invalid_json`, инфраструктурных сбоев и внутреннего исключения: checkpoints, откат, `failed`/`stopped`, отсутствие записи в `rejected.json` и корректные коды возврата в `tests/test_state_machine.py`
  - **id**: `T032`
  - **scope_files**: `tests/test_state_machine.py`
  - **data-model**: `data-model.md` — `RunState.status`, `RunState.finished_at`, `RunState.exit_code`, `RunState.error`, `RunState.stop_file`, `TaskState.status`, `HistoryEntry.event`, `HistoryEntry.reason`
  - **gate**: `python -m unittest discover -s tests -p "test_state_machine.py" -v`
  - **approved**: тесты проверяют `STOP` по `<repo_root>/STOP` до задачи, во время вызова и после коммита, включая запуск из подкаталога (откат незакоммиченного, `[x]` только у закоммиченной задачи, `STOP` не удаляется); невалидный JSON router 3 попытки → `failed`/`router_invalid_json`, executor не стартует, код `3`, предыдущие коммиты сохранены; `429`/таймаут/падение OpenCode после 3 попыток → `failed` без `rejected.json` и без роста `denied_count`, код `3`; `gate_timeout` → `denied`, запись в `rejected.json`, не `failed`/код `3`; необработанное внутреннее исключение → откат незакоммиченной задачи, `failed`, запись в state/report, код `4`; коды `0`/`1`/`2`/`3`/`4` соответствуют контракту; gate зелёный.

**Checkpoint**: Обязательные unit-тесты конечного автомата выделены, изолированы и зелёные.

---

## Phase 7: Подготовка репозитория к публикации на GitHub

**Purpose**: README, примеры без секретов и локальных путей, `.gitignore`;
проверка лицензии GPL-3.0 и готовности к публичному репозиторию.
**Трассировка**: FR-041 (готовность к публикации на GitHub) и SC-011.

**License gate**: `LICENSE` не изменяется и остаётся GPL-3.0. Задачи ниже не
добавляют MIT; T036 проверяет соответствие README и LICENSE конституции.

- [x] T033 [P] Добавить `.gitignore` для `.speckit-orchestrator/`, `.env`, `__pycache__/`, `*.pyc`, `.venv/` в `.gitignore` (FR-041)
  - **id**: `T033`
  - **scope_files**: `.gitignore`
  - **spec**: FR-041
  - **gate**: `python -c "from pathlib import Path; lines = Path('.gitignore').read_text(encoding='utf-8').splitlines(); required = ['.speckit-orchestrator/', '.env', '__pycache__/', '*.pyc', '.venv/']; assert all(x in lines for x in required)"`
  - **approved**: `.gitignore` содержит все обязательные шаблоны, не игнорирует исходники/тесты/README/примеры; gate зелёный, изменён только `.gitignore`.

- [x] T034 [P] Подготовить `.env.example` только с именами env-переменных без значений и локальных путей (FR-041)
  - **id**: `T034`
  - **scope_files**: `.env.example`
  - **spec**: FR-041
  - **gate**: `python -c "from pathlib import Path; lines = [l.strip() for l in Path('.env.example').read_text(encoding='utf-8').splitlines() if l.strip() and not l.strip().startswith('#')]; assert lines and all(l.endswith('=') for l in lines)"`
  - **approved**: `.env.example` содержит комментарий о недопустимости коммита ключей и только строки вида `KEY=`; нет значений, реальных ключей, локальных путей и правил аудио-проекта; gate зелёный, изменён только `.env.example`.

- [x] T035 [P] Подготовить `config.example.json` без ключей и локальных путей, валидный по `validate_config` (FR-041)
  - **id**: `T035`
  - **scope_files**: `config.example.json`
  - **spec**: FR-041
  - **gate**: `python -c "import sys, json; sys.path.insert(0, 'src'); from pathlib import Path; from orchestrator.schemas import validate_config; validate_config(json.loads(Path('config.example.json').read_text(encoding='utf-8')))" && python -m unittest discover -s tests -p "test_schemas.py" -v`
  - **approved**: `config.example.json` проходит `validate_config`, содержит `models.router`, `routes`, `limits.max_again`/`limits.max_denied`, `dependencies.approved: []`, `gates.audio_domain` с `enabled: false` и `markers: []`, `timeout_seconds: 1800`, `opencode_bin`, `worktree` с `path: null`, `branch: null`, `base_ref: "HEAD"`, `state_dir`; не содержит запрещённых fallback-полей `models.executor`, `models.reviewer`, `routing.default`; нет ключей, токенов, абсолютных и локальных путей; gate зелёный, изменён только `config.example.json`.

- [x] T036 Подготовить `README.md` к публикации на GitHub (FR-041): установка, `run`/`status`/`retry-rejected`, конфиг, глобальные лимиты, контракт reviewer `verdict`, argv-команды `gate` без shell, `gate_timeout` как `denied` без повтора, `<repo_root>/STOP`, `router_invalid_json` (код `3`), внутреннее исключение (код `4`), артефакты, секреты, тесты, лицензия GPL-3.0; проверить отсутствие MIT и локальных путей
  - **id**: `T036`
  - **scope_files**: `README.md`
  - **spec**: FR-041
  - **gate**: `python -c "from pathlib import Path; readme = Path('README.md').read_text(encoding='utf-8'); license_text = Path('LICENSE').read_text(encoding='utf-8'); required = ['GPL-3.0', 'speckit-orchestrator run', 'speckit-orchestrator status', 'speckit-orchestrator retry-rejected', 'python -m unittest discover -s tests -v']; assert all(x in readme for x in required); assert 'MIT' not in readme; assert 'GNU GENERAL PUBLIC LICENSE' in license_text and 'Version 3' in license_text" && python -m unittest discover -s tests -v`
  - **approved**: README описывает установку, требования (`git`, `opencode`), три команды, `config.json` с `limits.max_again`/`limits.max_denied`, `dependencies.approved` и опциональным `gates.audio_domain` (по умолчанию выключен) без fallback-полей, детерминированный `unapproved_dependency` и список manifest-файлов, контракт reviewer с полем `verdict`, argv-команды `gate` без shell, `gate_timeout` как `denied` без повтора, `<repo_root>/STOP`, `router_invalid_json` (код `3`), внутреннее исключение (код `4`), `state.json`/`rejected.json`/`RUN_REPORT.md`, политику env-секретов, запуск тестов и GPL-3.0; нет MIT, реальных ключей, локальных путей и зашитых правил аудио-проекта; `LICENSE` остаётся GPL-3.0; полный набор тестов зелёный; изменён только `README.md`.

**Checkpoint**: Репозиторий готов к публикации на GitHub; LICENSE — GPL-3.0; примеры безопасны; все тесты зелёные.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: T001 и T002 независимы (`[P]`), могут выполняться параллельно.
- **Foundational (Phase 2)**: зависит от T001–T002; первые задачи модулей
  T003, T006, T011, T014, T019 могут идти параллельно (`[P]`), остальные задачи
  каждого модуля последовательны из-за общего файла. Блокирует все истории.
- **US1 (Phase 3)**: T022 → T023 → T024; зависит от Phase 2.
- **US2 (Phase 4)**: T025 → T026; зависит от T024.
- **US3 (Phase 5)**: T027; зависит от T026.
- **US4 (Phase 5)**: T022 (`status`, FR-039) → T028 (`retry-rejected`, FR-040);
  T028 зависит от T027.
- **State machine tests (Phase 6)**: T029 → T030 → T031 → T032; зависят от
  T028 (весь CLI готов), последовательны из-за общего файла.
- **Publication (Phase 7)**: T033, T034, T035 могут идти параллельно (`[P]`)
  после T021 (нужен `validate_config`); T036 зависит от T033–T035 и T032
  (полный suite). Все задачи привязаны к FR-041/SC-011.

### User Story Dependencies

- **US1 (P1, MVP)**: после Phase 2; даёт рабочий `run` с `approved` и
  CLI-каркас, включая `status`.
- **US2 (P2)**: после US1; добавляет `again`/`denied`/gates/limits/rejected.
- **US3 (P3)**: после US2; добавляет `STOP`, инфраструктурные сбои и коды
  возврата.
- **US4 (P3)**: `status` (T022, FR-039) и `retry-rejected` (T028, FR-040);
  `retry-rejected` зависит от US3 (коды возврата и новый прогон).

### Within Each Story

- В каждой задаче с тестами: сначала падающий тест, затем минимальная
  реализация; gate задачи должен быть зелёным до `approved`.
- Сначала моки/чистые функции, затем интеграция в общий цикл `cli.py`.
- Задача считается завершённой только при соблюдении `scope_files` и
  критерия `approved`.

### Parallel Opportunities

- Phase 1: T001 и T002.
- Phase 2: T003, T006, T011, T014, T019 (разные модули и тестовые файлы).
- Phase 7: T033, T034, T035 (разные файлы).

```bash
# Пример параллельного старта Phase 2 после T001-T002:
T003  # spec_bridge parse
T006  # schemas core
T011  # runner process
T014  # gates worktree
T019  # state_store atomic
```

---

## Implementation Strategy

### MVP First (US1 Only)

1. Выполнить Phase 1 (T001–T002).
2. Выполнить Phase 2 (T003–T021) — общие модули.
3. Выполнить Phase 3 (T022–T024) — `run`/`status`, `approved`, dry-run,
   `--max-tasks`, коммит и `[x]`.
4. Остановиться и проверить US1 по quickstart-сценариям 1–3.

### Incremental Delivery

1. Setup + Foundational → Foundation готова.
2. US1 → MVP: ночной прогон `approved`-задач и CLI-каркас (`status`).
3. US2 → безопасные отказы, лимиты и `rejected.json`.
4. US3 → `STOP`, `429`/таймаут/падение OpenCode, коды возврата.
5. US4 → `status` (FR-039) и `retry-rejected` (FR-040).
6. Phase 6 → отдельные unit-тесты конечного автомата.
7. Phase 7 → публикация на GitHub (FR-041), README, примеры, проверка GPL-3.0.

### Nightly Cycle Rule

Каждая задача из этого файла — атомарный шаг для `router -> executor -> gates ->
reviewer`: `scope_files` ограничивает изменения, `gate` проверяет результат,
`approved` фиксирует измеримое условие приёмки. Задачи с общим файлом не
параллелятся; `[P]` используется только для независимых файлов.

---

## Notes

- `[P]` = разные файлы, нет зависимости от незавершённых задач.
- `[US1]`/`[US2]`/`[US3]`/`[US4]` — трассировка к пользовательским историям.
- T022 привязан к FR-039 (`status`), T028 — к FR-040 (`retry-rejected`).
- T029–T032 — отдельно выделенные unit-тесты конечного автомата.
- T033–T036 — отдельно выделенная подготовка репозитория к публикации на GitHub (FR-041/SC-011).
- `LICENSE` остаётся GPL-3.0; MIT не добавляется без MAJOR-изменения
  конституции.
- Секреты и локальные пути не попадают в примеры, README, тесты и коммиты.
