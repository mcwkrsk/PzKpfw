# WERDEN в PzKpfw (с 1.4.1) -> демо версия языка

WERDEN — язык программирования реальностей (разработан Шефером Александром: https://zenodo.org/records/25094519): программа есть поток типизированных актов над состоянием, а не статичный текст. В PzKpfw состоянием является открытый проект `.is2`: действия, параметры и объекты — узлы (все подтверждённые, как записано в файле), связи декомпозиции/порядка и ячейки матрицы — рёбра. Мост — `src/is2_re/werden.py`, интерфейс — модуль «WERDEN» (`modules/werden/`): панель интерпретатора и команда «WERDEN: снимок состояния» в меню «Модули».

## Режимы — это градусы эффекта

| Режим | Что делает программа | Проект |
|---|---|---|
| `Expressive` | `obs`, `ask`, `exists`, `select`, `count` — только чтение | не меняется |
| `Cognitive` | `hyp(assert(...))`, `relate`, `retract_hyp`, `split_ctx/merge_ctx` — гипотезы и предложения | не меняется: живёт в отдельном наброске на время запуска |
| `Executable` | `act(...)` — инструменты реестра | меняется одной отменяемой правкой, после предпросмотра |

Градус проверяется до исполнения: акт в режиме Cognitive (`GRADE_EXCEEDED`) не выполняется даже частично. Вся программа — одна транзакция (`seq`): ошибка любого шага откатывает всё, исходный документ не трогается.

## Конструкторы и инструменты

Запросы: `exists(node:12)`, `exists(action:12)`, `exists(parameter:3)`, `exists(object:2)`, `exists(status:conf)`, `exists(type:2)`; `select(kind:action)`, `select(kind:parameter)`, `select(kind:object)`, `select(type:0)`, `select(status:conf)`; `count(select(...))`. Наблюдение: `obs(composition)`, `obs(sibling)`, `obs(matrix)`, `obs(object)`, `obs(actions)`, `obs(params)`, `obs(objects)`. Вопросы: `ask(nodes)`, `ask(links)`, `ask(params)`, `ask(objects)`, `ask(contradictions)` (проблемы валидации), `ask(hypotheses)`.

Гипотезы: `hyp(assert(proposal1:ACTION, manual))`, `relate(proposal1, 1, composition)`, `retract_hyp(proposal1)`, `split_ctx(spd)` — предложения, не записываемые в проект.

Инструменты `act` (у каждого — предусловие, эффект, постусловие, цена и ключ идемпотентности в `WERDEN_TOOLS`):

- `act(rename_action, 12, "Новое имя")`
- `act(set_action, 12, mark, "По таблице 1.4")` — поля: `name, type, formalization, mark, symbol, status, level, number`; значение `none` снимает атрибут
- `act(add_action, "Новое действие", 0)` и с родителем: `act(add_action, "Новое действие", 0, 12)`
- `act(add_child, 12, 34)`, `act(delete_action, 34)` (без поддерева: с детьми сначала нужно снять их)
- `act(add_parameter, "sign", "Имя")`, `act(update_parameter, 3, name, "Новое имя")`
- `act(set_parameter_object, 3, 2)` / `act(set_parameter_object, 3, none)`
- `act(add_object, "Новый объект")`, `act(delete_object, 2)`, `act(delete_parameter, 3)`
- `act(reorder, 12, 34, 35)` — все дети родителя ровно по одному разу
- Матричные связи: `act(add_matrix_link, 34, 3, +)`, `act(add_matrix_link, 34, 3, *)`, `act(remove_matrix_link, 34, 3, +)`, `act(set_matrix_link_power, 34, 3, +, 7)`, `act(add_alternative_argument, 12, 3)` («?» у альтернативы), `act(drop_matrix_links, 34)`
- `act(set_alternative_labels, 12, "Ветвь А", "Ветвь Б")` — подписи ветвей альтернативы

Тот же реестр используют внутри программы CLI-команды правок (`add-action`, `set-action`, `delete-action`, `add-parameter`, `add-object`, `set-parameter-object`, `delete-object`, `add-primary-link`, `remove-primary-link`, `set-primary-link-power`) и ИИ-помощник: они зовут `apply_tool(doc, инструмент, ...)` — одну мини-транзакцию с теми же проверками, без текста программы. Композитные операции (`convert-action`, вставка соседа, SPZ/SPD-операции концептуальной модели) инструментом не являются и остались прямыми вызовами своих функций.

После каждого акта мост проверяет, что не появилось новых проблем валидации; иначе — `POST_FAILED` и откат всей программы.

## Примеры

```text
mode Expressive
obs(composition);
ask(nodes);
count(select(kind:action))
```

```text
mode Cognitive
hyp(assert(proposal1:ACTION, manual));
split_ctx(spd);
ask(hypotheses);
retract_hyp(proposal1)
```

```text
mode Executable
seq(act(rename_action, 12, "Новое имя"); act(add_object, "Объект WERDEN"))
```

## Чего пока нет

Процедуры `def/call`, ветвления `if/foreach`, макросы, альтернативы `branch/merge_alt`, пересмотр ключа `commit_revision` и миграции схем — мост отвечает на них закрытым кодом `UNSUPPORTED`, а не молча пропускает. Гипотезы не сохраняются между запусками и не пишутся в `.is2`; журнал и отмена — обычные для редактора (Ctrl+Z, история). Формат файла не меняется, поэтому проекты по-прежнему открываются в ИС-2 так же, как раньше; проверяйте результаты в оригинальной программе.
