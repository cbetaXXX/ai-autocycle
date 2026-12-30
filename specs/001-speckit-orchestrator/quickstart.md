# Quickstart Validation: Speckit Orchestrator

**Feature**: `specs/001-speckit-orchestrator/spec.md` | **План**:
[plan.md](./plan.md)

Это руководство для проверки реализации после `/speckit.implement`. Оно не
содержит реализации и не заменяет тесты.

## Предварительные условия

- Python 3.11+;
- `git` в `PATH`;
- `opencode` CLI в `PATH` (для реального прогона; для smoke без модели
  используйте тесты с моками);
- установленная зависимость пакета: `python -m pip install -e .` (runtime-
  зависимостей нет);
- локальные ключи провайдера экспортированы в окружение, например
  `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`; в файлы и конфиг ключи не пишутся.

## 1. Автотесты (обязательный минимум)

```bash
python -m unittest discover -s tests -v
```

Ожидается: все тесты `test_spec_bridge.py`, `test_schemas.py`,
`test_runner_opencode.py`, `test_gates.py`, `test_state_store.py`,
`test_cli_flow.py` зелёные. Тесты не требуют сети и реального OpenCode:
процессы замоканы, git-сценарии выполняются во временных репозиториях.

## 2. Проверка входов и dry-run

В тестовом git-репозитории с `tasks.md`, `config.json` и
`.specify/memory/constitution.md`:

```bash
speckit-orchestrator run \
  --tasks tasks.md \
  --config config.json \
  --constitution .specify/memory/constitution.md \
  --max-tasks 2 \
  --timeout 1800 \
  --dry-run
```

Ожидается:

- в stdout перечислены первые две строки `- [ ]` в порядке файла;
- код возврата `0`;
- нет вызовов OpenCode, коммитов, worktree и файлов
  `.speckit-orchestrator/state.json`, `rejected.json`, `RUN_REPORT.md`.

## 3. Успешный прогон (мок OpenCode)

Сценарий из `test_cli_flow.py` или ручной запуск с тестовой обёрткой
`opencode`, возвращающей заранее заданные JSON-ответы router/executor/reviewer.
Ожидается:

- для каждой `approved`-задачи — ровно один коммит в ветке
  `speckit-orchestrator/<run_id>` и worktree;
- в коммите изменения только из `scope_files` и строка `- [x]` в `tasks.md`;
- `state.json` содержит `again_count: 0`, `denied_count: 0`, `last_commit` и
  историю `approved`;
- `RUN_REPORT.md` содержит итоговый статус `completed` и таблицу задач;
- основная ветка не изменена, служебные файлы в коммит не попали;
- код возврата `0`.

### Пустой прогон

Если в `tasks.md` есть только `- [x]`-задачи, не-dry-run `run` возвращает `0`,
не вызывает OpenCode и не создаёт ветку/worktree. При этом
`.speckit-orchestrator/state.json` имеет статус `completed` и пустой `tasks`, а
`RUN_REPORT.md` содержит `**Status:** completed` и `No tasks selected.`.

## 4. Отказ reviewer (`denied`)

Мок reviewer возвращает:

```json
{"verdict": "denied", "fix_prompt": "", "reason": "Тест не проходит"}
```

Ожидается:

- worktree откатан к базовой точке, коммита нет, задача осталась `- [ ]`;
- в `rejected.json` появилась запись с `verdict: "denied"`, `reason`,
  `again_count`, `denied_count`, `timestamp`, непустым `diff`, `gate_log` и
  `last_prompt`;
- `denied_count` увеличен в `state.json`, причина есть в `history`;
- при исчерпании `max_denied` задача получает `final_rejected`;
- код возврата `1`.

## 5. Невалидные ответы, gates и границы

- Reviewer вернул текст в Markdown-ограждении или JSON с лишним полем →
  `denied` с причиной `invalid_review`, откат, запись в `rejected.json`.
- Router вернул невалидный JSON 3 раза подряд → `failed` с причиной
  `router_invalid_json`, executor не стартует, код возврата `3`, предыдущие
  коммиты сохранены.
- Executor изменил файл вне `scope_files` → gate `scope_violation`, откат,
  запись в `rejected.json`, коммита нет.
- Executor добавил зависимость из manifest-файла (`pyproject.toml`,
  `requirements*`, `Cargo.toml`/`Cargo.lock`, `package.json`/lockfiles,
  `*.csproj`/`Directory.Packages.props`, `build.gradle(.kts)`/
  `libs.versions.toml`, `go.mod`/`go.sum`), не названную явно в задаче или
  `dependencies.approved` → gate `unapproved_dependency` (fail); пакет,
  указанный в задаче или `dependencies.approved`, — pass.
- `gates.audio_domain.enabled: false` (по умолчанию) → проверка пропускается
  (`skip`/pass) независимо от содержимого diff. При `enabled: true` и непустом
  `markers` из конфига/фикстуры совпадение в diff → `audio_domain_violation`
  (fail), отсутствие совпадения — pass; зашитых в код маркеров нет. При отказе
  — `denied`, откат и запись в очередь.
- `gate` — массив argv-массивов, команды запускаются без shell. Таймаут
  gate-команды завершает её дерево процессов, не повторяется, останавливает
  оставшиеся команды и даёт `denied`/`gate_timeout` (не инфраструктурный
  `failed`/код `3`).
- Необработанное внутреннее исключение → откат незакоммиченной задачи,
  `failed` в state/report, код возврата `4`.

## 6. Лимиты `max_again` / `max_denied`

- Глобальные лимиты заданы до старта прогона в `config.json`
  (`limits.max_again`/`limits.max_denied`) или CLI
  (`--max-again`/`--max-denied`) и зафиксированы в `state.json.run_options`.
- Router может только сужать их для задачи: `1 <= router <= global`. Значения
  выше глобального или ранее зафиксированного эффективного лимита при повторном
  вызове router отклоняются как невалидный router JSON и не меняют
  `TaskState.max_again`/`TaskState.max_denied`.
- При эффективном `max_again: 2` два ответа `again` принимаются (счётчик растёт,
  коммита нет), третий превращается в `denied`/`max_again_exhausted`.
- После `max_denied` одинаковых отказов задача закрывается как
  `final_rejected`, router больше не вызывается, прогон идёт к следующей
  задаче.
- Unit-тест `test_state_machine.py` отдельно проверяет неизменяемость лимитов
  при повторном вызове router.

## 7. `STOP`-файл

Создайте файл `<repo_root>/STOP` (корень git-репозитория) до запуска или во
время задачи. Запуск CLI из подкаталога должен проверять тот же файл
`<repo_root>/STOP`. Ожидается:

- новые задачи и вызовы OpenCode не стартуют;
- незакоммиченная задача откатывается, `[x]` не появляется;
- `STOP` не удаляется;
- `state.json` и `RUN_REPORT.md` фиксируют статус `stopped`;
- код возврата `0`, если не было `denied`/ошибок.

## 8. `429`, таймаут и падение OpenCode CLI

Мок CLI отвечает `429` (с `Retry-After`) или завершается по таймауту/с
ненулевым кодом (речь только об OpenCode, не о gate-командах):

- в пределах 3 попыток вызов повторяется с задержкой;
- после исчерпания задача откатывается, `[x]` не ставится, новые задачи не
  запускаются;
- причина `rate_limited`/`timeout`/`opencode_crash` есть в `state.json` и
  `RUN_REPORT.md`, но записи в `rejected.json` нет;
- код возврата `3`. Таймаут gate-команды сюда не относится: см. раздел 5.

## 9. `status` и `retry-rejected`

```bash
speckit-orchestrator status --state-dir .speckit-orchestrator
speckit-orchestrator status --state-dir .speckit-orchestrator --json
speckit-orchestrator retry-rejected \
  --tasks tasks.md --config config.json \
  --constitution .specify/memory/constitution.md \
  --task T001
```

Ожидается:

- `status` ничего не меняет и печатает сводку/валидный JSON; из подкаталога
  относительный `--state-dir` (включая значение по умолчанию) разрешается от
  корня git-репозитория;
- `retry-rejected` выбирает только всё ещё `- [ ]` задачи, создаёт новый
  worktree и `state.json` с нулевыми счётчиками, а `rejected.json` только
  дополняет; пустая очередь создаёт итоговые state/report без worktree по
  правилам пустого прогона выше;
- явный `--task` для отсутствующей или уже `[x]` задачи завершает команду с
  кодом `2` без изменений.

## 10. Границы и лицензия

- `LICENSE` остаётся GPL-3.0; MIT в README/примерах не упоминается.
- В `config.example.json` и `.env.example` нет реальных ключей и локальных
  путей.
- Ни один рукописный файл не превышает 800 строк (цель — 500).
- В коде, тестах и документации нет правил аудио-проекта.
