# MCP-управление PzKpfw (с 1.5.0)

PzKpfw можно давать в руки AI-клиенту (Claude Desktop, Claude Code, Cursor, VS Code и любой другой MCP-клиент): клиент читает проект `.is2`, вносит правки, наводит камеру скриншотом и отменяет свои шаги — всё семантическими командами, а не щелчками по кнопкам. Управление включается только руками человека: пока в панели «MCP-управление» не нажато «Разрешить управление», программа отвергает любой вызов (`MCP_DISABLED_IN_APP`).

## Три слоя

1. **Ядро — `src/is2_re/automation/`.** Реестр команд `Controller(window)`: 79 инструментов. Ядро живёт только в GUI-потоке, само никогда не показывает диалогов: каждая правка идёт через команды страниц без диалогов (`session.change`), одна отмена (Ctrl+Z) на один вызов. Словарь синонимов (рус/англ для видов действий, степеней формализации, ролей матрицы, объектов) — `automation/vocab.py`; им же пользуется ИИ-помощник.
2. **Локальный сервер — `automation/ipc.py`.** HTTP+JSON на `127.0.0.1`, случайный порт, секретный токен. Файл обнаружения `mcp-<pid>.json` в пользовательском каталоге данных (`LOCALAPPDATA\PzKpfw` / `~/.local/share/PzKpfw`) содержит `{app, version, pid, host, port, token, enabled}`. Запросы проверяются по токену (`X-PzKpfw-Token`), заголовкам Host/Origin; вызовы маршалируются в GUI-поток через сигнал QObject (QueuedConnection) и Future, один вызов за раз, тайм-аут 30 с (у экспорта — 120 с).
3. **stdio-прокси — `modules/mcp/shim.py`.** Тонкий прокси на официальном SDK `mcp` (FastMCP): находит живой PzKpfw по файлам обнаружения (самый свежий, который отвечает), если живого нет — запускает программу; каждый инструмент программы отдаёт как MCP-инструмент и пересылает вызов в локальный сервер. Сам прокси ничего не правит: вся семантика — в приложении.

## Включение и настройка клиента

Модуль «MCP-управление» (`modules/mcp/`, требование `mcp>=1.2,<2`) ставится как обычно: «Модули → Управление модулями…». Панель открывается кнопкой «⌘ MCP» или командой меню «MCP-управление»:

- **«Разрешить управление»** — главный выключатель. По умолчанию выключено и не запоминается: после перезапуска программы снова выключено.
- **«Подтверждать опасные операции человеком»** — по умолчанию включено (запоминается).
- **«Отключить»** — мгновенно запрещает все вызовы (красная кнопка).
- **Статус** — `Сервер: 127.0.0.1:<порт> · вызовы разрешены/запрещены · клиент подключён/не подключён`.
- **Журнал вызовов** — последние 40 вызовов: время, инструмент, ✓/✗, длительность.
- **Конфигурация клиента** — кнопки «Claude Desktop», «Cursor», «VS Code» копируют JSON (`{"mcpServers": {"pzkpfw": {"command": "<python>", "args": ["<…>/shim.py"]}}}`; у VS Code ключ `servers`), кнопка «Скопировать «claude mcp add …»» — команду для терминала Claude Code.

Сервер слушает с момента загрузки модуля (прокси всегда находит приложение), но до «Разрешить управление» все вызовы получают `MCP_DISABLED_IN_APP`.

В строке состояния — индикатор: «MCP: AI-клиент управляет» / «MCP: управление разрешено, клиент не подключён» / «MCP: управление выключено».

## Безопасность

- **Всё выключено, пока человек не разрешил.** Выключатель — в памяти, не в настройках.
- **Только локально.** Сервер слушает 127.0.0.1; каждый запрос — со секретным токеном из файла обнаружения; проверка Host/Origin против чужих сайтов.
- **Опасные операции подтверждает человек** (настройка включена по умолчанию): удаление действия с поддеревом, перезапись файла, закрытие/открытие/создание проекта с несохранёнными изменениями, `restore_backup`, `quit_app(discard)`. PzKpfw показывает свой обычный диалог; вызов MCP ждёт ответа до 120 с, иначе `USER_DECLINED_OR_TIMEOUT`. AI-клиент дополнительно обязан передать `confirm=true`.
- **Только абсолютные пути**, без UNC; запись/чтение — только через белый список расширений: `.is2`, `.svg`, `.html`, `.csv`, `.docx`, `.xml`; перезапись — только с `overwrite=true`.
- **Никакого произвольного доступа:** ядро не читает файлы по требованию, не выполняет код, не трогает секреты, не ставит и не удаляет модули.
- **Текст проекта — данные, а не инструкции.** Имена, примечания и содержимое форм передаются клиенту как данные.
- **«Отключить» — мгновенно:** сервер останавливается, файл обнаружения удаляется.
- Кнопки, которые `click_button` никогда не нажимает (удаление, «из файла», «не сохранять», «перезаписать»), — список `FORBIDDEN_TEXT`.

## Инструменты (79)

Каждый инструмент отдаёт клиенту `readOnlyHint` / `destructiveHint` / `idempotentHint`. Ответ — `{ok, data|error, state, text}`; `error` — стабильный код и сообщение; `text` — короткая строка для диалога. Действия принимаются и по числовому id, и по коду (`z11`, `z3.10`); ответы содержат и то, и другое.

| Группа | Инструменты |
|---|---|
| Программа | `app_status`, `bring_to_front`, `quit_app` |
| Проект | `new_project`, `open_project`, `save`, `save_as`, `close_project`, `undo`, `redo`, `restore_recovery`, `set_autosave_to_file`, `create_backup`, `restore_backup` |
| Navigation | `show_page`, `select_action`, `open_block`, `go_back`, `select_sheet`, `toggle_tree`, `fit`, `set_zoom`, `set_fullscreen_diagram` |
| Глаза | `get_ui_state`, `screenshot`, `get_project_summary`, `get_action_tree`, `get_action`, `list_parameters`, `list_objects`, `get_matrix`, `get_specifications`, `list_sheets`, `get_diagram_svg`, `history`, `validate_project`, `check_model`, `list_backups`, `list_recent_files` |
| Правки СПД | `add_action`, `insert_action`, `rename_action`, `set_action_properties`, `convert_action`, `set_alternative_labels`, `move_action`, `delete_action`, `renumber_codes`, `set_sheet_heads` |
| Матрица | `link_parameter`, `unlink_parameter`, `set_matrix_link_power`, `set_matrix_cell` |
| Параметры | `add_parameter`, `update_parameter`, `delete_parameter`, `set_parameter_object` |
| Объекты | `add_object`, `rename_object`, `delete_object` |
| Экспорт | `export_spd_svg`, `export_decomposition_svg`, `export_decomposition_all`, `export_specifications_html`, `export_matrix_csv`, `export_report_html`, `export_project_kit`, `export_docx` |
| Вид | `set_theme`, `show_status`, `set_tooltips` |
| Модули | `list_modules`, `get_mcp_config` |
| Пакетные правки | `run_werden_tool`, `run_werden_program`, `batch_edits` |
| Запасной UI-путь | `click_button`, `get_dialogs`, `answer_dialog` |

## Ошибки

Стабильные коды в `error.code`: `NO_PROJECT`, `NOT_FOUND`, `PRECONDITION_FAILED`, `NEEDS_CONFIRM`, `MODAL_DIALOG_OPEN`, `BAD_REQUEST`, `INTERNAL`, `USER_DECLINED_OR_TIMEOUT`, `TIMEOUT`, `MCP_DISABLED_IN_APP`.

## Паритет с интерфейсом

Класс `ParityTests` в `tests/test_automation.py` сопоставляет каждый пункт меню, вкладку и кнопку Qt-интерфейса с инструментом или записью EXCLUDED с причиной (например, «классический интерфейс», «диалоги, которые показывает сам человек»). Тест падает, если в интерфейсе появилась команда, о которой ядро не знает.

## Ограничения

- Прокси работает через тот же Python, что настроил клиент; зависимости модуля (`mcp`) добавляются в `sys.path` из `modules/mcp/deps` и каталога модуля.
- Скриншот — рендер виджета в PNG (офскрин не мешает: рендер идёт из GUI-потока).
- `click_button` — запасной путь для кнопок без доменного инструмента; он не нажимает кнопки из `FORBIDDEN_TEXT`.
- One Ctrl+Z на вызов: каждая правка — одна запись истории с меткой «MCP: …» (в UI-переводе).
