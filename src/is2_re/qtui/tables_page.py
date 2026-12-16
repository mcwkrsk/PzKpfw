"""Table pages: «Параметры», «Объекты», «Спецификации», «Матричная диаграмма»."""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit, QStyle,
                               QMenu, QMessageBox, QSpinBox, QTableView, QVBoxLayout, QWidget)

from ..gui_models import action_tree_rows
from ..i18n import tr
from ..matrix_view import grouped_matrix, matrix_context
from ..parameter_dialog import GROUP_NAMES, group_label, next_group_number
from ..specifications import (FORM_NAMES, action_code, add_primary_link, form_html, parameter_code, project_forms,
                              remove_primary_link)
from .widgets import FlowLayout, FormDialog, button, label


class RowsModel(QAbstractTableModel):
    """Read-only table of strings (fast for thousands of rows)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.headers: list[str] = []
        self.rows: list[list] = []
        self.keys: list = []
        self.row_headers: list[str] | None = None
        self.centered_from = 10**6
        self.bold_columns: set[int] = set()

    def set_data(self, headers, rows, keys=None, row_headers=None):
        self.beginResetModel()
        self.headers = list(headers)
        self.rows = [list(r) for r in rows]
        self.keys = list(keys) if keys is not None else list(range(len(rows)))
        self.row_headers = row_headers
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row, column = index.row(), index.column()
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            values = self.rows[row]
            value = values[column] if column < len(values) else ""
            return "" if value is None else str(value)
        if role == Qt.TextAlignmentRole and column >= self.centered_from:
            return int(Qt.AlignCenter)
        if role == Qt.FontRole and column in self.bold_columns:
            font = QFont()
            font.setBold(True)
            return font
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return self.headers[section] if section < len(self.headers) else None
        if self.row_headers is not None and section < len(self.row_headers):
            return self.row_headers[section]
        return str(section + 1)


def table(model, *, sortable=False, stretch_last=True):
    view = QTableView()
    view.setAlternatingRowColors(True)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.SingleSelection)
    view.setEditTriggers(QAbstractItemView.NoEditTriggers)
    view.verticalHeader().setDefaultSectionSize(26)
    view.horizontalHeader().setStretchLastSection(stretch_last)
    # Fit columns to the first rows only: measuring thousands of rows is slow.
    view.horizontalHeader().setResizeContentsPrecision(60)
    view.verticalHeader().setResizeContentsPrecision(60)
    view.setWordWrap(False)
    if sortable:
        proxy = QSortFilterProxyModel(view)
        proxy.setSourceModel(model)
        proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        proxy.setFilterKeyColumn(-1)
        view.setModel(proxy)
        view.setSortingEnabled(True)
        view.sortByColumn(-1, Qt.AscendingOrder)
    else:
        view.setModel(model)
    return view


class _Page(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("Page")
        self.window = window
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(6)

    @property
    def doc(self):
        return self.window.session.doc

    def change(self, text, edit):
        """With a dialog on error: the buttons use this."""
        try:
            return self.apply_change(text, edit)
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return None

    def apply_change(self, text, edit):
        """session.change without any dialog: exceptions propagate to the caller.
        While an MCP tool runs the label gets its «MCP: » prefix (one Ctrl+Z step)."""
        prefix = getattr(self.window, "_mcp_label", "")
        result = self.window.session.change(prefix + text, edit)
        self.window.show_status(text)
        return result

    def set_theme(self):
        pass


# ---- parameters -------------------------------------------------------------------------------------
class ParamsPage(_Page):
    HEADERS = [tr("Знак"), tr("Код"), tr("Наименование"), tr("Группа"), tr("Объект"), "ID"]

    def __init__(self, window):
        super().__init__(window)
        bar = QWidget()
        flow = FlowLayout(bar)
        flow.addWidget(button(tr("+ Параметр"), self.add_parameter, primary=True))
        self.edit_button = button(tr("Изменить…"), self.edit_parameter)
        self.delete_button = button(tr("Удалить"), self.delete_parameter, danger=True)
        flow.addWidget(self.edit_button)
        flow.addWidget(self.delete_button)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Поиск по знаку, коду, названию…"))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(260)
        flow.add_right(self.search)
        self.layout_.addWidget(bar)
        self.model = RowsModel(self)

        self._base_column_widths = []
        self._base_table_width = 0
        self._manual_widths = False          # the user resized columns by hand
        self._applying_widths = False        # a programmatic setColumnWidth is running

        self.view = table(self.model, sortable=True, stretch_last=False)
        self.view.doubleClicked.connect(lambda _i: self.edit_parameter())
        self.view.horizontalHeader().sectionResized.connect(self._on_section_resized)
        self.search.textChanged.connect(self.view.model().setFilterFixedString)
        centred = QHBoxLayout()                                  # the table is centred in the window
        centred.setContentsMargins(0, 0, 0, 0)
        centred.addStretch(1)
        centred.addWidget(self.view, 100)
        centred.addStretch(1)
        self.layout_.addLayout(centred, 1)
        self.info = label("", muted=True)
        self.layout_.addWidget(self.info)

    def refresh(self, event=None):
        doc = self.doc
        rows, keys = [], []
        if doc is not None:
            objects = {o.get("id", ""): o.get("name", "") for o in doc.objects_node}
            for p in doc.params_node.findall("param"):
                ref = p.get("o", "")
                obj = objects.get(ref, tr("не задан") if not ref or ref == "0" else tr("? (ID {ref})").format(ref=ref))
                rows.append([p.get("sign", ""), parameter_code(p), p.get("name", ""), group_label(p.get("group", "")),
                             obj, p.get("id", "")])
                keys.append(p.get("id", ""))
        self._applying_widths = True
        try:
            self.model.set_data(self.HEADERS, rows, keys)
        finally:
            self._applying_widths = False
        self._fit_columns(rows)
        self.info.setText(tr("Параметров: {count}").format(count=len(rows)) if doc is not None else "")

    def _fit_columns(self, rows):
        """Calculate natural column widths and preserve their proportions."""
        header = self.view.horizontalHeader()
        metrics = self.view.fontMetrics()
        header_metrics = header.fontMetrics()

        self._base_column_widths = []
        self._applying_widths = True
        try:
            for column, title in enumerate(self.HEADERS):
                widest = max([metrics.horizontalAdvance(str(row[column])) for row in rows] or [0])
                widest = max(widest, header_metrics.horizontalAdvance(title) + 24)

                header.setSectionResizeMode(column, QHeaderView.Interactive)
                width = widest + (36 if column == 2 else 24)
                self._base_column_widths.append(width)
        finally:
            self._applying_widths = False

        extra = (self.view.verticalHeader().sizeHint().width()
                 + 2 * self.view.frameWidth()
                 + self.view.style().pixelMetric(QStyle.PM_ScrollBarExtent))

        self._base_table_width = sum(self._base_column_widths) + extra
        self._resize_table()

    def _selected(self):
        index = self.view.currentIndex()
        if not index.isValid():
            return None
        source = self.view.model().mapToSource(index)
        return self.model.keys[source.row()]

    def _dialog(self, node=None):
        doc = self.doc
        values = node.attrib if node is not None else {}
        name = QLineEdit(values.get("name", ""))
        sign = QLineEdit(values.get("sign", ""))
        sign.setPlaceholderText(tr("латиницей, без пробелов: D1, sigmaH, {b}"))
        group = QComboBox()
        codes = list(dict.fromkeys([str(i) for i in range(10)] +
                                   [p.get("group", "") for p in doc.params_node.findall("param") if p.get("group")]))
        for code in codes:
            group.addItem(group_label(code), code)
        group.setCurrentIndex(max(0, group.findData(values.get("group", "5"))))
        number = QSpinBox()
        number.setRange(0, 9999)
        number.setValue(int(values.get("number", next_group_number(doc.params_node.findall("param"), group.currentData())))
                        if str(values.get("number", "1")).isdigit() else 1)
        if node is None:
            group.currentIndexChanged.connect(lambda _i: number.setValue(
                next_group_number(doc.params_node.findall("param"), group.currentData())))
        obj = QComboBox()
        obj.addItem(tr("Нет"), "")
        for o in doc.objects_node:
            obj.addItem(o.get("name", "") or tr("Без названия"), o.get("id", ""))
        obj.setCurrentIndex(max(0, obj.findData(values.get("o", ""))))
        dialog = FormDialog(self, tr("Изменить параметр") if node is not None else tr("Новый параметр"), [
            ("name", tr("Наименование"), name), ("sign", tr("Обозначение"), sign),
            ("group", tr("Группа"), group), ("number", tr("Номер в группе"), number), ("object", tr("Объект"), obj)])
        if dialog.exec() != FormDialog.Accepted:
            return None
        if not sign.text().strip():
            QMessageBox.warning(self, tr("Параметр"), tr("Укажите обозначение параметра."))
            return None
        return {"name": name.text().strip(), "sign": sign.text().strip(), "group": group.currentData(),
                "number": str(number.value()), "o": obj.currentData()}

    def add_parameter(self):
        if self.doc is None:
            return
        data = self._dialog()
        if data is None:
            return
        self.create_parameter(data)

    def create_parameter(self, data) -> str:
        """One undoable edit: a new parameter. ``data`` keys: name, sign, group,
        number, o (object id or ''). No dialogs; the button dialog fills this in."""
        doc = self.doc
        if doc is None:
            raise ValueError(tr("Сначала откройте проект."))
        sign = str(data.get("sign", "")).strip()
        if not sign:
            raise ValueError(tr("Укажите обозначение параметра."))
        obj = data.pop("o", "")
        attributes = {"name": str(data.get("name", "")).strip(), "sign": sign,
                      "group": str(data.get("group", "5")), "number": str(data.get("number", "1")),
                      "codingType": "1"}

        def edit(doc):
            ident = doc.add_parameter(attributes)
            if obj:
                doc.set_parameter_object(ident, obj)
            return ident
        result = self.apply_change(tr("Создан параметр {sign}").format(sign=sign), edit)
        if not isinstance(result, str):
            raise ValueError(tr("Параметр не создан"))
        return result

    def edit_parameter(self):
        ident = self._selected()
        if self.doc is None or ident is None:
            return
        node = self.doc.parameter(ident)
        data = self._dialog(node)
        if data is None:
            return
        self.update_parameter_action(ident, data)

    def update_parameter_action(self, ident, data) -> None:
        """One undoable edit: change name/sign/group/number and the object link."""
        doc = self.doc
        if doc is None or doc.parameter(ident) is None:
            raise ValueError(tr("Параметр не найден"))
        sign = str(data.get("sign", "")).strip()
        if not sign:
            raise ValueError(tr("Укажите обозначение параметра."))
        node = doc.parameter(ident)
        obj = data.pop("o", node.get("o", ""))
        changes = {"name": str(data.get("name", "")).strip(), "sign": sign,
                   "group": str(data.get("group", node.get("group", "5"))),
                   "number": str(data.get("number", node.get("number", "1")))}
        changes = {k: v for k, v in changes.items() if v != node.get(k, "")}
        current = node.get("o", "")

        def edit(doc):
            if changes:
                doc.update_parameter(ident, **changes)
            if obj != current and not (obj == "" and current == "0"):
                doc.set_parameter_object(ident, obj or None)
        self.apply_change(tr("Изменён параметр {sign}").format(sign=sign), edit)

    def delete_parameter(self):
        ident = self._selected()
        if self.doc is None or ident is None:
            return
        sign = self.doc.parameter(ident).get("sign", ident)
        content = self.doc.root.find("models/ConceptModel/content")
        if content is not None and len(list(content)):
            QMessageBox.warning(self, tr("Удаление параметра"),
                                tr("Параметр нельзя безопасно удалить: в концептуальной модели есть связи, которые могут на него ссылаться."))
            return
        if QMessageBox.question(self, tr("Удаление параметра"),
                                tr("Удалить параметр {sign} и его связи в матрице?").format(sign=sign)) != QMessageBox.Yes:
            return
        self.delete_parameter_action(ident)

    def delete_parameter_action(self, ident) -> None:
        """One undoable edit: the parameter and its matrix cells. Refuses while
        the conceptual model has content links (they may reference it)."""
        doc = self.doc
        if doc is None or doc.parameter(ident) is None:
            raise ValueError(tr("Параметр не найден"))
        content = doc.root.find("models/ConceptModel/content")
        if content is not None and len(list(content)):
            raise ValueError(tr("Параметр нельзя безопасно удалить: в концептуальной модели есть связи, которые могут на него ссылаться."))
        sign = doc.parameter(ident).get("sign", ident)

        def edit(doc):
            matrix = doc.root.find("./models/primaryModel/matrix")
            if matrix is not None:
                for cell in list(matrix):
                    if cell.get("e2") == ident:
                        matrix.remove(cell)
            doc.delete_parameter(ident)
        self.apply_change(tr("Удалён параметр {sign}").format(sign=sign), edit)
    
    def _resize_table(self):
        if not self._base_column_widths:
            return

        # The table is centred and occupies up to 70% of the page width, never
        # less than its natural width and never more than the page itself
        # (otherwise it would be clipped on narrow windows).
        target_width = min(max(self._base_table_width, int(self.width() * 0.70)), self.width())
        self.view.setFixedWidth(target_width)
        if self._manual_widths:
            return                          # keep the user's column widths

        extra = (self.view.verticalHeader().sizeHint().width()
                 + 2 * self.view.frameWidth()
                 + self.view.style().pixelMetric(QStyle.PM_ScrollBarExtent))

        available = target_width - extra
        base_total = sum(self._base_column_widths)
        scale = available / base_total

        self._applying_widths = True
        try:
            for column, width in enumerate(self._base_column_widths):
                self.view.setColumnWidth(column, round(width * scale))
        finally:
            self._applying_widths = False

    def _on_section_resized(self, _section, _old, _new):
        if not self._applying_widths:
            self._manual_widths = True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_table()


# ---- objects ----------------------------------------------------------------------------------------------
class ObjectsPage(_Page):
    def __init__(self, window):
        super().__init__(window)
        bar = QWidget()
        flow = FlowLayout(bar)
        flow.addWidget(button(tr("+ Объект"), self.add_object, primary=True))
        flow.addWidget(button(tr("Переименовать…"), self.rename_object))
        flow.addWidget(button(tr("Удалить"), self.delete_object, danger=True))
        self.layout_.addWidget(bar)
        self.model = RowsModel(self)
        self.view = table(self.model)
        self.view.doubleClicked.connect(lambda _i: self.rename_object())
        self.layout_.addWidget(self.view, 1)
        self.layout_.addWidget(label(tr("В курсовой три объекта: Узел (виртуальный), Сборочная единица, Деталь."), muted=True))

    def refresh(self, event=None):
        rows, keys = [], []
        if self.doc is not None:
            counts = {}
            for p in self.doc.params_node.findall("param"):
                counts[p.get("o", "")] = counts.get(p.get("o", ""), 0) + 1
            for o in self.doc.objects_node:
                rows.append([o.get("name", ""), counts.get(o.get("id", ""), 0), o.get("id", "")])
                keys.append(o.get("id", ""))
        self.model.set_data([tr("Название"), tr("Параметров"), "ID"], rows, keys)
        self.view.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)

    def _selected(self):
        index = self.view.currentIndex()
        return self.model.keys[index.row()] if index.isValid() else None

    def add_object(self):
        if self.doc is None:
            return
        name = QLineEdit(tr("Новый объект"))
        if FormDialog(self, tr("Новый объект"), [("name", tr("Название"), name)]).exec() != FormDialog.Accepted:
            return
        self.create_object(name.text())

    def create_object(self, name) -> str:
        """One undoable edit: a new object with the given name."""
        if self.doc is None:
            raise ValueError(tr("Сначала откройте проект."))
        name = str(name).strip()
        if not name:
            raise ValueError(tr("Название объекта не может быть пустым"))
        result = self.apply_change(tr("Создан объект {name}").format(name=name),
                                   lambda doc: doc.add_object(name))
        if not isinstance(result, str):
            raise ValueError(tr("Объект не создан"))
        return result

    def rename_object(self):
        ident = self._selected()
        if self.doc is None or ident is None:
            return
        node = self.doc.object(ident)
        name = QLineEdit(node.get("name", ""))
        if FormDialog(self, tr("Объект"), [("name", tr("Название"), name)]).exec() != FormDialog.Accepted:
            return
        self.rename_object_action(ident, name.text())

    def rename_object_action(self, ident, name) -> None:
        """One undoable edit: the object name."""
        if self.doc is None or self.doc.object(ident) is None:
            raise ValueError(tr("Объект не найден"))
        name = str(name).strip()
        if not name:
            raise ValueError(tr("Название объекта не может быть пустым"))
        self.apply_change(tr("Изменён объект {name}").format(name=name),
                          lambda doc: doc.update_object(ident, name=name))

    def delete_object(self):
        ident = self._selected()
        if self.doc is None or ident is None:
            return
        used = [p.get("sign", "") for p in self.doc.params_node.findall("param") if p.get("o") == ident]
        if used:
            QMessageBox.information(self, tr("Объект"), tr("Объект используется параметрами: {names}. Сначала переназначьте их.").format(
                names=", ".join(used[:12])))
            return
        if QMessageBox.question(self, tr("Объект"), tr("Удалить объект?")) != QMessageBox.Yes:
            return
        self.delete_object_action(ident)

    def delete_object_action(self, ident) -> None:
        """One undoable edit: the object. Refuses while parameters still use it."""
        doc = self.doc
        if doc is None or doc.object(ident) is None:
            raise ValueError(tr("Объект не найден"))
        used = [p.get("sign", "") for p in doc.params_node.findall("param") if p.get("o") == ident]
        if used:
            raise ValueError(tr("Объект используется параметрами: {names}. Сначала переназначьте их.").format(
                names=", ".join(used[:12])))
        self.apply_change(tr("Удалён объект"), lambda doc: doc.delete_object(ident))


# ---- specifications (forms) -------------------------------------------------------------------------------
class SpecsPage(_Page):
    def __init__(self, window):
        super().__init__(window)
        bar = QWidget()
        flow = FlowLayout(bar)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.form_key = "A"
        for key, title in FORM_NAMES.items():
            if key == "M":
                continue
            item = button(title.split(" — ")[0], checkable=True, tooltip=title)
            item.setProperty("key", key)
            self.group.addButton(item)
            flow.addWidget(item)
            if key == self.form_key:
                item.setChecked(True)
        self.group.buttonClicked.connect(self._form_changed)
        flow.add_right(button(tr("Сохранить HTML…"), self.export))
        self.layout_.addWidget(bar)
        self.title = label("", heading=True)
        self.layout_.addWidget(self.title)
        self.model = RowsModel(self)
        self.view = table(self.model, stretch_last=False)
        self.view.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.view.clicked.connect(self._cell)
        self.layout_.addWidget(self.view, 1)
        self.cell = label(tr("Щёлкните по ячейке, чтобы увидеть её содержимое полностью."), muted=True, wrap=True)
        self.layout_.addWidget(self.cell)

    def _form_changed(self, item):
        self.form_key = item.property("key")
        self.refresh()

    def refresh(self, event=None):
        if self.doc is None:
            self.model.set_data([], [])
            self.title.setText("")
            return
        try:
            forms, warnings = project_forms(self.doc)
        except (ValueError, KeyError) as exc:
            self.title.setText(str(exc))
            return
        headers, rows = forms[self.form_key]
        self.title.setText(FORM_NAMES[self.form_key])
        self.model.set_data([h.replace("\n", " ") for h in headers], rows)
        self.view.resizeColumnsToContents()
        for column in range(len(headers)):
            if self.view.columnWidth(column) > 420:
                self.view.setColumnWidth(column, 420)
        self.cell.setText(tr("Строк: {count}.").format(count=len(rows)) + (" " + " ".join(warnings) if warnings else ""))

    def _cell(self, index):
        header = self.model.headers[index.column()]
        self.cell.setText(f"{header}: {self.model.data(index)}")

    def export(self):
        if self.doc is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Спецификации HTML"), "", "HTML (*.html)")
        if path:
            try:
                self.export_html(path)
            except OSError as exc:
                QMessageBox.warning(self, tr("Экспорт"), str(exc))

    def export_html(self, path) -> str:
        """Write the specifications (forms A-D1) as HTML. No dialogs; returns the path."""
        if self.doc is None:
            raise ValueError(tr("Сначала откройте проект."))
        from pathlib import Path
        Path(path).write_text(form_html(self.doc), encoding="utf-8")
        self.window.show_status(tr("Сохранено: {path}").format(path=path))
        return str(path)


# ---- matrix -----------------------------------------------------------------------------------------------
class MatrixPage(_Page):
    def __init__(self, window):
        super().__init__(window)
        bar = QWidget()
        flow = FlowLayout(bar)
        flow.addWidget(label(tr("Действия × параметры"), heading=True))
        flow.add_right(button("−", lambda: self._scale(-1), tooltip=tr("Мельче")))
        self.zoom_label = label("100%", muted=True)
        flow.add_right(self.zoom_label)
        flow.add_right(button("+", lambda: self._scale(1), tooltip=tr("Крупнее")))
        flow.add_right(button("CSV…", self.export_csv))
        self.layout_.addWidget(bar)
        self.model = RowsModel(self)
        self.view = table(self.model, stretch_last=False)
        self.view.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.view.doubleClicked.connect(self._edit)
        self.view.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        self.layout_.addWidget(self.view, 1)
        self.layout_.addWidget(label(tr("Двойной щелчок по ячейке — поставить или убрать связь: * функция, + аргумент, . по умолчанию."),
                                     muted=True))
        self._zoom = 1.0
        self._actions = []
        self._params = []

    def refresh(self, event=None):
        if self.doc is None:
            self.model.set_data([], [])
            return
        context = matrix_context(self.doc)
        headers, rows, self._params, _warnings = grouped_matrix(self.doc, context=context)
        self._actions = [r.action_id for r in action_tree_rows(self.doc)]
        nodes = {n.get("id", ""): n for n in self.doc.actions}
        self.model.centered_from = 2
        self.model.bold_columns = set()
        # Column 0: structural sign, column 1: code and name, then one column per parameter.
        headers = [headers[0], tr("Действие")] + [h.split("\n", 1)[-1] for h in headers[2:]]
        rows = [[row[0], f"{action_code(nodes[a])}  {nodes[a].get('name', '')}"] + list(row[2:])
                for row, a in zip(rows, self._actions)]
        self.model.set_data(headers, rows, self._actions)
        self.view.verticalHeader().hide()
        self._apply_zoom()

    def _apply_zoom(self):
        font = QFont()
        font.setPointSizeF(9.5 * self._zoom)
        self.view.setFont(font)
        self.view.verticalHeader().setDefaultSectionSize(round(24 * self._zoom))
        self.view.horizontalHeader().setDefaultSectionSize(round(64 * self._zoom))
        self.view.setColumnWidth(0, round(54 * self._zoom))
        self.view.setColumnWidth(1, round(330 * self._zoom))
        self.zoom_label.setText(f"{round(self._zoom * 100)}%")

    def _scale(self, direction):
        self._zoom = max(0.6, min(1.8, self._zoom * (1.12 if direction > 0 else 1 / 1.12)))
        self._apply_zoom()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            self._scale(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def _edit(self, index):
        if self.doc is None or index.column() < 2:
            return
        action = self._actions[index.row()]
        param = self._params[index.column() - 2]
        node = self.doc.action(action)
        if node.get("type") != "0":
            QMessageBox.information(self, tr("Матрица"), tr("Функции и аргументы ставятся только у элементов."))
            return
        matrix = self.doc.root.find("./models/primaryModel/matrix")
        current = {c.get("char") for c in (matrix if matrix is not None else [])
                   if c.get("e1") == action and c.get("e2") == param and c.get("type") == "4"}
        menu = QMenu(self)
        options = [("*", tr("* функция")), ("+", tr("+ аргумент")), (".", tr(". по умолчанию"))]
        for marker, text in options:
            act = menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(str(ord(marker)) in current)
            act.setData(marker)
        menu.addSeparator()
        clear = menu.addAction(tr("Убрать связь"))
        clear.setEnabled(bool(current & {"42", "43", "46"}))
        chosen = menu.exec(self.view.viewport().mapToGlobal(self.view.visualRect(index).bottomLeft()))
        if chosen is None:
            return
        self.set_matrix_cell(action, param, chosen.data())

    def set_matrix_cell(self, action, param, marker) -> None:
        """One undoable edit: the marker of the matrix cell (None removes the link).
        No dialogs; the double-click menu picks the marker, MCP passes it directly."""
        doc = self.doc
        if doc is None or doc.action(action) is None or doc.parameter(param) is None:
            raise ValueError(tr("Действие или параметр не найдены"))
        node = doc.action(action)
        if node.get("type") != "0":
            raise ValueError(tr("Функции и аргументы ставятся только у элементов."))
        matrix = doc.root.find("./models/primaryModel/matrix")
        current = {c.get("char") for c in (matrix if matrix is not None else [])
                   if c.get("e1") == action and c.get("e2") == param and c.get("type") == "4"}

        def edit(doc):
            for old in ("*", "+", "."):
                if str(ord(old)) in current:
                    remove_primary_link(doc, action, param, old)
            if marker:
                add_primary_link(doc, action, param, marker)
        self.apply_change(tr("Изменена связь в матрице"), edit)

    def export_csv(self):
        if self.doc is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "CSV", "", "CSV (*.csv)")
        if not path:
            return
        import csv
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(self.model.headers)
                for row in self.model.rows:
                    writer.writerow(row)
            self.window.show_status(tr("Сохранено: {path}").format(path=path))
        except OSError as exc:
            QMessageBox.warning(self, "CSV", str(exc))
