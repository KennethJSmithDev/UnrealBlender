"""Test artist-facing native menu admission and safe notification routing."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from test_bridge_contract import manifest, rgba_png
import bridge_menu
import bridge_contract


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.path=self.root/"manifest.json"
        self.doc=manifest()
        self.doc["warnings"]=["A source warning"]
        self.path.write_text(json.dumps(self.doc),encoding="utf8")
        (self.root/"scene.fbx").write_bytes(b"synthetic FBX admission fixture")
        self.logs=[]
        self.notices=[]
        self.u=SimpleNamespace(log=self.logs.append,log_warning=self.logs.append,
                               log_error=self.logs.append,AppMsgType=SimpleNamespace(OK="OK"),
                               EditorDialog=SimpleNamespace(show_message=lambda *x:self.notices.append(x)))

    def test_inspect_shared_contract_without_mutation(self):
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        info=bridge_menu.inspect_bundle_file(self.path)
        self.assertEqual(info["digest"],bridge_contract.prepare_bundle(self.path)["digest"])
        self.assertEqual(info["material_count"],1)
        self.assertEqual(info["state"],"bundle_validated")
        self.assertIn("without creating assets",bridge_menu._summary_text(info))
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_missing_payload_blocks_import_before_native_call(self):
        (self.root/"scene.fbx").unlink()
        with patch.dict(sys.modules,{"unreal":self.u}),patch.object(bridge_menu.os,"name","nt"),patch.object(bridge_menu,"_pick_windows_manifest",return_value=str(self.path)),patch("blender_ue_bridge.import_bundle") as importer:
            bridge_menu.choose_and_import()
            importer.assert_not_called()
        self.assertIn("No native assets were created",self.notices[0][1])

    def test_success_message_actual_backend_and_repeat(self):
        rec={"state":"already_imported","asset_root":"/Game/BlenderUEBridge/B_001","material_backend":"graph","assets":["asset"],"warnings":["explicit fallback"]}
        with patch.dict(sys.modules,{"unreal":self.u}),patch.object(bridge_menu.os,"name","nt"),patch.object(bridge_menu,"_pick_windows_manifest",return_value=str(self.path)),patch("blender_ue_bridge.import_bundle",return_value=rec) as importer:
            bridge_menu.choose_and_import("native_gltf")
            importer.assert_called_once_with(self.path,material_backend="native_gltf")
        self.assertIn("already_imported",self.notices[0][1])
        self.assertIn("Backend: graph",self.notices[0][1])

    def test_cancel_never_imports_or_reports_error(self):
        with patch.dict(sys.modules,{"unreal":self.u}),patch.object(bridge_menu.os,"name","nt"),patch.object(bridge_menu,"_pick_windows_manifest",return_value=None),patch("blender_ue_bridge.import_bundle") as importer:
            bridge_menu.choose_and_import()
            importer.assert_not_called()
        self.assertFalse(self.notices)

    def test_partial_error_has_actionable_no_overwrite_note(self):
        with patch.dict(sys.modules,{"unreal":self.u}),patch.object(bridge_menu.os,"name","nt"),patch.object(bridge_menu,"_pick_windows_manifest",return_value=str(self.path)),patch("blender_ue_bridge.import_bundle",side_effect=ValueError("Native graph failed")):
            bridge_menu.choose_and_import()
        self.assertIn("isolated target",self.notices[0][1])
        self.assertIn("do not delete or retry",self.notices[0][1])

    def test_dialog_failure_does_not_change_result(self):
        self.u.EditorDialog.show_message=lambda *_: (_ for _ in ()).throw(RuntimeError("unavailable"))
        bridge_menu._notify(self.u,"Result","Imported")
        self.assertTrue(any("Imported" in msg for msg in self.logs))
        self.assertTrue(any("unavailable" in msg for msg in self.logs))


if __name__=="__main__":
    unittest.main()
