# Speckit Orchestrator

`speckit-orchestrator` — CLI на Python для последовательного выполнения невыполненных
задач из `tasks.md` формата spec-kit через OpenCode. Каждая задача проходит через
роли `router`, `executor` и `reviewer`, обязательные gates и отдельный коммит в
изолированном `git worktree`. Состояние прогона, очередь отказов и итоговый отчёт
сохраняются для последующего разбора.

Проект использует только стандартную библиотеку Python во время выполнения.

## Требования и установка

- Python 3.11 или новее;
- `git`, доступный в `PATH`;
- `opencode` CLI, доступный в `PATH`, для реального прогона;
- настроенная модель OpenCode и учётные данные провайдера в переменных окружения.

Установка из корня репозитория:

```bash
python -m pip install -e .
```

Для работы нужны `tasks.md`, `config.json` и `constitution.md`. Образец конфигурации
находится в `config.example.json`; его можно использовать как основу для локального
`config.json`.

## Быстрый старт

Проверка входов и выбор задач без изменений:

```bash
speckit-orchestrator run \
  --tasks tasks.md \
  --config config.json \
  --constitution .specify/memory/constitution.md \
  --dry-run
```

Обычный пакетный прогон с ограничением числа задач:

```bash
speckit-orchestrator run \
  --tasks tasks.md \
  --config config.json \
  --constitution .specify/memory/constitution.md \
  --max-tasks 2 \
  --timeout 1800
```

Обрабатываются только пункты `- [ ]` в порядке файла; пункты `- [x]` пропускаются.
Для каждой одобренной задачи создаётся ровно один коммит с изменениями из
`scope_files` и отметкой `- [x]` в `tasks.md`. Основная ветка не изменяется.
По умолчанию создаются ветка `speckit-orchestrator/<run_id>` и worktree в
`.speckit-orchestrator/worktrees/<run_id>/`.

Общие параметры `run`:

- `--tasks`, `--config`, `--constitution` — пути ко входным файлам;
- `--state-dir` — каталог служебных артефактов, по умолчанию из `config.json`;
- `--dry-run` — валидация и печать выбранных ID без OpenCode, worktree, коммитов и
  изменений файлов;
- `--max-tasks N` — максимальное число начатых задач;
- `--timeout N` — таймаут одного вызова OpenCode или gate-команды в секундах;
- `--max-again N`, `--max-denied N` — переопределение глобальных лимитов конфигурации.

## Конфигурация

Минимальная конфигурация задаёт модель router, именованные маршруты и глобальные
лимиты. Полный безопасный пример приведён в `config.example.json`:

```json
{
  "models": {
    "router": "provider/router-model"
  },
  "routes": {
    "executor-default": "provider/executor-model",
    "reviewer-default": "provider/reviewer-model"
  },
  "limits": {
    "max_again": 3,
    "max_denied": 2
  },
  "dependencies": {
    "approved": []
  },
  "gates": {
    "audio_domain": {
      "enabled": false,
      "markers": []
    }
  },
  "timeout_seconds": 1800,
  "opencode_bin": "opencode",
  "worktree": {
    "base_ref": "HEAD",
    "path": null,
    "branch": null
  },
  "state_dir": ".speckit-orchestrator"
}
```

`router` выбирает `executor` и `reviewer` только среди ключей `routes`. Fallback-поля
`models.executor`, `models.reviewer` и `routing.default` не поддерживаются и
отклоняются валидатором. `worktree.path` и `worktree.branch` могут быть `null`;
`worktree.base_ref` задаёт базовую точку, а `state_dir` — относительный каталог
состояния.

### Глобальные и эффективные лимиты

`limits.max_again` и `limits.max_denied` — положительные целые числа, заданные до
старта. Флаги `--max-again` и `--max-denied` переопределяют их до создания прогона;
итоговые глобальные значения фиксируются в `state.json.run_options`.

Router может только сузить лимиты для задачи. Он не может превысить глобальное или
ранее зафиксированное эффективное значение при повторном вызове. Такой ответ считается
невалидным JSON router, а эффективные лимиты задачи не увеличиваются.

- `again` не создаёт коммит: `again_count` увеличивается, а `fix_prompt` передаётся
  executor в том же worktree с сохранением незакоммиченных изменений.
- Очередной `again` после исчерпания эффективного `max_again` превращается в
  `denied` с причиной `max_again_exhausted`.
- Каждый `denied` откатывает задачу, увеличивает `denied_count` и добавляет запись
  в `rejected.json`.
- При достижении `max_denied` задача получает `final_rejected` и больше не
  возвращается router. Счётчики не сбрасываются после отката или новой маршрутизации.

## Контракты ролей и gates

Router возвращает строгий JSON с полями `executor`, `reviewer`, `gate`, `scope_files`,
`max_again` и `max_denied`. Например:

```json
{
  "executor": "executor-default",
  "reviewer": "reviewer-default",
  "gate": [
    ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]
  ],
  "scope_files": ["src/example.py", "tests/test_example.py"],
  "max_again": 2,
  "max_denied": 2
}
```

Каждая gate-команда — непустой argv-массив строк. Строковые команды и shell не
используются. Команды выполняются последовательно из корня worktree; первый ненулевой
код останавливает оставшиеся команды. Перед ними проверяются `scope_files`, секреты,
лимит строк и зависимости. Необработанный выход за scope, обнаруженный секрет,
превышение лимита или падение команды приводит к `denied` без коммита.

Таймаут gate-команды завершает её дерево процессов, не повторяет команду и не запускает
оставшиеся gates. Он обрабатывается как `denied` с причиной `gate_timeout`, откатом и
записью в `rejected.json`, а не как инфраструктурный сбой OpenCode с кодом `3`.

Reviewer возвращает только строгий JSON следующего вида:

```json
{
  "verdict": "again",
  "fix_prompt": "Исправь указанную ошибку и повтори проверку.",
  "reason": "Проверка завершилась ошибкой"
}
```

Поле `verdict` принимает только `approved`, `again` или `denied`; `reason` всегда
непустое. `fix_prompt` непустой только для `again` и пустой для `approved`/`denied`.
Дополнительные поля, включая `status`, запрещены. Невалидный ответ reviewer немедленно
становится `denied` с причиной `invalid_review` без повторного вызова reviewer.
`approved` применяется только после успешного прохождения всех gates.

### Проверка зависимостей

Gate `unapproved_dependency` детерминированно извлекает добавленные пакеты из добавленных
строк staged diff, нормализует имена и сравнивает их с объединением
`dependencies.approved` и пакетов, явно названных в тексте задачи. Новый пакет вне этого
списка вызывает `denied` с причиной `unapproved_dependency`.

Проверяются следующие manifest- и lock-файлы:

- Python: `pyproject.toml`, `requirements*`;
- Rust: `Cargo.toml`, `Cargo.lock`;
- npm: `package.json`, `package-lock.json`, `npm-shrinkwrap.json`, `pnpm-lock.yaml`,
  `yarn.lock`;
- .NET: `*.csproj`, `Directory.Packages.props`;
- Gradle и Version Catalog: `build.gradle`, `build.gradle.kts`, `libs.versions.toml`;
- Go: `go.mod`, `go.sum`.

Дополнительный gate `gates.audio_domain` по умолчанию выключен (`enabled: false`,
`markers: []`) и пропускается. При включении `markers` должен быть непустым; совпадение
маркера в добавленных строках diff даёт `denied`/`audio_domain_violation`. Маркеры
задаются только конфигурацией, встроенного списка нет.

## Статус и повтор отклонённых задач

Человекочитаемая сводка или полный JSON текущего состояния:

```bash
speckit-orchestrator status --state-dir .speckit-orchestrator
speckit-orchestrator status --state-dir .speckit-orchestrator --json
```

`status` только читает и валидирует `state.json`: выводит `run_id`, режим, статус,
текущую задачу, счётчики, `exit_code`, ошибку или причину остановки и пути. Отсутствующее
или повреждённое состояние даёт код `2`; файлы не изменяются.

Повтор всех уникальных задач из очереди отказов или только выбранных ID:

```bash
speckit-orchestrator retry-rejected \
  --tasks tasks.md \
  --config config.json \
  --constitution .specify/memory/constitution.md

speckit-orchestrator retry-rejected \
  --tasks tasks.md \
  --config config.json \
  --constitution .specify/memory/constitution.md \
  --task T001 \
  --task T002 \
  --dry-run
```

`retry-rejected` оставляет только задачи, которые всё ещё отмечены `- [ ]`, и создаёт
новый прогон с новым worktree и нулевыми счётчиками. Глобальные лимиты снова берутся из
config/CLI. История `rejected.json` не очищается, а `state.json` и `RUN_REPORT.md`
атомарно заменяются данными нового прогона. Явно указанный отсутствующий, неотклонённый
или уже выполненный ID даёт код `2` без изменений.

## Остановка, сбои и коды возврата

Для чистой остановки создайте `<repo_root>/STOP`, где корень определяется через
`git rev-parse --show-toplevel`. Один и тот же файл проверяется и при запуске из
подкаталога: перед задачей, каждым вызовом OpenCode и коммитом. Незакоммиченная задача
откатывается и остаётся `- [ ]`; уже созданные коммиты сохраняются. Файл `STOP` не
удаляется, а состояние и отчёт получают статус `stopped`.

Невалидный JSON router запрашивается не более трёх раз суммарно. После исчерпания попыток
executor не запускается, прогон получает `failed`/`router_invalid_json` и код `3`, а
предыдущие коммиты сохраняются. Ошибки `429`, таймауты и падения OpenCode CLI также
повторяются не более трёх раз; после исчерпания выполняется откат без записи в
`rejected.json` и без увеличения `denied_count`. Необработанное внутреннее исключение
откатывает текущую задачу, записывает `failed` в state/report и завершается кодом `4`.

| Код | Значение |
| --- | --- |
| `0` | Все выбранные задачи успешны, валидный dry-run, нет задач или чистая остановка без отказов и ошибок. |
| `1` | В прогоне был хотя бы один `denied`, включая окончательно отклонённые задачи. |
| `2` | Ошибка аргументов, входов, конфигурации, состояния или выбора retry-задачи. |
| `3` | Инфраструктурный сбой после повторов либо `router_invalid_json`. |
| `4` | Необработанное внутреннее исключение. |

## Артефакты и секреты

По умолчанию каталог `.speckit-orchestrator/` содержит:

- `state.json` — режим и статус прогона, текущую задачу, глобальные и эффективные
  лимиты, накопительные счётчики, SHA коммитов и историю причин;
- `rejected.json` — JSON-массив отказов с `task_id`, `verdict: "denied"`, причиной,
  счётчиками, UTC-временем, diff, `gate_log` и `last_prompt`; записи только добавляются;
- `RUN_REPORT.md` — итоговый статус, время, сводку и таблицу задач с коммитами,
  счётчиками, причинами и ссылками на отказы;
- `worktrees/` — изолированные worktree прогонов.

Эти служебные файлы не включаются в коммиты задач. Записи состояния, очереди и отчёта
выполняются атомарно.

Секреты передаются только через переменные окружения процесса OpenCode. Не записывайте
ключи, токены или их значения в `config.json`, `tasks.md`, исходники, логи, промпты и
коммиты. `.env.example` содержит только пустые имена-примеры; приложение не загружает
`.env` автоматически. Настройте переменные средствами своей ОС или менеджера секретов и
никогда не коммитьте реальные значения. Gate отклоняет diff с обнаруженными типовыми
секретами по причине `secret_detected`.

В промпты ролей передаётся сжатая выжимка `constitution.md`, а не её полный текст.
Сам файл конституции не изменяется.

## Тесты

Полный набор тестов использует только `unittest`, моки OpenCode и временные
git-репозитории; сеть и реальный OpenCode не нужны:

```bash
python -m unittest discover -s tests -v
```

Перед публикацией также проверьте пример конфигурации валидатором проекта и убедитесь,
что публикационные файлы не содержат реальных ключей и пользовательских абсолютных путей.

## Лицензия

Проект распространяется по лицензии **GPL-3.0**. Полный текст находится в `LICENSE`.
