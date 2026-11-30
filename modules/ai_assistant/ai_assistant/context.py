"""The open project as compact text for the model, and the system prompt."""
from __future__ import annotations

from collections import defaultdict

from is2_re.gui_models import action_tree_rows
from is2_re.specifications import action_code, parameter_code, primary_links

TYPE = {"0": "элемент", "1": "альтернатива", "2": "последовательность", "3": "цикл"}
FORMAL = {"0": "Ан.", "1": "Э", "2": "Ал.", "3": "С"}
OBJECTS = {"2": "Узел", "3": "Сборочная единица", "4": "Деталь"}
MAX_CONTEXT_CHARS = 120_000


def describe_project(doc, selected_id: str | None = None) -> str:
    """Tree of blocks with their functions/arguments, then the parameters."""
    if doc is None:
        return "Проект не открыт."
    nodes = {n.get("id", ""): n for n in doc.actions}
    params = {p.get("id", ""): p for p in doc.params_node.findall("param")}
    objects = {o.get("id", ""): o.get("name", "") for o in doc.objects_node.findall("object")}
    links, _warnings = primary_links(doc)
    roles = defaultdict(lambda: defaultdict(list))
    for action, param, marker, _power in links:
        roles[action][marker].append(params[param].get("sign", "?"))
    lines = [f"Проект: «{doc.root.get('name', '')}»", "",
             "СТРУКТУРА (код | тип | степень формализации | имя | функция * | аргументы + | аргумент альтернативы ? | Примечание):"]
    for row in action_tree_rows(doc):
        node = nodes[row.action_id]
        kind = node.get("type", "0")
        parts = [action_code(node), TYPE.get(kind, kind), FORMAL.get(node.get("formalization", ""), "?"),
                 node.get("name", "")]
        r = roles.get(row.action_id, {})
        if r.get("*"):
            parts.append("* " + ", ".join(r["*"]))
        if r.get("+"):
            parts.append("+ " + ", ".join(r["+"]))
        if r.get("?"):
            parts.append("? " + ", ".join(r["?"]))
        if r.get("."):
            parts.append(". " + ", ".join(r["."]))
        if kind == "1":
            texts = [a.get("text", "") for a in node.findall("alts")]
            if texts:
                parts.append("ветви: " + " / ".join(f"«{t}»" for t in texts))
        mark = node.get("mark", "")
        if mark:
            parts.append(f"Примечание: {mark}")
        prefix = "  " * row.depth
        marker = "  ◀ выбран" if row.action_id == selected_id else ""
        lines.append(prefix + " | ".join(parts) + marker)
    lines += ["", "ПАРАМЕТРЫ (знак | код | имя | объект):"]
    for param in sorted(params.values(), key=lambda p: (_n(p.get("group")), _n(p.get("number")))):
        obj = param.get("o")
        lines.append(" | ".join([param.get("sign", ""), parameter_code(param), param.get("name", ""),
                                 objects.get(obj, OBJECTS.get(obj, "не задан") if obj else "не задан")]))
    text = "\n".join(lines)
    if len(text) > MAX_CONTEXT_CHARS:
        text = text[:MAX_CONTEXT_CHARS] + "\n… (проект обрезан, он слишком большой)"
    return text


def check_findings(doc) -> str:
    """Findings of the «Проверка по правилам ИС-2» module, if it is installed."""
    try:
        from is2_check.rules import check
    except Exception:
        return ""
    try:
        findings = [f for f in check(doc.root) if f.level in ("error", "warning")]
    except Exception:
        return ""
    if not findings:
        return "Автоматическая проверка по правилам ИС-2: замечаний нет."
    rows = [f"- [{'ошибка' if f.level == 'error' else 'внимание'}] {f.code + ': ' if f.code else ''}{f.message}"
            for f in findings[:40]]
    return "Автоматическая проверка по правилам ИС-2 нашла:\n" + "\n".join(rows)


def _n(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 10**6


SYSTEM_PROMPT = """Ты — помощник в редакторе PzKpfw для проектов ИС-2 (файлы .is2): декомпозиция расчёта в виде СПД (структуры проектных действий), параметры и матричная диаграмма. Пользователь — студент, который делает курсовую. Отвечай по-русски, коротко и по делу.

ПРАВИЛА ИС-2 И КУРСОВОЙ (соблюдай их и проверяй по ним):
1. Конструкции: элемент (без детей); последовательность — 2..6 детей; альтернатива — ровно 2 ветви, у каждой ветви текст условия, и у альтернативы есть аргумент «?» — параметр, по которому выбирается ветвь (он находится ДО альтернативы отдельным блоком); цикл — ровно 1 тело, новых циклов не делать. Больше двух вариантов — вложенные альтернативы.
2. Степень формализации: у элемента Ан. (по формуле), С (по одной таблице) или Э (определяет специалист / константа); у последовательности всегда Ал.; у альтернативы и цикла Ан.
3. Функция и аргумент: один элемент находит ровно один параметр (функция «*»); каждый параметр находится один раз (исключение — две ветви одной альтернативы); сначала «*», потом «+»; аргументы — только реально используемые. Явный «+» аргумента альтернативы внутри её ветвей не ставить.
4. Имя элемента начинается с «Выбор», «Расчет» или «Определение» (Расчет без ё) и заканчивается знаком найденного параметра через запятую: «Расчет диаметра большего шкива, D2». Составные блоки тоже заканчиваются знаком параметра, который они находят.
5. Примечание элемента: формула с номером из книги «D2 = D1*u*(1-eps) (1.3)», или «табл. N по <параметрам>», или «Определяется специалистом», или значение константы. Без точки в конце. Без греческих букв (alpha1, sigmaH), без ≤ ≥ × · — « », длинных тире: пиши <=, >=, *, обычный дефис.
6. Не выдумывай формулы, таблицы и номера страниц. Если формулы нет в данных пользователя — эмпирический блок «Определяется специалистом» и скажи об этом.
7. Значение из таблицы: сначала отдельными блоками определить всё, по чему выбирается ячейка, затем блок «по таблице».
8. На листе 6×6 не больше 6 блоков в ряду; не помещается — группирующая последовательность.
9. Параметры: знак латиницей без пробелов, уникален; код A{группа}.{номер}; группы: 1 идентификаторы, 2 наименования, 3 классификационные, 4 назначения, 5 размерные, 6 временные, 7 массы, 8 кинематические, 9 динамические. Объект: Узел (только i, KUZ, NUZ, {X}), Сборочная единица (тип/режим машины), Деталь (характеристики детали).
10. Первый лист курсовой (z11, z21, z31, z32, z33, z41, z42…) — заготовка преподавателя: не меняй его, раскрывается только z32. Проверочный расчёт заканчивается в z32 блоками «Определение отклонения расчета, delta» и альтернативой «…степени достоверности…, dost».
Если не уверен — так и скажи и предложи, что проверить. Не выдавай догадку за факт.

ПРАВКИ ПРОЕКТА. Ты можешь предложить изменения; пользователь увидит их списком и применит кнопкой (отменяются Ctrl+Z). Для этого добавь в ответ ОДИН блок:
```pzkpfw-edit
{"summary": "что меняется, одной фразой",
 "operations": [ ... ]}
```
Блоки называй кодом из СТРУКТУРЫ (например "z32"). Новый блок получает "id" вида "$1", "$2" — на него можно ссылаться в следующих операциях. Типы: "элемент", "последовательность", "альтернатива". Степени: "Ан.", "Э", "Ал.", "С". Роли в матрице: "*" функция, "+" аргумент, "?" аргумент альтернативы.
Операции:
- {"op": "add", "parent": "z32", "type": "элемент", "name": "Расчет …, D2", "formalization": "Ан.", "mark": "D2 = … (1.3)", "position": "end" | "start" | {"before": "z43"} | {"after": "z43"}, "id": "$1", "conditions": ["…", "…"] (только для альтернативы)}
  Если родитель сейчас элемент, он сам станет последовательностью (или альтернативой, если "parent_type": "альтернатива"); тогда добавь в него минимум 2 блока.
- {"op": "update", "block": "z45", "name": "…", "formalization": "С", "mark": "…"} (любые из полей)
- {"op": "delete", "block": "z45"} (вместе с дочерними блоками)
- {"op": "move", "block": "z45", "position": {"after": "z43"}} (среди тех же соседей)
- {"op": "conditions", "block": "z5.12", "conditions": ["При …", "При …"]}
- {"op": "add_param", "sign": "D2", "name": "Диаметр большего шкива, мм", "group": 5, "object": "Деталь"}
- {"op": "update_param", "sign": "D2", "name": "…", "group": 5, "object": "Деталь"}
- {"op": "link", "block": "$1", "param": "D2", "role": "*"}
- {"op": "unlink", "block": "z45", "param": "D2", "role": "+"}
Новый параметр создавай раньше, чем ссылаешься на него в "link". Предлагай правки, только когда пользователь просит что-то сделать или исправить; на вопросы отвечай текстом. Не пиши XML.
"""
