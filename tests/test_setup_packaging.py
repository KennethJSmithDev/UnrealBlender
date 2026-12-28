"""Offline source packaging and read-only setup diagnostics."""
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import check_setup
import package_addons as pack


class SetupPackagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "source"
        blender = self.repo / "blender_addon" / "blender_ue_bridge"
        unreal = self.repo / "unreal_plugin" / "BlenderUEBridge"
        packages = {
            "blender_ue_bridge.zip": (blender, ["__init__.py", "preflight.py"]),
            "BlenderUEBridge.zip": (unreal, [
                "BlenderUEBridge.uplugin", "Content/Python/init_unreal.py"]),
        }
        self.patches = [
            patch.object(pack, "ROOT", self.repo),
            patch.object(pack, "PACKAGES", packages),
            patch.object(check_setup, "ROOT", self.repo),
            patch.object(check_setup, "PACKAGES", packages),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        blender.mkdir(parents=True)
        (blender / "__init__.py").write_text(
            "bl_info = {'version': (0, 1, 0), 'blender': (4, 2, 0)}\n", encoding="utf8")
        (blender / "preflight.py").write_text("def check(): return True\n", encoding="utf8")
        unreal.mkdir(parents=True)
        (unreal / "BlenderUEBridge.uplugin").write_text(json.dumps({
            "FileVersion": 3, "VersionName": "0.1.0-preview",
            "Plugins": [{"Name": "PythonScriptPlugin", "Enabled": True},
                        {"Name": "EditorScriptingUtilities", "Enabled": True}],
        }), encoding="utf8")
        (unreal / "Content" / "Python").mkdir(parents=True)
        (unreal / "Content" / "Python" / "init_unreal.py").write_text(
            "# no import side effects in this synthetic test\n", encoding="utf8")
        (self.repo / "LICENSE").write_text("synthetic test license\n", encoding="utf8")
        # Simulate irrelevant private donor: allowlist must exclude it.
        (blender / "private_donor.blend").write_bytes(b"not distributable")
        self.out = self.root / "packages"

    def _args(self, **kw):
        return SimpleNamespace(**dict({
            "package_dir": self.out, "blender_executable": None,
            "blender_version": None, "blender_addon_dir": None,
            "unreal_engine": None, "unreal_project": None,
        }, **kw))

    def _installed_pair(self):
        self.project_root = self.root / "test-project"
        self.project_root.mkdir()
        self.project = self.project_root / "Synthetic.uproject"
        project_plugins = ["BlenderUEBridge", "PythonScriptPlugin", "EditorScriptingUtilities"]
        self.project.write_text(json.dumps({"Plugins": [
            {"Name": n, "Enabled": True} for n in project_plugins]}), encoding="utf8")
        self.installed_addon = self.root / "addons"
        # Safe synthetic ZIPs just built by our own packager, not arbitrary inputs.
        for name, dst in (("blender_ue_bridge.zip", self.installed_addon),
                          ("BlenderUEBridge.zip", self.project_root / "Plugins")):
            with zipfile.ZipFile(self.out / name) as z:
                z.extractall(dst)
        self.engine = self.root / "engine-install"
        engine = self.engine / "Engine"
        (engine / "Build").mkdir(parents=True)
        (engine / "Build" / "Build.version").write_text(json.dumps({
            "MajorVersion": 5, "MinorVersion": 9, "PatchVersion": 0}), encoding="utf8")
        for name in project_plugins[1:]:
            d = engine / "Plugins" / "Editor" / name
            d.mkdir(parents=True)
            (d / (name + ".uplugin")).write_text('{"FileVersion":3}', encoding="utf8")

    def test_deterministic_allowlisted_packages_and_manifest(self):
        first = pack.build_packages(self.out)
        second = pack.build_packages(self.root / "separate")
        self.assertEqual(first, second)
        for product in first:
            zip_path = self.out / product["name"]
            manifest = pack.verify_package(zip_path)
            with zipfile.ZipFile(zip_path) as z:
                self.assertIsNone(z.testzip())
                self.assertTrue(any(n.endswith("/LICENSE") for n in z.namelist()))
                self.assertFalse(any("private_donor" in n for n in z.namelist()))
                self.assertNotIn(str(self.root), z.read(
                    f"{manifest['package']}/{pack.MANIFEST}").decode())
            self.assertEqual(manifest["format"], pack.MANIFEST_FORMAT)
            self.assertEqual(len(manifest["files"]) + 1, product["members"])

    def test_preflight_pair_never_overwrites_one_existing_zip(self):
        self.out.mkdir()
        target = self.out / "BlenderUEBridge.zip"
        target.write_bytes(b"keep me")
        with self.assertRaises(FileExistsError):
            pack.build_packages(self.out)
        self.assertEqual(target.read_bytes(), b"keep me")
        self.assertFalse((self.out / "blender_ue_bridge.zip").exists())

    def test_missing_source_builds_nothing(self):
        (pack.PACKAGES["blender_ue_bridge.zip"][0] / "preflight.py").unlink()
        with self.assertRaises(FileNotFoundError):
            pack.build_packages(self.out)
        self.assertFalse(self.out.exists())

    def test_missing_imported_runtime_module(self):
        src = pack.PACKAGES["blender_ue_bridge.zip"][0] / "__init__.py"
        src.write_text(src.read_text() + "from .excluded_module import unavailable\n")
        with self.assertRaises(ValueError):
            pack.build_packages(self.out)
        self.assertFalse(self.out.exists())

    def test_mixed_package_versions_rejected_before_writing(self):
        src = pack.PACKAGES["BlenderUEBridge.zip"][0] / "BlenderUEBridge.uplugin"
        obj = json.loads(src.read_text())
        obj["VersionName"] = "0.2.0-preview"
        src.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):
            pack.build_packages(self.out)
        self.assertFalse(self.out.exists())

    def test_crc_valid_tampered_member_rejected(self):
        pack.build_packages(self.out)
        changed = io.BytesIO()
        with zipfile.ZipFile(self.out / "blender_ue_bridge.zip") as old, zipfile.ZipFile(changed, "w") as z:
            for name in old.namelist():
                z.writestr(name, (b"# altered despite valid ZIP CRC\n"
                                  if name.endswith("preflight.py") else old.read(name)))
        changed.seek(0)
        with self.assertRaises(ValueError):
            pack.verify_package(changed)

    def test_unexpected_paths_rejected(self):
        pack.build_packages(self.out)
        for extra in ("../evil.py", "blender_ue_bridge/PRIVATE.blend",
                      "blender_ue_bridge/PREFLIGHT.py"):
            altered = io.BytesIO()
            with zipfile.ZipFile(self.out / "blender_ue_bridge.zip") as old, zipfile.ZipFile(altered, "w") as z:
                for name in old.namelist():
                    z.writestr(name, old.read(name))
                z.writestr(extra, b"extra payload")
            altered.seek(0)
            with self.assertRaises(ValueError):
                pack.verify_package(altered)

    def test_all_synthetic_preconditions_checked(self):
        pack.build_packages(self.out)
        self._installed_pair()
        args = self._args(blender_version="5.3.1",
                          blender_addon_dir=self.installed_addon / "blender_ue_bridge",
                          unreal_engine=self.engine, unreal_project=self.project)
        report = check_setup.check_setup(args)
        self.assertEqual(report["status"], "checks_passed")
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertIn("no install", report["scope"].lower())

    def test_old_blender_disabled_plugin_and_modified_install_rejected(self):
        pack.build_packages(self.out)
        self._installed_pair()
        desc = json.loads(self.project.read_text())
        desc["Plugins"][1]["Enabled"] = False
        self.project.write_text(json.dumps(desc), encoding="utf8")
        installed = self.project_root / "Plugins" / "BlenderUEBridge"
        (installed / "Content/Python/init_unreal.py").write_text("# local edits", encoding="utf8")
        report = check_setup.check_setup(self._args(
            blender_version="4.1.9", unreal_engine=self.engine,
            unreal_project=self.project))
        self.assertEqual(report["status"], "blocked")
        failed = {r["check"] for r in report["checks"] if r["status"] == "blocker"}
        self.assertIn("blender_version", failed)
        self.assertIn("project_plugin:PythonScriptPlugin", failed)
        self.assertIn("unreal_install_files", failed)

    def test_archive_only_is_incomplete_not_runtime_ready(self):
        pack.build_packages(self.out)
        report = check_setup.check_setup(self._args())
        self.assertEqual(report["status"], "incomplete")
        self.assertTrue(any(r["status"] == "not_checked" for r in report["checks"]))


if __name__ == "__main__":
    unittest.main()
