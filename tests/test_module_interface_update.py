import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from is2_re import modules as pz


def install_classic_copy(root: Path, ident="is2-check", package="is2_check"):
    """An installed module from 1.1.1: no 'toolkits', so classic interface only."""
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "old.zip"
        manifest = {"id": ident, "name": "Old", "version": "1.0.0", "min_app_version": "1.0.0",
                    "entry": f"{package}:register"}
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("module.json", json.dumps(manifest))
            zf.writestr(f"{package}/__init__.py", "def register(api):\n    raise RuntimeError('tk only')\n")
        pz.install_archive(archive, root, expected_id=ident)


class Host:
    module_toolkit = "qt"


class InterfaceUpdateTests(unittest.TestCase):
    def test_classic_only_module_is_not_started_in_qt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_classic_copy(root)
            loaded = pz.load_modules(Host(), pz.installed_modules(root))
            self.assertTrue(pz.needs_interface_update(loaded[0]))
            self.assertFalse(loaded[0].loaded)

    def test_update_uses_the_copy_next_to_the_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_classic_copy(root)
            self.assertEqual(pz.update_for_interface(["is2-check"], "qt", root), {"is2-check": ""})
            module = pz.installed_modules(root)[0]
            self.assertIn("qt", module.manifest.toolkits)
            self.assertTrue((module.path / "is2_check" / "qt_panel.py").is_file())

    def test_newer_copy_next_to_the_sources_replaces_the_installed_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_classic_copy(root, "ai-assistant", "ai_assistant")
            self.assertTrue(pz.refresh_from_sources(root))
            module = pz.installed_modules(root)[0]
            self.assertIn("qt", module.manifest.toolkits)
            self.assertEqual(pz.refresh_from_sources(root), [])      # nothing newer the second time

    def test_bundled_modules_declare_both_interfaces(self):
        for ident in ("ai-assistant", "is2-check"):
            folder = pz.source_module_folders()[ident]
            manifest = pz.parse_manifest(json.loads((folder / "module.json").read_text(encoding="utf-8")))
            self.assertEqual(set(manifest.toolkits), {"qt", "tk"})


if __name__ == "__main__":
    unittest.main()
