"""The automation core (MCP layer 1.5.0), offscreen. Skipped when PySide6 is missing.

Two layers are tested here:
- ``Controller``: every tool answers {ok, data|error, state, text} and never opens
  a dialog of its own (QMessageBox/QFileDialog/FormDialog crash the test);
- ``ipc.McpServer``: real sockets on 127.0.0.1 — token, foreign Origin, parallel
  calls, timeouts, the disabled-app answer and the discovery file.
"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

SAMPLE = Path(__file__).parent / "data" / "is2_sheets_variant2.is2"


def _http(url, *, token=None, origin=None, body=None, timeout=15):
    """One HTTP call; returns (status, parsed-json-or-text)."""
    request = urllib.request.Request(url, method="POST" if body is not None else "GET")
    if token:
        request.add_header("X-PzKpfw-Token", token)
    if origin:
        request.add_header("Origin", origin)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    try:
        with urllib.request.urlopen(request, data=data, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", "replace")
        finally:
            exc.close()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class AutomationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name, "APPDATA": self.tmp.name,
                                                "XDG_DATA_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name,
                                                "PZKPFW_SECRETS": "file"})
        self.env.start()
        # A dialog nobody answers would hang the run: the controller must never open one.
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from is2_re.qtui.widgets import FormDialog
        self.patches = []
        for name in ("question", "warning", "critical", "information"):
            self.patches.append(mock.patch.object(QMessageBox, name,
                                                  side_effect=AssertionError(f"unexpected dialog: {name}")))
        for name in ("getSaveFileName", "getOpenFileName", "getExistingDirectory"):
            self.patches.append(mock.patch.object(QFileDialog, name,
                                                  side_effect=AssertionError(f"unexpected dialog: {name}")))
        self.patches.append(mock.patch.object(FormDialog, "exec",
                                              side_effect=AssertionError("unexpected dialog: FormDialog.exec")))
        for patcher in self.patches:
            patcher.start()
        from is2_re.qtui.main_window import MainWindow
        self.window = MainWindow()
        self.window.resize(1400, 860)
        self.window.show()
        self.pump(50)
        from is2_re.automation import Controller
        self.controller = Controller(self.window)
        # No human confirmation dialogs in the unit tests: the setting is off.
        self.controller.confirm_dangerous = False

    def tearDown(self):
        self.window.session._saved = None
        self.window.session.doc = None
        self.window.close()
        self.window.deleteLater()
        self.pump()
        for patcher in self.patches:
            patcher.stop()
        self.env.stop()
        self.tmp.cleanup()

    def pump(self, n=8):
        for _ in range(n):
            self.app.processEvents()
            time.sleep(0.005)

    def call(self, name, params=None):
        """Run one tool on the GUI thread, exactly like the IPC server does."""
        answer = self.controller.execute(name, params or {})
        self.pump()
        return answer

    def open_project(self):
        result = self.window.open_project(str(SAMPLE))
        self.pump()
        return result

    # ---- structure -------------------------------------------------------------------------------
    def test_every_tool_is_registered_with_schema_and_hints(self):
        self.assertGreaterEqual(len(self.controller.tools), 50)
        for tool in self.controller.tools.values():
            self.assertEqual(tool.schema.get("type"), "object", tool.name)
            hints = tool.hints()
            self.assertEqual(set(hints), {"readOnlyHint", "destructiveHint", "idempotentHint"}, tool.name)

    def test_no_project_answers_no_project(self):
        answer = self.call("get_action_tree")
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "NO_PROJECT")
        self.assertIn("text", answer)

    def test_unknown_tool_is_structured(self):
        answer = self.call("no_such_tool")
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "NOT_FOUND")

    # ---- reads on a real project -------------------------------------------------------------------
    def test_project_reads(self):
        self.open_project()
        summary = self.call("get_project_summary")
        self.assertTrue(summary["ok"], summary)
        self.assertGreater(summary["data"]["actions"], 3)
        tree = self.call("get_action_tree")
        self.assertTrue(tree["ok"], tree)
        self.assertEqual(tree["data"]["total"], summary["data"]["actions"])
        params = self.call("list_parameters")
        self.assertTrue(params["ok"], params)
        self.assertGreater(len(params["data"]), 0)
        matrix = self.call("get_matrix")
        self.assertTrue(matrix["ok"], matrix)
        sheets = self.call("list_sheets")
        self.assertTrue(sheets["ok"], sheets)
        codes = [s["code"] for s in sheets["data"]["spd"]]
        self.assertIn("z11", codes)
        state = self.call("get_ui_state")
        self.assertTrue(state["ok"], state)
        self.assertIn("page", state["data"])

    def test_screenshot_returns_png(self):
        import base64
        self.open_project()
        answer = self.call("screenshot", {"target": "window"})
        self.assertTrue(answer["ok"], answer)
        raw = base64.b64decode(answer["data"]["png_base64"])
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")

    # ---- edits: one MCP edit is one undo step ---------------------------------------------------------
    def test_add_rename_undo_is_one_step(self):
        self.open_project()
        added = self.call("add_action", {"name": "MCP-тест", "parent": "z11"})
        self.assertTrue(added["ok"], added)
        ident = added["data"]["id"]
        self.assertTrue(self.window.session.dirty)
        history = self.call("history")
        self.assertIn("MCP:", history["data"]["undo_label"])
        renamed = self.call("rename_action", {"action": ident, "name": "MCP-тест-2"})
        self.assertTrue(renamed["ok"], renamed)
        self.assertEqual(renamed["data"]["name"], "MCP-тест-2")
        undone = self.call("undo")
        self.assertTrue(undone["ok"], undone)
        self.assertIn("MCP:", undone["data"]["undone"])
        # after one undo the action is gone (the rename and the add were separate calls,
        # so one undo removes the rename; the add stays until the next undo)
        still = self.call("get_action", {"action": ident})
        self.assertTrue(still["ok"], still)
        self.assertEqual(still["data"]["name"], "MCP-тест")
        undone2 = self.call("undo")
        self.assertTrue(undone2["ok"], undone2)
        gone = self.call("get_action", {"action": ident})
        self.assertFalse(gone["ok"])
        self.assertEqual(gone["error"]["code"], "NOT_FOUND")

    def test_actions_accept_id_and_code(self):
        self.open_project()
        by_code = self.call("get_action", {"action": "z11"})
        self.assertTrue(by_code["ok"], by_code)
        by_id = self.call("get_action", {"action": by_code["data"]["id"]})
        self.assertTrue(by_id["ok"], by_id)
        self.assertEqual(by_code["data"]["id"], by_id["data"]["id"])
        missing = self.call("get_action", {"action": "z999"})
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"]["code"], "NOT_FOUND")

    def test_kind_synonyms_and_vocab_errors(self):
        self.open_project()
        added = self.call("add_action", {"name": "цикл-тест", "kind": "цикл"})
        self.assertTrue(added["ok"], added)
        answer = self.call("add_action", {"name": "x", "kind": "NoSuchKind"})
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "PRECONDITION_FAILED")

    def test_matrix_link_and_unlink(self):
        self.open_project()
        parameters = self.call("list_parameters")["data"]
        self.assertTrue(parameters)
        elementary = []
        for node in self.call("get_action_tree")["data"]["tree"]:
            stack = [node]
            while stack:
                item = stack.pop()
                if item["kind"] == "элемент":
                    elementary.append(item["id"])
                stack.extend(item["children"])
        self.assertTrue(elementary)
        cells = self.call("get_matrix")["data"]["cells"]
        pairs = {(c["action"], c["param"]) for c in cells}
        # Find an elementary action and a parameter with no cell between them yet.
        choice = None
        for aid in elementary:
            for param in parameters:
                if (aid, param["id"]) not in pairs:
                    choice = (aid, param["id"])
                    break
            if choice:
                break
        self.assertIsNotNone(choice, "no free (action, param) pair in the sample project")
        answer = self.call("link_parameter", {"action": choice[0], "param": choice[1], "marker": "+"})
        self.assertTrue(answer["ok"], answer)
        matrix = self.call("get_matrix")["data"]["cells"]
        self.assertTrue(any(c["action"] == choice[0] and c["param"] == choice[1] for c in matrix))
        unlinked = self.call("unlink_parameter", {"action": choice[0], "param": choice[1], "marker": "+"})
        self.assertTrue(unlinked["ok"], unlinked)
        after = self.call("get_matrix")["data"]["cells"]
        self.assertFalse(any(c["action"] == choice[0] and c["param"] == choice[1]
                             and c["marker"] == "+" for c in after))

    def test_delete_needs_confirm_and_respects_preview(self):
        self.open_project()
        added = self.call("add_action", {"name": "MCP-удалить", "parent": "z11"})
        ident = added["data"]["id"]
        refused = self.call("delete_action", {"action": ident})   # no confirm=true
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["error"]["code"], "NEEDS_CONFIRM")
        deleted = self.call("delete_action", {"action": ident, "confirm": True})
        self.assertTrue(deleted["ok"], deleted)
        missing = self.call("get_action", {"action": ident})
        self.assertFalse(missing["ok"])

    # ---- dangerous operations refuse without confirm ---------------------------------------------------
    def test_destructive_tools_need_confirm_flag(self):
        self.open_project()
        answer = self.call("renumber_codes", {})
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "NEEDS_CONFIRM")

    def test_paths_must_be_absolute_and_whitelisted(self):
        self.open_project()
        relative = self.call("export_spd_svg", {"path": "out.svg"})
        self.assertFalse(relative["ok"])
        self.assertEqual(relative["error"]["code"], "BAD_REQUEST")
        wrong_ext = self.call("export_spd_svg", {"path": os.path.join(self.tmp.name, "out.exe")})
        self.assertFalse(wrong_ext["ok"])
        self.assertEqual(wrong_ext["error"]["code"], "BAD_REQUEST")

    def test_export_spd_svg_writes_file(self):
        self.open_project()
        target = Path(self.tmp.name) / "scheme.svg"
        answer = self.call("export_spd_svg", {"path": str(target)})
        self.assertTrue(answer["ok"], answer)
        self.assertTrue(target.exists())
        self.assertIn("<svg", target.read_text(encoding="utf-8")[:400].lower())
        again = self.call("export_spd_svg", {"path": str(target)})
        self.assertFalse(again["ok"])
        self.assertEqual(again["error"]["code"], "NEEDS_CONFIRM")
        forced = self.call("export_spd_svg", {"path": str(target), "overwrite": True})
        self.assertTrue(forced["ok"], forced)

    def test_werden_batch_is_one_undo_step(self):
        self.open_project()
        # WERDEN works on record ids, not codes: take the root action's real id.
        root_id = self.call("get_action_tree")["data"]["tree"][0]["id"]
        answer = self.call("run_werden_tool", {"tool": "add_action",
                                              "args": ["WERDEN-тест", "0", root_id]})
        self.assertTrue(answer["ok"], answer)
        label = self.call("history")["data"]["undo_label"]
        self.assertIn("MCP:", label)
        self.assertIn("WERDEN", label)
        undone = self.call("undo")
        self.assertTrue(undone["ok"], undone)

    def test_batch_edits_all_or_none(self):
        self.open_project()
        root_id = self.call("get_action_tree")["data"]["tree"][0]["id"]
        name_before = self.call("get_action", {"action": root_id})["data"]["name"]
        refused = self.call("batch_edits", {"edits": [{"tool": "rename_action", "args": [root_id, "Имя"]},
                                                      {"tool": "no_such"}]})
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["error"]["code"], "NOT_FOUND")
        name_now = self.call("get_action", {"action": root_id})["data"]["name"]
        self.assertEqual(name_now, name_before)          # the whole batch was refused
        ok_batch = self.call("batch_edits", {"edits": [{"tool": "rename_action", "args": [root_id, "Имя"]}]})
        self.assertTrue(ok_batch["ok"], ok_batch)

    # ---- human confirmation of dangerous operations (review fixes C1/S5) -------------------------
    def _root_action_id(self):
        return self.call("get_action_tree")["data"]["tree"][0]["id"]

    def test_confirm_yes_performs_the_deletion(self):
        self.open_project()
        self.controller.confirm_dangerous = True
        root_id = self._root_action_id()
        from PySide6.QtWidgets import QMessageBox
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
            answer = self.call("delete_action", {"action": root_id, "confirm": True})
        self.assertTrue(answer["ok"], answer)
        self.assertFalse(self.call("get_action", {"action": root_id})["ok"])

    def test_confirm_no_declines_and_changes_nothing(self):
        self.open_project()
        self.controller.confirm_dangerous = True
        root_id = self._root_action_id()
        from PySide6.QtWidgets import QMessageBox
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.No):
            answer = self.call("delete_action", {"action": root_id, "confirm": True})
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "USER_DECLINED_OR_TIMEOUT")
        self.assertTrue(self.call("get_action", {"action": root_id})["ok"])   # nothing was deleted

    def test_confirm_timeout_declines(self):
        # The dialog really runs with a short CONFIRM_TIMEOUT: its timer rejects it.
        self.open_project()
        self.controller.confirm_dangerous = True
        root_id = self._root_action_id()
        from is2_re.automation import controller as ctrl
        with mock.patch.object(ctrl, "CONFIRM_TIMEOUT", 0.05):
            answer = self.call("delete_action", {"action": root_id, "confirm": True})
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "USER_DECLINED_OR_TIMEOUT")
        self.assertTrue(self.call("get_action", {"action": root_id})["ok"])

    def test_restore_backup_confirms_even_when_clean(self):
        # S5: restoring always asks the human, not only on a dirty session.
        self.open_project()
        self.assertFalse(self.window.session.dirty)
        self.controller.confirm_dangerous = True
        from types import SimpleNamespace
        from PySide6.QtWidgets import QMessageBox
        fake = SimpleNamespace(path=Path(self.tmp.name) / "backup.is2",
                               created_at="2026-01-01T00:00:00", size_bytes=10)
        asked = []

        def record_and_decline(box, *_args):
            asked.append(box.text())
            return QMessageBox.No

        with mock.patch("is2_re.automation.tools_project.list_project_backups", return_value=[fake]), \
                mock.patch.object(QMessageBox, "exec", record_and_decline):
            answer = self.call("restore_backup", {"confirm": True})
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "USER_DECLINED_OR_TIMEOUT")
        self.assertTrue(asked, "the human was never asked although the session is clean")

    def test_werden_bridge_destructive_ops_need_confirm(self):
        # C1: the WERDEN bridge must not bypass the deletion gate.
        self.open_project()
        root_id = self._root_action_id()
        refused = self.call("run_werden_tool", {"tool": "delete_action", "args": [root_id],
                                                "kwargs": {"cascade": True}})
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["error"]["code"], "NEEDS_CONFIRM")
        program = self.call("run_werden_program", {"program": f"act(delete_action, {root_id})"})
        self.assertFalse(program["ok"])
        self.assertEqual(program["error"]["code"], "NEEDS_CONFIRM")
        batch = self.call("batch_edits", {"edits": [{"tool": "delete_action", "args": [root_id]}]})
        self.assertFalse(batch["ok"])
        self.assertEqual(batch["error"]["code"], "NEEDS_CONFIRM")
        self.assertTrue(self.call("get_action", {"action": root_id})["ok"])   # nothing was deleted

    def test_werden_bridge_destructive_ops_need_the_human(self):
        self.open_project()
        self.controller.confirm_dangerous = True
        root_id = self._root_action_id()
        # WERDEN's delete_action refuses actions with matrix links, so the human
        # flow runs on a freshly added leaf action instead of the root.
        added = self.call("run_werden_tool", {"tool": "add_action", "args": ["MCP-удаление", "0", root_id]})
        self.assertTrue(added["ok"], added)
        temp_id = added["data"]["created_id"]
        from PySide6.QtWidgets import QMessageBox
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.No):
            declined = self.call("run_werden_tool", {"tool": "delete_action", "args": [temp_id],
                                                     "confirm": True})
        self.assertEqual(declined["error"]["code"], "USER_DECLINED_OR_TIMEOUT")
        self.assertTrue(self.call("get_action", {"action": temp_id})["ok"])
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
            done = self.call("run_werden_tool", {"tool": "delete_action", "args": [temp_id],
                                                 "confirm": True})
        self.assertTrue(done["ok"], done)
        self.assertFalse(self.call("get_action", {"action": temp_id})["ok"])

    def test_button_guard_reports_errors(self):
        # S6: a raising button slot must reach the user as a dialog, not vanish
        # into the Qt event loop.
        from PySide6.QtWidgets import QMessageBox
        from is2_re.qtui.widgets import button

        def boom():
            raise ValueError("тест ошибки")

        recorded = []
        with mock.patch.object(QMessageBox, "warning",
                               side_effect=lambda parent, title, text: recorded.append((title, text))):
            bad = button("Тест", boom)
            bad.click()
            calls = []
            good = button("Норм", lambda: calls.append(1))
            good.click()
            # clicked(bool) on a checkable button: a slot with one parameter
            # receives the checked flag.
            seen = []
            one_arg = button("Один аргумент", lambda checked: seen.append(checked), checkable=True)
            one_arg.click()
        self.assertEqual(len(recorded), 1)
        self.assertIn("тест ошибки", recorded[0][1])
        self.assertEqual(calls, [1])
        self.assertEqual(seen, [True])

    def test_modal_dialog_blocks_other_tools(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog
        self.open_project()
        dialog = QDialog(self.window)
        dialog.setWindowTitle("MCP-тестовый диалог")
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.show()
        self.pump()
        try:
            blocked = self.call("add_action", {"name": "x"})
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["error"]["code"], "MODAL_DIALOG_OPEN")
            allowed = self.call("get_dialogs")
            self.assertTrue(allowed["ok"], allowed)
            titles = [d["title"] for d in allowed["data"]["dialogs"]]
            self.assertIn("MCP-тестовый диалог", titles)
        finally:
            dialog.close()
            self.pump()

    def test_answer_dialog_refuses_destructive_buttons(self):
        # S2: answer_dialog must refuse destructive buttons like click_button does.
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog, QPushButton, QVBoxLayout
        self.open_project()
        dialog = QDialog(self.window)
        dialog.setWindowTitle("MCP-тестовый диалог")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QPushButton("Отмена"))
        layout.addWidget(QPushButton("Удалить"))
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.show()
        self.pump()
        try:
            refused = self.call("answer_dialog", {"button": "Удалить"})
            self.assertFalse(refused["ok"])
            self.assertEqual(refused["error"]["code"], "PRECONDITION_FAILED")
            pressed = self.call("answer_dialog", {"button": "Отмена"})
            self.assertTrue(pressed["ok"], pressed)
            self.assertEqual(pressed["data"]["clicked"], "Отмена")
        finally:
            dialog.close()
            self.pump()

    def test_journal_records_calls(self):
        self.open_project()
        self.call("get_project_summary")
        self.call("add_action", {"name": "журнал"})
        self.assertGreaterEqual(len(self.controller.journal), 2)
        entry = self.controller.journal[-1]
        self.assertEqual(entry["tool"], "add_action")
        self.assertTrue(entry["ok"])


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class IpcServerTests(unittest.TestCase):
    """Real sockets: the server marshals calls into the GUI thread and back."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name, "APPDATA": self.tmp.name,
                                                "XDG_DATA_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name,
                                                "PZKPFW_SECRETS": "file"})
        self.env.start()
        from is2_re.qtui.main_window import MainWindow
        self.window = MainWindow()
        self.window.show()
        self.pump(30)
        from is2_re.automation.ipc import McpServer
        self.server = McpServer(self.window)
        self.server.controller.confirm_dangerous = False
        self.server.enabled = True          # «Разрешить управление» — on for the IPC tests
        info = self.server.start()
        self.port = info["port"]
        self.token = info["token"]
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.stop()
        self.window.session.doc = None
        self.window.close()
        self.window.deleteLater()
        self.pump()
        self.env.stop()
        self.tmp.cleanup()

    def pump(self, n=8):
        for _ in range(n):
            self.app.processEvents()
            time.sleep(0.005)

    _USE_DEFAULT = object()

    def call_async(self, path, body=None, *, token=_USE_DEFAULT, origin=None, timeout=15):
        """HTTP call from a worker thread while the GUI thread pumps events."""
        if token is self._USE_DEFAULT:
            token = self.token
        box = {}

        def worker():
            try:
                box["result"] = _http(self.base + path, token=token,
                                      origin=origin, body=body, timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                box["result"] = ("error", str(exc))

        thread = threading.Thread(target=worker)
        thread.start()
        deadline = time.time() + timeout + 5
        while thread.is_alive() and time.time() < deadline:
            self.pump(2)
        thread.join(timeout=5)
        return box.get("result")

    def test_ping_and_token_guard(self):
        status, answer = self.call_async("/ping")
        self.assertEqual(status, 200)
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["pid"], os.getpid())
        status, _ = self.call_async("/ping", token=None)
        self.assertEqual(status, 403)
        status, _ = self.call_async("/ping", token="wrong-token")
        self.assertEqual(status, 403)

    def test_foreign_origin_is_refused(self):
        status, answer = self.call_async("/call", {"name": "app_status"}, origin="http://evil.example")
        self.assertEqual(status, 403)
        self.assertFalse(answer["ok"])

    def _raw_status(self, *, host=None, origin=None, token=None):
        """One raw HTTP/1.1 request with full control over the headers."""
        import socket
        payload = json.dumps({"name": "app_status"}).encode("utf-8")
        lines = ["POST /call HTTP/1.1",
                 f"Host: {host if host is not None else f'127.0.0.1:{self.port}'}",
                 f"X-PzKpfw-Token: {token if token is not None else self.token}",
                 f"Content-Length: {len(payload)}",
                 "Connection: close"]
        if origin is not None:
            lines.append(f"Origin: {origin}")
        raw = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + payload
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(raw)
            chunks = []
            while True:
                part = sock.recv(4096)
                if not part:
                    break
                chunks.append(part)
        head = b"".join(chunks).split(b"\r\n", 1)[0].decode("ascii", "replace")
        parts = head.split()
        return int(parts[1]) if len(parts) > 1 else 0

    def raw_call(self, **kwargs):
        """raw_call from a worker thread while the GUI thread pumps events."""
        box = {}

        def worker():
            box["status"] = self._raw_status(**kwargs)

        thread = threading.Thread(target=worker)
        thread.start()
        deadline = time.time() + 20
        while thread.is_alive() and time.time() < deadline:
            self.pump(2)
        thread.join(timeout=5)
        return box.get("status")

    def test_host_header_tricks_are_refused(self):
        self.assertEqual(self.raw_call(), 200)
        self.assertEqual(self.raw_call(host="evil.example"), 403)
        self.assertEqual(self.raw_call(host=f"localhost:{self.port + 1}"), 403)
        self.assertEqual(self.raw_call(host="127.0.0.1"), 403)          # port missing

    def test_non_ascii_token_gets_403_not_a_crash(self):
        # M1: a non-ASCII token must be a clean 403, not a TypeError in the handler.
        self.assertEqual(self.raw_call(token="секретный-токен"), 403)
        self.assertEqual(self.raw_call(), 200)                          # server still fine

    def test_origin_tricks_are_refused(self):
        # M2: exact host match — «localhost.evil.com» must not pass a prefix check.
        self.assertEqual(self.raw_call(origin="http://localhost.evil.com"), 403)
        self.assertEqual(self.raw_call(origin="http://127.0.0.1.evil.example"), 403)
        self.assertEqual(self.raw_call(origin="http://127.0.0.1"), 200)
        self.assertEqual(self.raw_call(origin="http://localhost"), 200)

    def test_tools_report_the_confirmation_timeout(self):
        # N1: /tools must report the effective (confirmation-aware) timeout, so the
        # stdio proxy does not give up before the human dialog does.
        status, answer = self.call_async("/tools")
        self.assertEqual(status, 200)
        by_name = {t["name"]: t for t in answer["tools"]}
        self.assertGreaterEqual(by_name["delete_action"]["timeout"], 120.0)
        self.assertGreaterEqual(by_name["run_werden_tool"]["timeout"], 120.0)
        self.assertEqual(by_name["get_project_summary"]["timeout"], 30.0)

    def test_stale_discovery_cleanup(self):
        # M7: files of dead instances are removed, a live instance's file stays.
        from is2_re.automation.ipc import data_dir
        folder = data_dir()
        live = folder / "mcp-999991.json"
        dead = folder / "mcp-999992.json"
        live.write_text(json.dumps({"app": "PzKpfw", "version": "1.5.0", "pid": 999991,
                                    "host": "127.0.0.1", "port": self.port, "token": "x"}))
        dead.write_text(json.dumps({"app": "PzKpfw", "version": "1.5.0", "pid": 999992,
                                    "host": "127.0.0.1", "port": 2, "token": "x"}))
        try:
            self.server._cleanup_stale_discovery()
            self.assertTrue(live.exists(), "a live instance's file must stay")
            self.assertFalse(dead.exists(), "a dead instance's file must go")
            self.assertTrue(self.server.discovery_path.exists())
        finally:
            live.unlink(missing_ok=True)
            dead.unlink(missing_ok=True)

    def test_call_reaches_the_controller(self):
        self.window.open_project(str(SAMPLE))
        self.pump()
        status, answer = self.call_async("/call", {"name": "get_project_summary"})
        self.assertEqual(status, 200)
        self.assertTrue(answer["ok"], answer)
        self.assertGreater(answer["data"]["actions"], 3)
        self.assertIn("state", answer)

    def test_disabled_app_answers_mcp_disabled(self):
        self.server.enabled = False
        status, answer = self.call_async("/call", {"name": "app_status"})
        self.assertEqual(status, 200)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "MCP_DISABLED_IN_APP")
        self.server.enabled = True

    def test_parallel_calls_are_serialised(self):
        self.window.open_project(str(SAMPLE))
        self.pump()
        # Two HTTP workers at once: the server lock lets the GUI thread answer one at a
        # time, but both must still receive a correct, complete answer.
        box_a, box_b = {}, {}

        def raw(box, name):
            box["result"] = _http(self.base + "/call", token=self.token, body={"name": name}, timeout=20)

        ta = threading.Thread(target=raw, args=(box_a, "get_project_summary"))
        tb = threading.Thread(target=raw, args=(box_b, "get_project_summary"))
        ta.start()
        tb.start()
        deadline = time.time() + 30
        while (ta.is_alive() or tb.is_alive()) and time.time() < deadline:
            self.pump(2)
        ta.join()
        tb.join()
        for box in (box_a, box_b):
            status, answer = box["result"]
            self.assertEqual(status, 200)
            self.assertTrue(answer["ok"], answer)
            self.assertGreater(answer["data"]["actions"], 3)

    def test_timeout_reports_timeout(self):
        # A tool that outlives its timeout must answer TIMEOUT, not hang the client.
        from is2_re.automation import ipc

        def slow(params):
            time.sleep(2.0)
            return {"slept": True}

        fit = self.server.controller.tools["fit"]
        self.server.controller.tools["mcp_test_slow"] = type(fit)(
            "mcp_test_slow", slow, "test", {"type": "object", "properties": {}},
            False, False, False, 0.0)
        try:
            with mock.patch.object(ipc, "DISPATCH_MARGIN", 0.2):
                started = time.time()
                status, answer = self.call_async("/call", {"name": "mcp_test_slow"}, timeout=30)
                elapsed = time.time() - started
            self.assertEqual(status, 200)
            self.assertFalse(answer["ok"])
            self.assertEqual(answer["error"]["code"], "TIMEOUT")
            self.assertLess(elapsed, 10)
        finally:
            self.server.controller.tools.pop("mcp_test_slow", None)

    def test_discovery_file_lifecycle(self):
        path = self.server.discovery_path
        self.assertTrue(path.exists(), path)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["pid"], os.getpid())
        self.assertEqual(data["port"], self.port)
        self.assertEqual(data["token"], self.token)
        self.assertTrue(data["enabled"])
        self.server.stop()
        self.assertFalse(path.exists())
        # restart works and writes the file again (a fresh random port is fine)
        info = self.server.start()
        self.assertTrue(path.exists())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["port"], info["port"])

    def test_bad_request_body(self):
        status, answer = self.call_async("/call", {"params": "not-an-object"})
        self.assertEqual(status, 400)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "BAD_REQUEST")
        status, answer = self.call_async("/call", {"name": "no_such_tool"})
        self.assertEqual(status, 200)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "NOT_FOUND")
        status, answer = self.call_async("/nope")
        self.assertEqual(status, 404)


# ---------------------------------------------------------------------------------------------
# Parity: every menu item, page and button must map to an MCP tool or be EXCLUDED with a reason.
# ---------------------------------------------------------------------------------------------

# UI label (normalised) -> MCP tool name, or a list of tools that together cover the item.
_BUTTON_TOOLS = {
    # dock page switchers
    "Формирование СПД": "show_page",
    "Декомпозиция": "show_page",
    "Параметры": "show_page",
    "Спецификации": "show_page",
    "Матричная диаграмма": "show_page",
    "Объекты": "show_page",
    # global toolbar
    "↶ Отменить": "undo",
    "↷ Повторить": "redo",
    "☼": "set_theme",
    "☾": "set_theme",
    "Вписать": "fit",
    # SPD page
    "Дерево действий": "toggle_tree",
    "+ Корневое": "add_action",
    "+ Дочернее": "add_action",
    "Вставить до": "insert_action",
    "Вставить после": "insert_action",
    "Условия ветвей…": "set_alternative_labels",
    "↑": "move_action",
    "↓": "move_action",
    "Удалить": ["delete_action", "delete_parameter", "delete_object"],
    "Изменить конструкцию ▾": "convert_action",
    "Перенумеровать z…": "renumber_codes",
    "Сохранить свойства действия": "set_action_properties",
    "+ Функция (*)": "link_parameter",
    "+ Аргумент (+)": "link_parameter",
    "+ Аргумент (?)": "link_parameter",
    "Убрать выбранную связь": "unlink_parameter",
    # params page
    "+ Параметр": "add_parameter",
    "+ Новый параметр…": "add_parameter",
    "Изменить…": "update_parameter",
    # objects page
    "+ Объект": "add_object",
    "Переименовать…": "rename_object",
    # specs page
    "Сохранить HTML…": "export_specifications_html",
    "Форма A": "get_specifications",
    "Форма B": "get_specifications",
    "Форма D": "get_specifications",
    "Форма D1": "get_specifications",
    "Форма D2": "get_specifications",
    # decomposition page
    "Сохранить лист SVG…": "export_decomposition_svg",
    "Все листы SVG…": "export_decomposition_all",
    # matrix page
    "CSV…": "export_matrix_csv",
}

# Menu group -> {label -> tool}. The «Последние файлы» group is handled separately.
_MENU_TOOLS = {
    "Проект": {
        "Новый проект с главным действием…": "new_project",
        "Открыть…": "open_project",
        "Сохранить": "save",
        "Сохранить как…": "save_as",
        "Резервные копии…": ["list_backups", "create_backup", "restore_backup"],
        "Восстановить несохранённую работу…": "restore_recovery",
        "Автосохранение в файл проекта": "set_autosave_to_file",
    },
    "Проверка": {
        "Проверить проект": "validate_project",
        "Проверить модель": "check_model",
    },
    "Экспорт": {
        "Комплект проекта (схемы, формы, проверка)…": "export_project_kit",
        "Отчёт в DOCX…": "export_docx",
        "Схема СПД в SVG…": "export_spd_svg",
        "Лист декомпозиции в SVG…": "export_decomposition_svg",
        "Все листы декомпозиции…": "export_decomposition_all",
        "Спецификации в HTML…": "export_specifications_html",
        "Матрица в CSV…": "export_matrix_csv",
        "Отчёт в HTML…": "export_report_html",
    },
    "Модули": {
        "Управление модулями…": "list_modules",
    },
    "Вид": {
        "Светлая тема": "set_theme",
        "Тёмная тема": "set_theme",
        "Подсказки при наведении": "set_tooltips",
    },
}

# UI label -> reason it has no MCP tool (chrome, assistant, display-only, or human-only).
_EXCLUDED = {
    "+": "масштаб таблицы матрицы — только отображение, доменной команды нет",
    "−": "масштаб таблицы матрицы — только отображение, доменной команды нет",
    "☰  Меню": "кнопка бокового меню приложения (UI-орган)",
    "✕": "закрыть/скрыть окно, меню или панель (UI-орган)",
    "‹ Назад": "экскурсия помощника Лелик (UI)",
    "Далее ›": "экскурсия помощника Лелик (UI)",
    "Готово": "экскурсия помощника Лелик (UI)",
    "Колесо мыши — масштаб схемы": "настройка ввода (колесо мыши), не доменная команда",
    "Классический интерфейс (Дополнительно, XML, граф)…":
        "запускает отдельный классический (Tk) процесс; не доменная команда текущего приложения",
    "Показать экскурсию": "экскурсия помощника Лелик (UI)",
    "Сменить облик": "смена облика помощника Лелик (UI)",
    "О программе": "справка об авторских правах; версия доступна через app_status",
}


def _norm(label: str) -> str:
    """Strip the check-mark prefix and surrounding whitespace from a UI label."""
    text = str(label).strip()
    while text.startswith("✓"):
        text = text[1:].strip()
    return text


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class ParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name, "APPDATA": self.tmp.name,
                                                "XDG_DATA_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name,
                                                "PZKPFW_SECRETS": "file"})
        self.env.start()
        from PySide6.QtWidgets import QMessageBox
        self.patches = [mock.patch.object(QMessageBox, name,
                                          side_effect=AssertionError(f"unexpected dialog: {name}"))
                        for name in ("question", "warning", "critical", "information")]
        for patcher in self.patches:
            patcher.start()
        from is2_re.qtui.main_window import MainWindow
        self.window = MainWindow()
        self.window.resize(1400, 860)
        self.window.show()
        self.pump(60)
        self.window.open_project(str(SAMPLE))
        self.pump(20)
        from is2_re.automation import Controller
        self.controller = Controller(self.window)
        self.tool_names = set(self.controller.tools)

    def tearDown(self):
        self.window.session._saved = None
        self.window.session.doc = None
        self.window.close()
        self.window.deleteLater()
        self.pump()
        for patcher in self.patches:
            patcher.stop()
        self.env.stop()
        self.tmp.cleanup()

    def pump(self, n=8):
        for _ in range(n):
            self.app.processEvents()
            time.sleep(0.005)

    def _tool_exists(self, tool, uncovered, label):
        if tool not in self.tool_names:
            uncovered.append(f"{label} -> неизвестный инструмент {tool!r}")

    def _check_button(self, label, uncovered):
        """One button label: it must be excluded or map to existing tools."""
        label = _norm(label)
        if not label or label in _EXCLUDED:
            return
        mapped = _BUTTON_TOOLS.get(label)
        if mapped is None:
            uncovered.append(label)
            return
        for tool in (mapped if isinstance(mapped, list) else [mapped]):
            self._tool_exists(tool, uncovered, label)

    def test_menu_pages_and_buttons_all_covered(self):
        from is2_re.qtui.main_window import PAGES
        uncovered = []

        # 1. menu entries (group-aware; «Последние файлы» is dynamic)
        for group, items in self.window.menu_entries():
            group = _norm(group)
            for label, _fn in items:
                label = _norm(label)
                if not label:
                    continue
                if group == "Последние файлы":
                    if label == "Нет последних файлов":
                        if "list_recent_files" not in self.tool_names:
                            uncovered.append("Нет последних файлов -> list_recent_files")
                    elif "open_project" not in self.tool_names:
                        uncovered.append("Последние файлы -> open_project")
                    continue
                if group in _MENU_TOOLS and label in _MENU_TOOLS[group]:
                    mapped = _MENU_TOOLS[group][label]
                    for tool in (mapped if isinstance(mapped, list) else [mapped]):
                        self._tool_exists(tool, uncovered, f"меню[{group}]: {label}")
                elif label in _EXCLUDED:
                    continue
                else:
                    uncovered.append(f"меню[{group}]: {label}")

        # 2. module menu commands (dynamic; empty in the test environment)
        for label, _fn in self.window.dock.menu_commands():
            label = _norm(label)
            if not label:
                continue
            if label == self.window.REPORT_COMMAND:
                if "export_docx" not in self.tool_names:
                    uncovered.append(f"{label} -> export_docx")
            elif label not in _EXCLUDED:
                uncovered.append(f"команда модуля: {label}")

        # 3. pages: every page key is reachable through show_page
        page_keys = {key for key, _title in PAGES}
        show_page = self.controller.tools.get("show_page")
        self.assertIsNotNone(show_page, "нет инструмента show_page")
        enum = set(show_page.schema.get("properties", {}).get("page", {}).get("enum", []))
        for key in page_keys:
            if key not in enum:
                uncovered.append(f"страница {key!r} не в enum show_page {sorted(enum)}")

        # 4. every button text on every page
        from PySide6.QtWidgets import QPushButton, QToolButton
        for key in list(self.window.pages):
            self.window.show_page(key)
            self.pump(4)
        for button in self.window.findChildren(QPushButton) + self.window.findChildren(QToolButton):
            self._check_button(button.text(), uncovered)

        self.assertEqual(uncovered, [],
                         "эти пункты UI не покрыты инструментами MCP и не добавлены в EXCLUDED:\n  "
                         + "\n  ".join(uncovered))


if __name__ == "__main__":
    unittest.main()
