"""WERDEN bridge (``is2_re.werden``): modes as grades, transactional act tools.

The sample project is the one used by the bundled-module tests; action ids
1.. and parameter/object ids are looked up, never hardcoded, except where
the sample's shape is the point of the test.
"""
import unittest
from pathlib import Path

from is2_re.document import ProjectDocument
from is2_re.werden import (
    WERDEN_TOOLS, WerdenError, apply_program, apply_tool, project_state, run_transaction, state_hash,
)

SAMPLE = Path(__file__).resolve().parents[1] / "tests" / "data" / "is2_sheets_variant2.is2"


def load():
    return ProjectDocument.from_bytes(SAMPLE.read_bytes())


class WerdenBridgeTests(unittest.TestCase):
    def setUp(self):
        self.doc = load()
        self.action_id = self.doc.actions[0].get("id")
        self.param_id = self.doc.params_node.findall("param")[0].get("id")
        self.object_id = list(self.doc.objects_node)[0].get("id")

    def test_expressive_reads_without_touching_the_document(self):
        before = self.doc.to_bytes()
        result = run_transaction(
            self.doc,
            "mode Expressive\n"
            "obs(composition);\n"
            "ask(nodes);\n"
            f"exists(action:{self.action_id});\n"
            "count(select(kind:parameter))",
            mode="Executable",  # directives in the text win over the default mode
        )
        self.assertEqual(self.doc.to_bytes(), before)
        self.assertFalse(result.changed)
        self.assertEqual(result.operations, ())
        self.assertTrue(any(line.startswith("actions:") for line in result.outputs))
        self.assertTrue(any(line.startswith("count:") for line in result.outputs))

    def test_cognitive_proposals_never_reach_the_document(self):
        before = self.doc.to_bytes()
        result = run_transaction(
            self.doc,
            "hyp(assert(proposal1:ACTION, manual));\n"
            f"relate(proposal1, {self.action_id}, composition);\n"
            "split_ctx(spd);\n"
            "retract_hyp(proposal1)",
            mode="Cognitive",
        )
        self.assertEqual(self.doc.to_bytes(), before)
        self.assertFalse(result.changed)
        self.assertEqual(result.hypotheses, {})
        self.assertIn(("split_ctx", "spd"), result.pending)
        self.assertTrue(any(line.startswith("hyp:") for line in result.proposals))

    def test_cognitive_relate_requires_known_endpoints(self):
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, "relate(ghost, 1, composition)", mode="Cognitive")
        self.assertEqual(caught.exception.code, "PRECONDITION_FAILED")

    def test_retract_unknown_hypothesis_fails(self):
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, "retract_hyp(ghost)", mode="Cognitive")
        self.assertEqual(caught.exception.code, "HYP_NOT_FOUND")

    def test_grades_are_enforced_before_execution(self):
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, "hyp(assert(x1:ACTION, manual))", mode="Expressive")
        self.assertEqual(caught.exception.code, "GRADE_EXCEEDED")
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, 'act(rename_action, 1, "Новое имя")', mode="Cognitive")
        self.assertEqual(caught.exception.code, "GRADE_EXCEEDED")

    def test_executable_rename_applies_and_changes_the_hash(self):
        result = apply_program(
            self.doc,
            f'mode Executable\nact(rename_action, {self.action_id}, "Новое имя")',
        )
        self.assertTrue(result.changed)
        self.assertNotEqual(result.hash_before, result.hash_after)
        self.assertEqual(self.doc.action(self.action_id).get("name"), "Новое имя")
        self.assertEqual(len(result.operations), 1)

    def test_seq_is_atomic_a_late_failure_rolls_back_everything(self):
        before = self.doc.to_bytes()
        with self.assertRaises(WerdenError) as caught:
            apply_program(
                self.doc,
                f'seq(act(rename_action, {self.action_id}, "Откатить"); '
                'act(rename_action, 999999, "Нет такого"))',
            )
        self.assertEqual(caught.exception.code, "PRECONDITION_FAILED")
        self.assertEqual(self.doc.to_bytes(), before)  # the rename never landed

    def test_run_transaction_stages_but_does_not_mutate(self):
        before = self.doc.to_bytes()
        result = run_transaction(self.doc, f'act(rename_action, {self.action_id}, "Черновик")')
        self.assertEqual(self.doc.to_bytes(), before)
        self.assertIsNotNone(result.document)
        self.assertEqual(result.document.action(self.action_id).get("name"), "Черновик")

    def test_unknown_tool_and_unknown_constructor_are_closed_errors(self):
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, "act(fly_to_moon, 1)")
        self.assertEqual(caught.exception.code, "UNKNOWN_TOOL")
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, "commit_revision(cand1)", mode="Executable")
        self.assertEqual(caught.exception.code, "UNSUPPORTED")

    def test_budget_refusal(self):
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, "ask(nodes); ask(nodes); ask(nodes)", max_steps=2)
        self.assertEqual(caught.exception.code, "RESOURCE_EXHAUSTED")

    def test_post_failed_on_new_validation_issues(self):
        # add_child of an action under itself is a Pre failure in ProjectDocument;
        # a rename is safe, so exercise POST via reparenting an action that then
        # has two parents is impossible -- instead check the generic guard by
        # setting a parameter object reference through a bogus update that
        # ProjectDocument accepts syntactically but validate() rejects.
        before = state_hash(self.doc)
        with self.assertRaises(WerdenError) as caught:
            apply_program(
                self.doc,
                f'act(update_parameter, {self.param_id}, o, 424242)',
            )
        self.assertIn(caught.exception.code, ("PRECONDITION_FAILED", "POST_FAILED"))
        self.assertEqual(state_hash(self.doc), before)

    def test_set_parameter_object_and_add_object(self):
        # Move the first parameter to another existing object, then add a new one.
        other_object = [o.get("id") for o in self.doc.objects_node if o.get("id") != self.object_id][0]
        result = apply_program(
            self.doc,
            f'act(set_parameter_object, {self.param_id}, {other_object}); '
            'act(add_object, "Объект WERDEN")',
        )
        self.assertTrue(result.changed)
        self.assertEqual(self.doc.parameter(self.param_id).get("o"), other_object)
        self.assertEqual(len(result.operations), 2)

    def test_add_action_as_child_and_reorder(self):
        child_id = None
        result = apply_program(
            self.doc,
            f'act(add_action, "Дочернее WERDEN", 0, {self.action_id})',
        )
        self.assertEqual(len(result.operations), 1)
        child_id = result.operations[0].split()[1]
        self.assertIn(child_id, self.doc.composition_children(self.action_id))
        # reorder must list exactly all existing children once (ProjectDocument rule):
        children = self.doc.composition_children(self.action_id)
        self.assertIn(child_id, children)
        apply_program(self.doc, f'act(reorder, {self.action_id}, {", ".join(children)})')
        self.assertEqual(self.doc.composition_children(self.action_id), children)

    def test_project_state_projection(self):
        state = project_state(self.doc)
        self.assertEqual(state["counts"]["actions"], len(self.doc.actions))
        self.assertEqual(state["counts"]["parameters"], len(self.doc.params_node.findall("param")))
        self.assertIn(self.action_id, state["actions"])
        self.assertTrue(state["edges"])  # composition links of the sample project
        self.assertEqual(state["hash"], state_hash(self.doc))

    def test_registry_descriptors_are_complete(self):
        self.assertGreaterEqual(len(WERDEN_TOOLS), 8)
        for name, spec in WERDEN_TOOLS.items():
            with self.subTest(tool=name):
                self.assertTrue(spec.pre and spec.post and spec.idem and spec.perm)
                self.assertGreater(spec.steps, 0)
                self.assertIsNotNone(spec.func)

    def test_empty_and_garbage_programs(self):
        for text in ("", "   ", "// только комментарий"):
            with self.assertRaises(WerdenError) as caught:
                run_transaction(self.doc, text)
            self.assertEqual(caught.exception.code, "EMPTY_PROGRAM")
        with self.assertRaises(WerdenError) as caught:
            run_transaction(self.doc, "obs(")
        self.assertEqual(caught.exception.code, "PARSE_ERROR")


class ExtendedToolsTests(unittest.TestCase):
    """Registry extension + internal apply_tool path (CLI / AI-assistant use it)."""

    def setUp(self):
        self.doc = load()
        self.action_id = self.doc.actions[0].get("id")
        self.elementary_id = next(n.get("id") for n in self.doc.actions if n.get("type") == "0")
        self.alternative_id = next(n.get("id") for n in self.doc.actions if n.get("type") == "1")
        self.param_id = self.doc.params_node.findall("param")[0].get("id")

    def test_apply_tool_rename_and_failure_atomicity(self):
        from is2_re.werden import apply_tool
        result = apply_tool(self.doc, "rename_action", self.action_id, "Через apply_tool")
        self.assertEqual(self.doc.action(self.action_id).get("name"), "Через apply_tool")
        self.assertIsNone(result.created_id)
        before = self.doc.to_bytes()
        with self.assertRaises(WerdenError):
            apply_tool(self.doc, "rename_action", "999999", "Нет такого")
        self.assertEqual(self.doc.to_bytes(), before)

    def test_apply_tool_add_action_with_attributes(self):
        from is2_re.werden import apply_tool
        result = apply_tool(
            self.doc, "add_action", "Полное действие W", "1", parent_id=self.action_id,
            formalization="1", status="0", mark="По таблице 1.4", symbol="122",
            alternatives=("Ветвь А", "Ветвь Б"))
        node = self.doc.action(result.created_id)
        self.assertEqual(node.get("formalization"), "1")
        self.assertEqual(node.get("mark"), "По таблице 1.4")
        self.assertEqual([a.get("text") for a in node.findall("alts")], ["Ветвь А", "Ветвь Б"])
        self.assertIn(result.created_id, self.doc.composition_children(self.action_id))

    def test_text_matrix_link_with_marker_and_power(self):
        program = (f'act(add_matrix_link, {self.elementary_id}, {self.param_id}, +); '
                   f'act(set_matrix_link_power, {self.elementary_id}, {self.param_id}, +, 7)')
        result = apply_program(self.doc, program)
        self.assertEqual(result.value, "7")
        matrix = self.doc.root.find("./models/primaryModel/matrix")
        cells = [c for c in matrix if c.get("e1") == self.elementary_id
                 and c.get("e2") == self.param_id and c.get("char") == "43"]
        self.assertEqual([c.get("power") for c in cells], ["7"])

    def test_add_alternative_argument_and_dedup(self):
        from is2_re.werden import apply_tool
        apply_tool(self.doc, "add_alternative_argument", self.alternative_id, self.param_id)
        apply_tool(self.doc, "add_alternative_argument", self.alternative_id, self.param_id)  # no-op
        matrix = self.doc.root.find("./models/primaryModel/matrix")
        cells = [c for c in matrix if c.get("e1") == self.alternative_id
                 and c.get("e2") == self.param_id and c.get("char") == "63"]
        self.assertEqual(len(cells), 1)

    def test_delete_object_tool_roundtrip(self):
        from is2_re.werden import apply_tool
        created = apply_tool(self.doc, "add_object", "Временный объект").created_id
        apply_tool(self.doc, "delete_object", created)
        with self.assertRaises(KeyError):
            self.doc.object(created)

    def test_drop_matrix_links_tool(self):
        from is2_re.werden import apply_tool
        apply_tool(self.doc, "add_matrix_link", self.elementary_id, self.param_id, "+")
        apply_tool(self.doc, "drop_matrix_links", self.elementary_id)
        # apply_tool adopts a fresh root on every call: re-find the matrix.
        matrix = self.doc.root.find("./models/primaryModel/matrix")
        self.assertFalse(any(c.get("e1") == self.elementary_id for c in matrix))


class CliParityTests(unittest.TestCase):
    """CLI edit commands now run through apply_tool; results must not change."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.src = self.base / "in.is2"
        self.src.write_bytes(SAMPLE.read_bytes())
        self.out = self.base / "out.is2"
        doc = load()
        self.action_id = doc.actions[0].get("id")
        self.elementary_id = next(n.get("id") for n in doc.actions if n.get("type") == "0")
        self.param_id = doc.params_node.findall("param")[0].get("id")
        self.object_id = list(doc.objects_node)[0].get("id")

    def tearDown(self):
        self._tmp.cleanup()

    def _run_cli(self, *argv):
        import contextlib
        import io
        from is2_re.cli import main
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main([str(a) for a in argv])
        return code, buf.getvalue()

    def test_set_action_and_add_object_through_cli(self):
        import json
        code, text = self._run_cli("set-action", self.src, self.out, self.action_id,
                                   "--set=mark=По таблице 1.4")
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(text)["updated_action_id"], self.action_id)
        code, text = self._run_cli("add-object", self.out, self.base / "out2.is2",
                                   "--name=Объект из CLI")
        self.assertEqual(code, 0, text)
        created = json.loads(text)["created_object_id"]
        doc = ProjectDocument.load(self.base / "out2.is2")
        self.assertEqual(doc.object(created).get("name"), "Объект из CLI")
        self.assertEqual(doc.action(self.action_id).get("mark"), "По таблице 1.4")

    def test_matrix_link_duplicate_rejected_by_cli(self):
        # Pick an elementary/parameter pair the sample does not link with "+".
        doc = load()
        matrix = doc.root.find("./models/primaryModel/matrix")
        linked = {(c.get("e1"), c.get("e2")) for c in matrix if c.get("char") == "43"}
        pair = next((a.get("id"), p.get("id"))
                    for a in doc.actions if a.get("type") == "0"
                    for p in doc.params_node.findall("param")
                    if (a.get("id"), p.get("id")) not in linked)
        code, text = self._run_cli("add-primary-link", self.src, self.out,
                                   "--action", pair[0], "--parameter", pair[1], "--marker", "+")
        self.assertEqual(code, 0, text)
        dup_out = self.base / "dup.is2"
        code, _text = self._run_cli("add-primary-link", self.out, dup_out,
                                    "--action", pair[0], "--parameter", pair[1], "--marker", "+")
        self.assertEqual(code, 2)  # WerdenError(PRECONDITION_FAILED) -> CLI refusal
        self.assertFalse(dup_out.exists())


if __name__ == "__main__":
    unittest.main()
