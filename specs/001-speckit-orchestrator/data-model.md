# Data Model: Speckit Orchestrator

**Feature**: `specs/001-speckit-orchestrator/spec.md`

## 1. Task (`tasks.md`)

Представляется dataclass `Task` в `spec_bridge.py`; в JSON не сохраняется как
отдельная сущность, но входит в `state.json` и `rejected.json` через `task_id`.

| Поле | Тип | Правила |
|---|---|---|
| `id` | string | `T\d{3,}` из строки задачи; иначе `task-<line_number>` |
| `line_index` | int | 0-based индекс строки в `tasks.md` |
| `line_number` | int | 1-based номер строки для state/report |
| `title` | string | Текст задачи без маркера `- [ ]` / `- [x]` |
| `checked` | bool | `true` для `- [x]`, `false` для `- [ ]` |

Правила: обрабатываются только строки, начинающиеся с `- [ ]` или `- [x]`
(допускаются ведущие пробелы списка); порядок задач сохраняется; `[x]`
пропускается; остальной текст файла не изменяется; обновление меняет только
маркер нужной строки и сохраняет переводы строк.

## 2. Configuration (`config.json`)

Валидируется `validate_config` в `schemas.py`. Секреты запрещены.

| Поле | Тип | Правила |
|---|---|---|
| `models.router` | string | Непустая строка модели/маршрута для вызова router |
| `routes` | object | Непустой словарь `route_name -> model_id`; все значения — непустые строки |
| `limits.max_again` | int | `>= 1`; глобальный лимит `again` до старта прогона; CLI `--max-again` переопределяет |
| `limits.max_denied` | int | `>= 1`; глобальный лимит `denied` до старта прогона; CLI `--max-denied` переопределяет |
| `dependencies.approved` | array[string] | Необязательно, по умолчанию `[]`; нормализованные имена пакетов, явно разрешённых в конфиге; элементы — непустые строки |
| `gates.audio_domain.enabled` | bool | Необязательно, по умолчанию `false`; при `true` список `markers` обязан быть непустым |
| `gates.audio_domain.markers` | array[string] | Необязательно, по умолчанию `[]`; непустые строки-маркеры для опционального гейта; в коде оркестратора жёстко не задаются |
| `timeout_seconds` | int | `>= 1`; значение по умолчанию 1800 |
| `opencode_bin` | string | Непустая строка; по умолчанию `"opencode"` |
| `worktree.base_ref` | string | Непустая строка; по умолчанию `"HEAD"` |
| `worktree.path` | string \| null | Относительный путь или `null` (автогенерация) |
| `worktree.branch` | string \| null | Имя ветки или `null` (автогенерация) |
| `state_dir` | string | Относительный путь; по умолчанию `".speckit-orchestrator"` |

Дополнительные поля запрещены. Fallback-поля `models.executor`,
`models.reviewer` и `routing.default` запрещены. Глобальные
`limits.max_again`/`limits.max_denied` задаются до старта прогона в конфиге или
CLI и фиксируются в `RunState.run_options`. Router обязан выбрать `executor` и
`reviewer` из `routes`; неизвестный маршрут — `SchemaError`, fallback
отсутствует. `dependencies.approved` и `gates.audio_domain` необязательны:
отсутствие ключа эквивалентно значениям по умолчанию (`[]`, `false`, `[]`).

### 2.1. `unapproved_dependency`: детерминированный алгоритм

**Manifest-файлы** (repo-relative пути; сопоставление по имени файла в любом
каталоге worktree):

- Python: `pyproject.toml`, `requirements*`;
- Rust: `Cargo.toml`, `Cargo.lock`;
- JavaScript/TypeScript: `package.json`, `package-lock.json`,
  `npm-shrinkwrap.json`, `pnpm-lock.yaml`, `yarn.lock`;
- .NET: `*.csproj`, `Directory.Packages.props`;
- Java/Kotlin: `build.gradle`, `build.gradle.kts`, `libs.versions.toml`;
- Go: `go.mod`, `go.sum`.

**Алгоритм:**

1. Из staged diff относительно baseline берутся только добавленные строки
   (`+`, кроме `+++`) изменённых manifest-файлов; удалённые строки и
   комментарии игнорируются. Для lock-файлов извлекаются имена новых пакетов
   (включая транзитивные).
2. Для каждого формата извлекается идентификатор пакета:
   - Python: имя зависимости до extras/версии/оператора/маркера (`[<>=!~;@]`),
     включая `[project].dependencies`, optional/group/poetry-зависимости и
     строки `requirements*`;
   - Cargo: ключи зависимостей в `[dependencies]`/`[dev-dependencies]`/
     `[build-dependencies]`/`[workspace.dependencies]`/target-секциях и
     `[[package]] name` в `Cargo.lock`;
   - npm: ключи `dependencies`/`devDependencies`/`optionalDependencies`/
     `peerDependencies` в `package.json`; новые пакеты из lock-файлов
     (`node_modules/<name>` для package-lock, заголовки пакетов yarn.lock,
     package snapshots pnpm-lock.yaml);
   - .NET: `Include` в `PackageReference` и `PackageVersion`;
   - Gradle/Version Catalog: координаты `group:artifact` из добавленных
     dependency-строк и `module`/`group`+`name` из `libs.versions.toml`;
   - Go: пути модулей из добавленных строк `require` в `go.mod` и заголовков
     модулей в `go.sum` (без версии).
3. Имена нормализуются: обрезка пробелов, нижний регистр; для Python
   последовательности `[-_.]+` заменяются на `-` (PEP 503); для npm
   сохраняется `@scope/name`; для Gradle/Go/Cargo/.NET — нижний регистр без
   изменения разделителей.
4. Множество разрешённых пакетов = нормализованные записи
   `dependencies.approved` из конфига, объединённые с нормализованными
   токенами имени пакета, явно присутствующими в тексте задачи. Токен задачи —
   последовательность, начинающаяся с `@`/буквы/цифры и содержащая буквы,
   цифры, `.`, `_`, `-`, `/`; вокруг токена допускаются кавычки/backticks и
   знаки препинания.
5. Если `added_packages - allowed_packages` непусто, gate возвращает
   `denied` с причиной `unapproved_dependency`; в `gate_log` перечисляются
   нормализованные новые пакеты и отсутствующие разрешения. Пустая разница —
   gate пройден.

### 2.2. `audio_domain_violation`: опциональный гейт

- Гейт управляется `gates.audio_domain.enabled` (по умолчанию `false`).
- При `enabled: false` проверка пропускается и не может дать отказ
  (`skip`/`pass`), даже если в diff есть произвольные строки.
- При `enabled: true` `markers` обязан быть непустым; маркеры передаются
  только через конфиг или тестовые фикстуры. Код оркестратора не содержит
  зашитых правил/маркеров аудио-проекта.
- Проверка ищет в добавленных строках staged diff (без учёта регистра) любое
  вхождение маркера из `markers`; совпадение даёт `denied` с причиной
  `audio_domain_violation`, несовпадение — pass. `gate_log` фиксирует
  включённость гейта и сработавшие маркеры.

## 3. RouterDecision (JSON-ответ router)

| Поле | Тип | Правила |
|---|---|---|
| `executor` | string | Ключ из `config.routes`, непустой; fallback отсутствует |
| `reviewer` | string | Ключ из `config.routes`, непустой; fallback отсутствует |
| `gate` | array[array[string]] | Непустой массив непустых argv-массивов; каждый argv — непустой массив непустых строк, первый элемент — исполняемый файл/команда; строковые команды и shell запрещены |
| `scope_files` | array[string] | Непустой массив относительных POSIX-путей/glob без `..` и абсолютных путей |
| `max_again` | int | `>= 1`; только сужает глобальный `limits.max_again` и ранее зафиксированный эффективный лимит задачи |
| `max_denied` | int | `>= 1`; только сужает глобальный `limits.max_denied` и ранее зафиксированный эффективный лимит задачи |

Строгие правила: все 6 полей обязательны; дополнительные поля запрещены; `bool`
не является `int`. `gate` исполняется только как argv без shell. Каждая
gate-команда ограничена таймаутом; при таймауте процесс завершается, оставшиеся
команды не запускаются, повтора нет, задача получает `denied` с причиной
`gate_timeout`. `max_again`/`max_denied` больше глобального лимита, равны нулю
или больше эффективного лимита, уже зафиксированного для задачи, делают ответ
router невалидным: ошибка парсинга/валидации → повтор до 3 попыток, затем
остановка прогона с `router_invalid_json` и кодом `3`. Задавать лимиты с нуля
или увеличивать их повторным вызовом router запрещено.

## 4. ReviewerDecision (JSON-ответ reviewer)

| Поле | Тип | Правила |
|---|---|---|
| `verdict` | string | Только `approved`, `again`, `denied`; поле `status` запрещено |
| `fix_prompt` | string | При `again` — непустая; при `approved`/`denied` — пустая |
| `reason` | string | Непустая всегда |

Строгие правила: все 3 поля обязательны; дополнительные поля запрещены; поле
`status` в контракте reviewer запрещено. Любое нарушение → `denied` с причиной
`invalid_review` (без повтора reviewer). Внутреннее состояние, история и
`rejected.json` используют то же поле `verdict`; в `rejected.json` запись всегда
имеет `verdict: "denied"`.

## 5. TaskState (элемент `state.json.tasks`)

| Поле | Тип | Правила |
|---|---|---|
| `task_id` | string | Совпадает с ключом словаря |
| `line_number` | int | `>= 1` |
| `title` | string | Непустая строка |
| `status` | string | `pending`, `running`, `approved`, `denied`, `final_rejected`, `failed`, `stopped` |
| `again_count` | int | `>= 0`; накопительный за прогон |
| `denied_count` | int | `>= 0`; накопительный за прогон |
| `max_again` | int \| null | Эффективный лимит задачи: `>= 1` и `<=` глобального `limits.max_again`; `null` до первого router, затем фиксируется до старта executor и не увеличивается |
| `max_denied` | int \| null | Эффективный лимит задачи: `>= 1` и `<=` глобального `limits.max_denied`; `null` до первого router, затем фиксируется до старта executor и не увеличивается |
| `baseline_commit` | string \| null | SHA базовой точки задачи |
| `last_commit` | string \| null | SHA одобренного коммита |
| `history` | array[HistoryEntry] | Причины и события по задаче в хронологическом порядке |

### HistoryEntry

| Поле | Тип | Правила |
|---|---|---|
| `timestamp` | string | ISO 8601 UTC |
| `event` | string | `router_selected`, `again`, `denied`, `gate_failed`, `invalid_review`, `max_again_exhausted`, `max_denied_reached`, `approved`, `infra_error`, `stopped`, `retry_reset` |
| `verdict` | string \| null | `approved`, `again`, `denied` или `null` для инфраструктурных/служебных событий |
| `reason` | string | Непустая строка с причиной/пояснением |

## 6. RunState (`state.json`)

| Поле | Тип | Правила |
|---|---|---|
| `schema_version` | int | `1` |
| `run_id` | string | Уникальный ID прогона, например `YYYYMMDD-HHMMSS-<short>` |
| `mode` | string | `run` или `retry-rejected` |
| `status` | string | `running`, `completed`, `stopped`, `failed` |
| `started_at` | string | ISO 8601 UTC |
| `updated_at` | string | ISO 8601 UTC |
| `finished_at` | string \| null | ISO 8601 UTC или `null` |
| `repo_root` | string | Абсолютный путь основного репозитория |
| `worktree_path` | string | Абсолютный путь worktree прогона; для пустого прогона — зарезервированный путь без создания worktree |
| `branch` | string | Имя ветки прогона; для пустого прогона — зарезервированное имя без создания ветки |
| `tasks_path` | string | Нормализованный абсолютный путь к `tasks.md` (в основном репозитории) |
| `config_path` | string | Нормализованный абсолютный путь к `config.json` |
| `constitution_path` | string | Нормализованный абсолютный путь к `constitution.md` |
| `stop_file` | string | Абсолютный канонический путь `<repo_root>/STOP`; тот же файл проверяется при запуске из подкаталога |
| `run_options` | object | `{ "max_tasks": int \| null, "timeout_seconds": int, "max_again": int, "max_denied": int }`; глобальные лимиты заданы до старта прогона |
| `current_task_id` | string \| null | ID задачи в работе |
| `exit_code` | int \| null | Итоговый код возврата |
| `error` | string \| null | Текст инфраструктурной/внутренней ошибки |
| `tasks` | object | Словарь `task_id -> TaskState` |

Дополнительные поля запрещены. `state.json` перезаписывается атомарно после
каждого перехода; существующий файл перед новым прогоном валидируется, при
повреждении запуск останавливается без перезаписи. Относительные
`tasks_path`/`config_path`/`constitution_path` из старого state v1 при чтении
разрешаются от `repo_root` в памяти без перезаписи источника; новые записи всегда
содержат абсолютные пути. Пустой не-dry-run прогон
имеет `status: "completed"`, `exit_code: 0`, `current_task_id: null` и пустой
`tasks`; зарезервированные `worktree_path`/`branch` не означают создание
worktree или ветки.

## 7. RejectedEntry (`rejected.json`)

`rejected.json` — JSON-массив объектов `RejectedEntry`; создаётся при первом
отказе и только дополняется.

| Поле | Тип | Правила |
|---|---|---|
| `task_id` | string | ID отклонённой задачи |
| `verdict` | string | Всегда `"denied"` |
| `reason` | string | Непустая причина (`invalid_review`, `scope_violation`, `gate_failed`, `gate_timeout`, `max_again_exhausted`, `max_denied_reached`, `secret_detected`, `line_limit_exceeded`, `unapproved_dependency`, `audio_domain_violation` и т.п.) |
| `again_count` | int | `>= 0` на момент отказа |
| `denied_count` | int | `>= 1` на момент отказа |
| `timestamp` | string | ISO 8601 UTC |
| `diff` | string | Унифицированный diff всех изменений задачи до отката; пустая строка, если изменений нет |
| `gate_log` | string | Команды, коды возврата и вывод последнего запуска gates; причина, если gates не запускались |
| `last_prompt` | string | Точный последний промпт, отправленный OpenCode в рамках задачи; пустая строка, если вызова не было |

Дополнительные поля запрещены. Инфраструктурные сбои (`429` после повторов,
таймаут OpenCode, падение CLI, ошибка коммита, невалидный JSON router после
трёх попыток) в `rejected.json` не добавляются и `denied_count` не увеличивают.
Таймаут gate-команды, напротив, является `denied`/`gate_timeout` и добавляется
в `rejected.json` с инкрементом `denied_count`.

## 8. State Transitions

### Задача

```text
pending
  └─ router выдал маршрут → running
       ├─ approved (gates OK + reviewer approved) → approved (коммит + [x])
       ├─ again (again_count < max_again) → running (again_count += 1)
       ├─ again (again_count == max_again) → denied/max_again_exhausted → откат
       ├─ denied / gate fail / gate_timeout / invalid reviewer → откат + rejected.json
       │    ├─ denied_count < max_denied → running (повторный router)
       │    └─ denied_count >= max_denied → final_rejected
       ├─ STOP (<repo_root>/STOP) → stopped (откат, [ ] остаётся)
       ├─ инфраструктурный сбой OpenCode после 3 попыток → failed (откат, прогон стоп)
       ├─ невалидный JSON router после 3 попыток → failed (router_invalid_json, executor не стартует)
       └─ необработанное внутреннее исключение → failed (откат незакоммиченного, exit 4)
```

### Прогон

```text
running
  ├─ все выбранные задачи approved / нет задач → completed (exit 0)
  ├─ STOP в checkpoint → stopped (exit 0, если нет denied/ошибок)
  ├─ есть denied после завершения/остановки → completed|stopped (exit 1)
  ├─ ошибка входа/состояния → failed (exit 2, без изменений)
  ├─ инфраструктурный сбой после повторов / router_invalid_json → failed (exit 3)
  └─ необработанная внутренняя ошибка → failed (exit 4, откат незакоммиченного)
```

### Счётчики

- `again_count` увеличивается при каждом принятом `again`; при
  `again_count == max_again` (эффективный лимит задачи) следующий `again`
  превращается в `denied`/`max_again_exhausted`.
- `denied_count` увеличивается при каждом `denied` (reviewer, gate, невалидный
  reviewer, принудительный `max_again_exhausted`).
- Глобальные `MAX_AGAIN`/`MAX_DENIED` заданы в `run_options` до старта прогона;
  router только сужает их в `TaskState.max_again`/`TaskState.max_denied`.
  Повторный вызов router не может увеличить уже зафиксированные эффективные
  лимиты задачи.
- Оба счётчика накопительные на задачу за прогон и не сбрасываются после
  отката/возврата к router.
- `retry-rejected` создаёт новый прогон с новыми TaskState и нулевыми
  счётчиками; история `rejected.json` сохраняется.

## 9. `RUN_REPORT.md` Structure

1. Заголовок и `run_id`, режим (`run` / `retry-rejected`), итоговый статус.
2. Время начала/окончания, длительность, код возврата, причина остановки/ошибки.
3. Сводка: обработано, одобрено, отклонено, финализировано как отклонённые,
   ошибок, осталось `- [ ]`.
4. Таблица задач: ID, статус, `again_count`, `denied_count`, коммит, последняя
   причина; для пустого прогона — явная строка `No tasks selected.`.
5. Ссылки на записи `rejected.json` (task_id + timestamp + reason).
6. Пути к worktree, ветке и state-файлам (без секретов).
