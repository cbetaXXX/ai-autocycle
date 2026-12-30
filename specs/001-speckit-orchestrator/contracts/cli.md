# CLI Contract: `speckit-orchestrator`

Консольная команда: `speckit-orchestrator` (модуль `orchestrator.cli:main`).
Запуск без установки: `python -m orchestrator.cli`.

## Общие правила

- Рабочий каталог по умолчанию — корень git-репозитория, в котором запущена
  команда; `repo_root` определяется через `git rev-parse --show-toplevel`.
- Пути в аргументах могут быть абсолютными или относительными; в state/report
  сохраняются нормализованные абсолютные пути. `status --json` возвращает те же
  абсолютные значения из валидированного state без преобразования в относительные.
  Для обратной совместимости относительные входные пути из старого state v1
  разрешаются от `repo_root` только в памяти: `status` не переписывает файл, а
  следующий не-dry-run прогон заменяет state уже нормализованными путями.
- Секреты не принимаются аргументами и не читаются из файлов: только
  `os.environ`. `.env` автоматически не загружается.
- `--dry-run` не вызывает OpenCode, не создаёт worktree/коммиты и не изменяет
  ни один файл, включая `state.json`, `rejected.json`, `RUN_REPORT.md`.
- Все ошибки печатаются в stderr; итоговая сводка — в stdout.
- Канонический путь `STOP`-файла — `<repo_root>/STOP`, где `repo_root`
  определяется через `git rev-parse --show-toplevel`; запуск из подкаталога
  проверяет тот же файл. Оператор создаёт и удаляет `STOP` сам.
- `gate`-команды из router — только argv-массивы и запускаются без shell.
  Таймаут gate-команды завершает её дерево процессов, останавливает оставшиеся
  команды и даёт `denied`/`gate_timeout` без повтора; это не инфраструктурный
  сбой OpenCode.
- `unapproved_dependency` определяется детерминированно по добавленным пакетам
  из manifest-файлов (`pyproject.toml`, `requirements*`, `Cargo.toml`/
  `Cargo.lock`, `package.json`/lockfiles, `*.csproj`/`Directory.Packages.props`,
  `build.gradle(.kts)`/`libs.versions.toml`, `go.mod`/`go.sum`), нормализуется
  и сверяется с `dependencies.approved` и явно упомянутыми в задаче пакетами;
  непустая разница → `denied`/`unapproved_dependency`, откат и запись в
  `rejected.json`.
- `audio_domain_violation` — опциональный гейт `gates.audio_domain`: по
  умолчанию `enabled: false` (проверка пропускается, `skip`/pass); при
  `enabled: true` маркеры передаются только через конфиг/фикстуры, совпадение в
  diff → `denied`/`audio_domain_violation`, откат и запись в `rejected.json`.
  Зашитых в код оркестратора правил аудио-проекта нет.
- Невалидный JSON router после трёх попыток → `failed`/`router_invalid_json`,
  код `3`, executor не стартует; уже созданные коммиты сохраняются.
- Необработанное внутреннее исключение → откат незакоммиченной задачи,
  `failed` в state/report, код `4`.

## `run`

Новый пакетный прогон.

```text
speckit-orchestrator run
  [--tasks PATH]                 # по умолчанию tasks.md
  [--config PATH]                # по умолчанию config.json
  [--constitution PATH]          # по умолчанию .specify/memory/constitution.md
  [--state-dir PATH]             # по умолчанию из config.state_dir или .speckit-orchestrator
  [--max-tasks N]                # положительное целое; по умолчанию без лимита
  [--timeout SECONDS]            # положительное целое; переопределяет config.timeout_seconds
  [--max-again N]                # положительное целое; переопределяет config.limits.max_again
  [--max-denied N]               # положительное целое; переопределяет config.limits.max_denied
  [--dry-run]
```

Поведение:

1. Валидирует входы, конфиг, глобальные `max_again`/`max_denied` (CLI имеет
   приоритет над `config.limits`) и существующие `state.json`/`rejected.json`.
   Ошибка → код `2`, без изменений. Router может только сужать эти лимиты для
   задачи; значения больше глобальных или уже зафиксированных эффективных
   лимитов считаются невалидным ответом router.
2. `--dry-run` печатает план (ID выбранных `- [ ]` задач в порядке файла) и
   завершается с кодом `0`; никаких записей нет.
3. Создаёт уникальный `run_id`; ветку и worktree создаёт только при наличии
   выбранных задач. Если ветка/путь уже существуют — ошибка входа (код `2`) до
   изменений.
4. Пишет начальный `state.json`, выполняет задачи последовательно, атомарно
   обновляет state/rejected/report. Без выбранных задач OpenCode не вызывается,
   а итоговый state получает статус `completed` и код `0`.
5. По завершении (успех, STOP, ошибка, отсутствие задач) пишет `RUN_REPORT.md`
   (кроме dry-run); для пустого прогона отчёт содержит `No tasks selected.`.

## `status`

Только чтение текущего `state.json`.

```text
speckit-orchestrator status
  [--state-dir PATH]             # по умолчанию .speckit-orchestrator
  [--json]                       # печать state.json как JSON
```

Относительный `--state-dir` разрешается от `repo_root`, определённого через
`git rev-parse --show-toplevel`, так же, как для `run`; это работает и при
запуске из подкаталога. Вывод: `run_id`, режим, статус, текущая задача, счётчики
по задачам, `exit_code`, ошибка/причина остановки, путь к worktree/ветке. Файлы
не изменяются. Отсутствующий или повреждённый `state.json` → код `2`.

## `retry-rejected`

Повторная попытка для задач из `rejected.json`.

```text
speckit-orchestrator retry-rejected
  [--tasks PATH]
  [--config PATH]
  [--constitution PATH]
  [--state-dir PATH]
  [--task ID ...]                # можно повторять; по умолчанию все уникальные ID из rejected.json
  [--max-tasks N]
  [--timeout SECONDS]
  [--max-again N]                # переопределяет config.limits.max_again для нового прогона
  [--max-denied N]               # переопределяет config.limits.max_denied для нового прогона
  [--dry-run]
```

Поведение:

1. Читает и валидирует `rejected.json`; отсутствие файла = пустая очередь.
2. Выбирает уникальные `task_id` из очереди или только указанные `--task`.
3. Оставляет задачи, которые всё ещё присутствуют как `- [ ]` в `tasks.md`.
   Явно указанный `--task`, которого нет в `tasks.md` или который уже `[x]`, —
   ошибка входа (код `2`) до изменений.
4. Запускает новый прогон (`mode: "retry-rejected"`) для выбранных задач с
   новыми нулевыми счётчиками `again_count`/`denied_count` и новым worktree.
   Пустая очередь не создаёт ветку/worktree и завершается как `completed` с
   кодом `0` и записью `No tasks selected.` в отчёте.
5. `rejected.json` не очищается и не перезаписывается: новые отказы только
   добавляются в конец. `state.json` и `RUN_REPORT.md` заменяются атомарно
   состоянием/отчётом нового прогона, включая пустой прогон.
6. `--dry-run` печатает выбранные ID и не меняет файлы.

## Коды возврата

| Код | Значение |
|---|---|
| `0` | Успех: все выбранные задачи `approved`, либо нет задач, либо валидный dry-run, либо чистая остановка по `STOP` без `denied` и ошибок |
| `1` | Прогон завершён, но есть хотя бы один `denied` (включая `final_rejected`) |
| `2` | Ошибка входа, конфигурации, отсутствующий/повреждённый state/rejected, отсутствие git/opencode |
| `3` | Инфраструктурный сбой после исчерпания 3 попыток (`429`, таймаут/падение OpenCode CLI, ошибка коммита) или `router_invalid_json` после 3 попыток router |
| `4` | Необработанная внутренняя ошибка: откат незакоммиченной задачи, `failed` в state/report |

При `STOP` после уже имевшихся `denied` возвращается `1`; `STOP` без `denied` и
ошибок — `0`.

## Артефакты прогона

Каталог состояния (по умолчанию `.speckit-orchestrator/`):

- `state.json` — валидный по `contracts/state.schema.json`;
- `rejected.json` — валидный по `contracts/rejected.schema.json`, создаётся при
  первом отказе;
- `RUN_REPORT.md` — человекочитаемый отчёт, создаётся/обновляется по завершении
  любого не-dry-run прогона.

Артефакты не входят в коммиты задач. Коммиты создаются только в ветке/worktree
прогона; основная ветка не изменяется.
