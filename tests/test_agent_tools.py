"""Offline host orchestration, path/identity boundaries and fail-closed behavior."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock
from test_bridge_contract import ROOT, contract

sys.path.insert(0, str(ROOT))
from agent_tools import protocol, blender_host, unreal_host


class AgentToolsTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name)
        self.allowed=self.root/"approved"
        self.allowed.mkdir()
        self.src=self.allowed/"source.blend"; self.src.write_bytes(b"synthetic mock")
        self.destination=self.allowed/"Result.uebridge"
        self.selected=N(name="Hero", material_slots=[])
        self.bpy=N(data=N(filepath=str(self.src), is_dirty=False, libraries=[]),
                   context=N(scene=N(name="Demo"), selected_objects=[self.selected]),
                   path=N(abspath=lambda raw,library=None:raw))
        self.inspect=Mock(return_value={"mesh_export_admission":"strict_direct","counts":{},
             "required_blockers":[],"rows":[{"domain":"material","name":"C:\\secret\\map.png",
                                           "status":"direct","reason":"read /private/item.png","recommendation":"Check source"}]})
        self.image_refs=Mock(return_value=[])
        self.export=Mock(side_effect=self._export)
        self.bridge=N(export_bundle=self.export)
        self.game_root="/Game/AgentBridge"
        self.lib=N(does_directory_exist=Mock(return_value=False))
        self.unreal=N(EditorAssetLibrary=self.lib)
        self.importer=Mock(side_effect=self._import)
        self.uebridge=N(import_bundle=self.importer,contract=contract)

    def _export(self, context, output_dir, strict, **opts):
        self.assertTrue(strict)
        p=Path(output_dir);p.mkdir()
        (p/"scene.fbx").write_bytes(b"mock FBX")
        mat={"name":"Surface","base_color":[1,1,1,1],"metallic":0,"roughness":.5,
             "emissive_color":[0,0,0],"emissive_strength":0,"opacity":1,"textures":{}}
        m={"schema_version":1,"fbx":"scene.fbx","mesh_type":"static","materials":[mat],"warnings":["private/path"]}
        (p/"manifest.json").write_text(json.dumps(m),encoding="utf-8")
        return m

    def _import(self,path,destination,material_backend):
        b=contract.prepare_bundle(path)
        return {"state":"imported","digest":b["digest"],"asset_root":contract.destination_path(destination,b["digest"]),
                "mesh_type":"static","assets":["/Game/private"],"materials":{"Surface":"/Game/private"},
                "textures":[],"receipt":str(self.root/"private.json"),
                "material_backend_requested":material_backend,"material_backend":"graph"}

    def source(self,operation="inspect_selected",**kw):
        r={"protocol_version":1,"request_id":"r1","operation":operation,"scene_name":"Demo",
           "selected_objects":["Hero"],"blend_path":str(self.src)}
        if operation=="export_selected":r["output_directory"]=str(self.destination)
        return {**r,**kw}

    def b_run(self,request):
        return blender_host.run(request,allowed_roots=[self.allowed],bpy_module=self.bpy,
                                bridge_module=self.bridge,inspect_function=self.inspect,
                                contract_module=contract,image_refs_function=self.image_refs)

    def u_request(self,export):
        return {"protocol_version":1,"request_id":"r2","operation":"import_bundle",
                "manifest_path":str(self.destination/"manifest.json"),
                "expected_manifest_sha256":export["manifest_sha256"],"expected_bundle_digest":export["bundle_digest"],
                "destination":self.game_root+"/Job1"}

    def u_run(self,r):
        return unreal_host.run(r,allowed_roots=[self.allowed],allowed_game_root=self.game_root,
                               unreal_module=self.unreal,bridge_module=self.uebridge)

    def test_inspect_pathfree_and_no_export(self):
        got=self.b_run(self.source())
        self.assertEqual(got["state"],"inspected",got)
        self.assertNotIn("secret",json.dumps(got))
        self.assertNotIn("private/item",json.dumps(got))
        self.assertFalse(self.export.called)

    def test_export_then_unreal_identity_bound_native_dispatch(self):
        exp=self.b_run(self.source("export_selected"))
        self.assertEqual(exp["state"],"exported",exp)
        self.assertEqual(exp["manifest_sha256"],hashlib.sha256((self.destination/"manifest.json").read_bytes()).hexdigest())
        req=self.u_request(exp);got=self.u_run(req)
        self.assertEqual(got["state"],"imported",got)
        self.assertEqual(got["bundle_digest"],exp["bundle_digest"])
        self.assertEqual(got["native_assets"],1)
        self.assertNotIn("/Game/private",json.dumps(got)); self.assertNotIn("private.json",json.dumps(got))
        self.importer.assert_called_once()

    def test_selection_scene_dirty_and_output_guards(self):
        for request in (self.source(scene_name="Other"),self.source(selected_objects=["Other"]),
                        self.source(blend_path=None),self.source("export_selected",strict=False)):
            self.assertEqual(self.b_run(request)["state"],"blocked")
        self.assertFalse(self.inspect.called)
        self.bpy.data.is_dirty=True
        self.assertEqual(self.b_run(self.source("export_selected"))["state"],"blocked")
        self.bpy.data.is_dirty=False; self.destination.mkdir()
        self.assertEqual(self.b_run(self.source("export_selected"))["state"],"blocked")
        self.assertFalse(self.export.called)

    def test_bake_needs_explicit_admission_and_never_fallback(self):
        self.inspect.return_value["mesh_export_admission"]="direct_with_bake_opt_in"
        self.assertEqual(self.b_run(self.source("export_selected"))["state"],"blocked")
        r=self.source("export_selected",options={"bake_procedural":True,"bake_resolution":64})
        self.assertEqual(self.b_run(r)["state"],"exported")
        self.assertTrue(self.export.call_args.kwargs["strict"])
        self.assertTrue(self.export.call_args.kwargs["bake_procedural"])

    def test_changed_payload_or_raw_manifest_blocks_before_native_import(self):
        exp=self.b_run(self.source("export_selected"));req=self.u_request(exp)
        manifest=self.destination/"manifest.json";raw=manifest.read_bytes();manifest.write_bytes(raw+b"\n")
        self.assertEqual(self.u_run(req)["blocker"]["code"],"bundle_identity_mismatch")
        manifest.write_bytes(raw);(self.destination/"scene.fbx").write_bytes(b"changed")
        self.assertEqual(self.u_run(req)["blocker"]["code"],"bundle_identity_mismatch")
        self.assertFalse(self.importer.called)

    def test_bundle_escaping_payload_rejected_before_contract(self):
        exp=self.b_run(self.source("export_selected"))
        f=self.destination/"manifest.json"; m=json.loads(f.read_text())
        m["fbx"]="../outside.fbx";f.write_text(json.dumps(m))
        prepare=Mock()
        with self.assertRaises(protocol.Blocked):
            protocol.manifest_identity(f,prepare)
        self.assertFalse(prepare.called)

    def test_fresh_unreal_destination_and_allowed_prefix(self):
        exp=self.b_run(self.source("export_selected"));req=self.u_request(exp)
        self.assertEqual(self.u_run({**req,"destination":"/Game/Other"})["state"],"blocked")
        self.lib.does_directory_exist.return_value=True
        self.assertEqual(self.u_run(req)["blocker"]["code"],"destination_exists")
        self.assertFalse(self.importer.called)

    def test_unreal_readonly_bundle_identity(self):
        exp=self.b_run(self.source("export_selected"))
        r={"protocol_version":1,"request_id":"check","operation":"inspect_bundle",
           "manifest_path":str(self.destination/"manifest.json")}
        got=self.u_run(r)
        self.assertEqual(got["state"],"bundle_validated")
        self.assertEqual(got["bundle_digest"],exp["bundle_digest"])
        self.assertFalse(self.importer.called)

    def test_unapproved_source_dependencies_are_blocked_before_inspection(self):
        mat=N(name="Mat",library=None)
        self.selected.material_slots=[N(material=mat)]
        outside=self.root/"outside.png";outside.write_bytes(b"do not read")
        im=N(filepath=str(outside),source="FILE",packed_file=None,library=None)
        self.image_refs.return_value=[(N(),im)]
        got=self.b_run(self.source())
        self.assertEqual(got["stage"],"dependency_scope")
        self.assertEqual(got["state"],"blocked"); self.assertFalse(self.inspect.called)
        self.assertNotIn(str(outside),json.dumps(got))
        im.filepath=r"\\server\share\private.png"
        self.assertEqual(self.b_run(self.source())["state"],"blocked")
        im.filepath=str(self.allowed/"not_yet_here.png")
        self.assertEqual(self.b_run(self.source())["state"],"inspected") # inspector owns missing-file diagnosis
        self.bpy.data.libraries=[N()]
        self.assertEqual(self.b_run(self.source())["blocker"]["code"],"linked_libraries_unapproved")

    def test_packed_source_outside_path_not_read(self):
        mat=N(name="Mat",library=None);self.selected.material_slots=[N(material=mat)]
        self.image_refs.return_value=[(N(),N(filepath=str(self.root/"outside.png"),source="FILE",packed_file=N(),library=None))]
        self.assertEqual(self.b_run(self.source())["state"],"inspected")

    def test_path_scope_rejects_redirected_symlink_when_supported(self):
        outside=self.root/"outside.blend";outside.write_bytes(b"private")
        alias=self.allowed/"alias.blend"
        try:alias.symlink_to(outside)
        except OSError:self.skipTest("Symlink privilege unavailable")
        self.bpy.data.filepath=str(alias)
        got=self.b_run(self.source(blend_path=str(alias)))
        self.assertEqual(got["blocker"]["code"],"redirected_path_unapproved")
        self.assertFalse(self.inspect.called)

    def test_raw_host_exception_never_sent_to_agent(self):
        self.inspect.side_effect=RuntimeError("Failed C:\\private\\source.blend")
        got=self.b_run(self.source())
        self.assertEqual(got["state"],"failed")
        self.assertNotIn("private",json.dumps(got))

    def test_wire_rejects_scripts_roots_and_missing_identity(self):
        for request in (self.source(allowed_roots=[str(self.root)]),self.source(script="print(1)"),
                        self.source("export_selected",options={"strict":False}),
                        self.source("export_selected",options={"bake_resolution":64}),
                        {"protocol_version":1,"request_id":"u","operation":"import_bundle","manifest_path":"x","destination":"/Game/New"}):
            with self.assertRaises(protocol.Blocked):protocol.validate_request(request)

if __name__=="__main__":unittest.main()
