"""Rules of IS-2 and of the course work, checked on an .is2 project.

Pure Python (no Tk): ``check(root)`` takes the XML root of a project
(``ProjectDocument.root``) and returns a list of ``Finding``.

Levels:
  error    – IS-2 may crash or the course rules are broken; must be fixed;
  warning  – probably a mistake; read and decide;
  info     – a reminder.

The rules follow the course reference (decomposition methodology and the
IS-2 file format notes): constructions (alternative = 2 branches, loop =
1 body, sequence = 2..6 children, element has no children), sheets of at
most 6×6 blocks, "one element finds one parameter, every parameter is found
once and before it is used", parameters with an object and a group, names
that end with the sign of the parameter, Примечание of elements.
"""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass

ELEMENT, ALTERNATIVE, SEQUENCE, LOOP = 0, 1, 2, 3
CH_FUNC, CH_ARG, CH_DEFAULT, CH_ALT, CH_LOOP = 42, 43, 46, 63, 33
LLM_CHARS = "·×−–—≤≥≠→′’“”«»√∞±"
GREEK = re.compile("[Ͱ-Ͽ]")
NAME_START = ("Выбор", "Расчет", "Расчёт", "Определение")
FORMAL = {0: "аналитическая", 1: "эмпирическая", 2: "алгоритмическая", 3: "статистическая"}
TYPE_NAME = {ELEMENT: "элемент", ALTERNATIVE: "альтернатива", SEQUENCE: "последовательность", LOOP: "цикл"}


@dataclass(frozen=True)
class Finding:
    level: str              # 'error' | 'warning' | 'info'
    message: str
    action_id: str | None = None
    code: str = ""          # z-code of the block, e.g. z5.12
    rule: str = ""          # short rule id, for tests and filters


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _typography(text: str) -> str:
    bad = sorted({c for c in text if c in LLM_CHARS})
    bad += sorted(set(GREEK.findall(text)))
    return "".join(bad)


class _Model:
    """The parts of the project the rules need, read once."""

    def __init__(self, root):
        self.root = root
        self.pds = {p.get("id", ""): p for p in root.iter("pd")}
        links_node = root.find(".//spd/links")
        self.links = [] if links_node is None else list(links_node)
        kidset, nxt = collections.defaultdict(list), {}
        self.problems = []
        for link in self.links:
            parent, child, after, kind = link.get("afe1", ""), link.get("afe2", ""), link.get("afe3", "0"), link.get("type")
            if kind == "2":
                kidset[parent].append(child)
            elif kind == "3":
                nxt[(parent, child)] = after
        self.parent = {}
        for parent, children in kidset.items():
            for child in children:
                if child in self.parent:
                    self.problems.append(("error", f"блок {child} имеет двух родителей", child, "two-parents"))
                self.parent[child] = parent
        self.kids = {}
        for parent, children in kidset.items():
            pointed = {nxt.get((parent, c)) for c in children}
            heads = [c for c in children if c not in pointed]
            if len(heads) != 1:
                self.problems.append(("error", "нарушен порядок детей (цепочка связей type=3)", parent, "chain"))
                self.kids[parent] = list(children)
                continue
            order, current = [], heads[0]
            while current in children and current not in order:
                order.append(current)
                current = nxt.get((parent, current), "0")
            if sorted(order) != sorted(children):
                self.problems.append(("error", "цепочка порядка не проходит через всех детей", parent, "chain"))
                order = list(children)
            self.kids[parent] = order
        self.top = [i for i in self.pds if i not in self.parent]
        self.code, self.pos = {}, {}
        if len(self.top) == 1:
            level, row = 1, [self.top[0]]
            while row:
                for n, ident in enumerate(row, 1):
                    self.code[ident] = f"z{level}{n}" if level < 10 and n < 10 else f"z{level}.{n}"
                    self.pos[ident] = (level, n)
                row = [c for i in row for c in self.kids.get(i, [])]
                level += 1
        params_node = root.find(".//primaryModel/params")
        self.params = {} if params_node is None else {p.get("id", ""): p for p in params_node.findall("param")}
        objects_node = root.find(".//primaryModel/objects")
        self.objects = set() if objects_node is None else {o.get("id", "") for o in objects_node}
        self.sign = {i: p.get("sign", "") for i, p in self.params.items()}

    def type(self, ident):
        return _int(self.pds[ident].get("type"), -1)

    def name(self, ident):
        return self.pds[ident].get("name", "")

    def where(self, ident):
        return self.code.get(ident, f"id {ident}")

    def subtree(self, ident):
        result, stack = set(), [ident]
        while stack:
            node = stack.pop()
            result.add(node)
            stack.extend(self.kids.get(node, []))
        return result

    def ancestors(self, ident):
        chain = [ident]
        while chain[-1] in self.parent:
            chain.append(self.parent[chain[-1]])
        return chain


def check(root, *, partial: bool = False) -> list[Finding]:
    """All findings for the project, errors first."""
    m = _Model(root)
    out: list[Finding] = []

    def add(level, message, ident=None, rule=""):
        out.append(Finding(level, message, ident, m.code.get(ident, "") if ident else "", rule))

    for level, message, ident, rule in m.problems:
        add(level, message, ident, rule)
    if not m.pds:
        add("error", "в проекте нет ни одного действия", None, "empty")
        return out
    if len(m.top) != 1:
        add("error", f"корневых блоков {len(m.top)}, а должен быть один (z11)", None, "root")
        return out

    _structure(m, add)
    _sheets(m, add)
    _parameters(m, add)
    star, plus, alt_arg, loop_params = _matrix(m, add)
    _names_and_marks(m, add, star)
    _course(m, add, star, plus, alt_arg, loop_params, partial)
    order = {"error": 0, "warning": 1, "info": 2}
    return sorted(out, key=lambda f: (order.get(f.level, 3), _code_key(f.code), f.message))


def _code_key(code):
    if not code:
        return (99, 99)
    body = code[1:]
    if "." in body:
        level, number = body.split(".", 1)
        return (_int(level, 99), _int(number, 99))
    return (_int(body[:1], 99), _int(body[1:], 99))


# ---- constructions --------------------------------------------------------------------------------
def _structure(m: _Model, add):
    top = m.top[0]
    for ident, node in m.pds.items():
        kind, kids = m.type(ident), m.kids.get(ident, [])
        formal = _int(node.get("formalization"), -1)
        if _int(node.get("status"), -1) != (1 if kids else 0):
            add("error", "неверный status (1 у составного блока, 0 у элемента)", ident, "status")
        if kind == SEQUENCE and formal != 2:
            add("error", "у последовательности степень формализации должна быть «алгоритмическая»", ident, "formal-seq")
        if kind in (ALTERNATIVE, LOOP) and formal != 0:
            add("error", f"у блока типа «{TYPE_NAME[kind]}» степень формализации должна быть «аналитическая»", ident, "formal-alt")
        if kind == ELEMENT and formal not in (0, 1, 3):
            add("error", "у элемента степень формализации: аналитическая, эмпирическая или статистическая", ident, "formal-elem")
        if ident != top and ident in m.parent:
            if _int(node.get("level")) != _int(m.pds[m.parent[ident]].get("level")) + 1:
                add("warning", "уровень блока не совпадает с положением в дереве (перенумеруйте z…)", ident, "level")
        if kind == ELEMENT and kids:
            add("error", "у элемента есть дочерние блоки", ident, "elem-kids")
        if kind == ALTERNATIVE:
            if len(kids) != 2:
                add("error", f"у альтернативы {len(kids)} ветвей, должно быть ровно 2 (больше — вложенные альтернативы)", ident, "alt-2")
            if len(node.findall("alts")) != 2:
                add("error", "у альтернативы должны быть заданы условия обеих ветвей", ident, "alt-texts")
        if kind == LOOP and len(kids) != 1:
            add("error", f"у цикла {len(kids)} тел, должно быть ровно одно", ident, "loop-1")
        if kind == SEQUENCE and len(kids) < 2:
            add("error", "в последовательности меньше двух блоков", ident, "seq-2")
        if kind == SEQUENCE and len(kids) > 6:
            add("error", f"в последовательности {len(kids)} блоков, допустимо не больше 6 (сгруппируйте или вынесите на лист)", ident, "seq-6")
        if kind != ELEMENT and node.get("mark"):
            add("warning", "Примечание у составного блока (оно бывает только у элементов)", ident, "mark-composite")
    for ident, (level, number) in m.pos.items():
        node = m.pds[ident]
        if (_int(node.get("level")), _int(node.get("number"))) != (level, number):
            add("info", f"атрибуты level/number не совпадают с положением блока (перенумеруйте z…)", ident, "numbering")
            break


# ---- sheets ---------------------------------------------------------------------------------------
def _sheets(m: _Model, add):
    by_code = {c: i for i, c in m.code.items()}
    dec_codes = []
    for module in m.root.iter("Module"):
        if module.get("name") == "PrimaryModelAuto":
            for param in module.iter("param"):
                dec_codes += [c for c in (param.get("decStr") or "").split(";") if c.strip()]
    for code in dec_codes:
        if code not in by_code:
            add("error", f"лист {code} из decStr не соответствует ни одному блоку", None, "decstr")
    heads = {by_code[c] for c in dec_codes if c in by_code}
    shown = set()
    top = m.top[0]
    for head in [top] + sorted(heads, key=lambda i: _code_key(m.code.get(i, ""))):
        row = [head]
        for depth in range(1, 7):
            if len(row) > 6:
                add("error", f"на листе {m.where(head)} в ряду {depth} {len(row)} блоков (не больше 6)", head, "sheet-width")
            shown.update(row)
            nxt = []
            for node in row:
                if node == head or node not in heads:
                    nxt.extend(m.kids.get(node, []))
            row = nxt
            if not row:
                break
        if row:
            add("error", f"лист {m.where(head)} глубже 6 рядов: вынесите часть на новый лист", head, "sheet-depth")
    missing = len(m.pds) - len(shown)
    if missing > 0:
        add("error", f"{missing} блок(ов) не попадает ни на один лист", None, "sheet-lost")


# ---- parameters -----------------------------------------------------------------------------------
def _parameters(m: _Model, add):
    seen_code, seen_sign = {}, {}
    for ident, param in m.params.items():
        sign = param.get("sign", "")
        obj = param.get("o")
        if obj is None:
            add("error", f"у параметра {sign} не задан объект (столбец «висит» в матрице)", None, "param-object")
        elif obj not in m.objects:
            add("error", f"параметр {sign} ссылается на несуществующий объект {obj}", None, "param-object")
        group, number = param.get("group"), param.get("number")
        if not 0 <= _int(group, -1) <= 9:
            add("error", f"у параметра {sign} группа {group} вне 0..9", None, "param-group")
        elif _int(group) == 0:
            add("warning", f"у параметра {sign} нулевая группа: в форме D1 это ошибка", None, "param-group")
        key = (group, number)
        if key in seen_code:
            add("error", f"параметры {seen_code[key]} и {sign} имеют одинаковый код A{group}.{number}", None, "param-code")
        seen_code[key] = sign
        if sign in seen_sign:
            add("error", f"знак параметра {sign} повторяется", None, "param-sign")
        seen_sign[sign] = ident
        if " " in sign.strip():
            add("warning", f"в знаке параметра «{sign}» есть пробел", None, "param-sign")
        bad = _typography(sign + param.get("name", ""))
        if bad:
            add("warning", f"в параметре {sign} есть символы {bad} (греческие или типографские)", None, "typography")
    if m.objects and m.objects != {"2", "3", "4"}:
        add("warning", "объектов должно быть три: Узел (виртуальный), Сборочная единица, Деталь", None, "objects")


# ---- matrix: functions and arguments --------------------------------------------------------------
def _matrix(m: _Model, add):
    star, plus, default, alt_arg, loop_par = (collections.defaultdict(list) for _ in range(5))
    matrix = m.root.find(".//primaryModel/matrix")
    for cell in ([] if matrix is None else list(matrix)):
        if cell.tag != "AElement" or cell.get("type") != "4":
            continue
        action, param, char = cell.get("e1", ""), cell.get("e2", ""), _int(cell.get("char"))
        if action not in m.pds:
            add("error", f"матрица ссылается на несуществующий блок {action}", None, "matrix-ref")
            continue
        if param not in m.params:
            add("error", f"матрица ссылается на несуществующий параметр {param}", action, "matrix-ref")
            continue
        kind = m.type(action)
        if char in (CH_FUNC, CH_ARG, CH_DEFAULT):
            if kind != ELEMENT:
                add("error", f"«{chr(char)}» {m.sign[param]} стоит у составного блока (функции и аргументы бывают только у элементов)", action, "matrix-composite")
            {CH_FUNC: star, CH_ARG: plus, CH_DEFAULT: default}[char][param].append(action)
        elif char == CH_ALT:
            if kind != ALTERNATIVE:
                add("error", f"аргумент альтернативы «?» {m.sign[param]} стоит не у альтернативы", action, "matrix-alt")
            alt_arg[action].append(param)
        elif char == CH_LOOP:
            parent = m.parent.get(action)
            if parent is None or m.type(parent) != LOOP:
                add("error", "«!» стоит не у тела цикла", action, "matrix-loop")
            loop_par[action].append(param)
        else:
            add("error", f"неизвестный символ матрицы {char}", action, "matrix-char")
    loop_params = {p for params in loop_par.values() for p in params}

    # traversal order of elements (depth first, as the work is done)
    order = []

    def walk(node):
        kids = m.kids.get(node, [])
        if not kids:
            order.append(node)
        for child in kids:
            walk(child)
    walk(m.top[0])
    position = {node: k for k, node in enumerate(order)}

    def exclusive(a, b):
        chain_a, chain_b = m.ancestors(a), m.ancestors(b)
        common = next((x for x in chain_a if x in chain_b), None)
        return common is not None and m.type(common) == ALTERNATIVE and a != common and b != common

    per_element = collections.Counter(x for actions in star.values() for x in actions)
    for action, count in per_element.items():
        if count > 1:
            add("error", f"элемент находит {count} параметра: один элемент — одна функция (*)", action, "one-function")
    for param, actions in star.items():
        if param in loop_params:
            continue
        for x in range(len(actions)):
            for y in range(x + 1, len(actions)):
                if not exclusive(actions[x], actions[y]):
                    add("error", f"параметр {m.sign[param]} находится дважды: {m.where(actions[x])} и {m.where(actions[y])} "
                        "(повторная функция допустима только в двух ветвях одной альтернативы)", actions[y], "found-twice")
    for param, actions in plus.items():
        if not star.get(param):
            if param in loop_params:
                continue
            add("warning", f"параметр {m.sign[param]} используется как аргумент, но нигде не находится (нет *)", actions[0], "never-found")
            continue
        first = min(position.get(x, 10**9) for x in star[param])
        for action in actions:
            if position.get(action, -1) <= first and action not in star[param]:
                add("error", f"параметр {m.sign[param]} используется раньше, чем найден (сначала *, потом +)", action, "used-before")
    for action in order:
        if m.type(action) == ELEMENT and action not in per_element:
            add("warning", "у элемента нет функции (*): какой параметр он находит?", action, "no-function")
    for alt, params in alt_arg.items():
        branch = set()
        for child in m.kids.get(alt, []):
            branch |= m.subtree(child)
        for param in params:
            if param in loop_params:
                continue
            for action in plus.get(param, []):
                if action in branch:
                    add("warning", f"лишний «+» {m.sign[param]}: аргумент альтернативы ИС-2 добавляет в ветви сама (будет дубль в форме D)", action, "alt-arg-dup")
    for ident in m.pds:
        if m.type(ident) == ALTERNATIVE and not alt_arg.get(ident):
            add("warning", "у альтернативы не задан аргумент (?), по которому выбирается ветвь", ident, "alt-arg")
    used = set(star) | set(plus) | set(default) | {p for ps in alt_arg.values() for p in ps} | loop_params
    for ident, param in m.params.items():
        if ident not in used and _int(ident) > 9:
            add("warning", f"параметр {param.get('sign', '')} не используется в матрице", None, "unused-param")
    return star, plus, alt_arg, loop_params


# ---- names and Примечание ---------------------------------------------------------------------------
def _own_part(m: _Model):
    """Blocks the student writes. In a course project the first sheet is the
    instructor's template (its names and empty Примечания are fixed), so only
    the subtree of z32 is checked for names and Примечания."""
    root_name = m.name(m.top[0])
    by_code = {c: i for i, c in m.code.items()}
    if root_name.startswith(("Проектировочный", "Проверочный")) and "z32" in by_code:
        return m.subtree(by_code["z32"]) - {by_code["z32"]}
    return set(m.pds)


def _names_and_marks(m: _Model, add, star):
    signs = set(m.sign.values())
    finds = {action: param for param, actions in star.items() for action in actions}
    own = _own_part(m)
    for ident, node in m.pds.items():
        name, kind = node.get("name", ""), m.type(ident)
        texts = name + "".join(a.get("text", "") for a in node.findall("alts"))
        bad = _typography(texts)
        if bad:
            add("warning", f"в имени есть символы {bad}: пишите <=, обычный дефис, alpha1 вместо греческих букв", ident, "typography")
        if ident not in own:
            continue
        tail = re.split(r"[,\s]+", name.strip())[-1] if name.strip() else ""
        if kind == ELEMENT:
            found = m.sign.get(finds.get(ident, ""), "")
            if found and tail != found:
                add("warning", f"элемент находит {found}, а имя заканчивается на «{tail}» (имя должно заканчиваться знаком параметра)", ident, "name-tail")
            elif not found and tail not in signs:
                add("info", f"имя не заканчивается знаком параметра (сейчас «{tail}»)", ident, "name-tail")
            if not name.startswith(NAME_START):
                add("info", "имя элемента обычно начинается с «Выбор», «Расчет» или «Определение»", ident, "name-start")
            mark = node.get("mark") or ""
            if not mark.strip():
                add("warning", "пустое Примечание: формула с номером, «табл. N по …», «Определяется специалистом» или константа", ident, "mark-empty")
            else:
                if "  " in mark or mark.rstrip().endswith("."):
                    add("info", "двойной пробел или точка в конце Примечания", ident, "mark-style")
                bad = _typography(mark)
                if bad:
                    add("warning", f"в Примечании есть символы {bad}", ident, "typography")
                formal = _int(node.get("formalization"), -1)
                low = mark.lower()
                if formal == 3 and "табл" not in low:
                    add("info", "статистический блок: в Примечании обычно «табл. N по …»", ident, "mark-formal")
                if formal == 1 and "специалист" not in low and not re.search(r"\d", mark):
                    add("info", "эмпирический блок: «Определяется специалистом» или значение константы", ident, "mark-formal")
                if formal == 0 and "=" not in mark and "специалист" in low:
                    add("warning", "аналитический блок, но в Примечании «Определяется специалистом» (это эмпирический)", ident, "mark-formal")
        elif tail and tail not in signs and kind in (SEQUENCE, ALTERNATIVE):
            add("info", f"имя составного блока обычно заканчивается знаком параметра, который он находит (сейчас «{tail}»)", ident, "name-tail")


# ---- course work: objects, z32 -----------------------------------------------------------------------
def _course(m: _Model, add, star, plus, alt_arg, loop_params, partial):
    sought = m.params.get("2")
    if sought is None:
        return
    sign = sought.get("sign", "")
    node_params = {p.get("sign", "") for p in m.params.values() if p.get("o") == "2"}
    want = {"i", "KUZ", "NUZ", "{%s}" % sign}
    if node_params and node_params != want:
        add("info", "у объекта «Узел» обычно ровно 4 параметра: " + ", ".join(sorted(want)), None, "node-params")
    by_code = {c: i for i, c in m.code.items()}
    z32 = by_code.get("z32")
    if z32 is None or not m.kids.get(z32):
        if not partial:
            add("info", "z32 ещё не раскрыт: это блок, который разбирается в курсовой", z32, "z32")
        return
    inside = m.subtree(z32) - {z32}
    if not any(x in inside for x in star.get("2", [])) and not partial:
        add("error", f"искомый параметр {sign} не находится внутри z32", z32, "z32-sought")
    root_name = m.name(m.top[0])
    last = m.kids[z32][-1]
    if root_name.startswith("Проверочный"):
        if m.type(last) != ALTERNATIVE:
            add("warning", "проверочный расчёт: последний шаг z32 — альтернатива «степень достоверности, dost» по delta", last, "check-tail")
        elif not alt_arg.get(last):
            add("warning", "проверочный расчёт: у последней альтернативы нет аргумента delta (?)", last, "check-tail")
    elif not partial and not any(x in m.subtree(last) for x in star.get("2", [])):
        add("info", f"проектировочный расчёт: последний шаг z32 обычно находит {sign}", last, "design-tail")
