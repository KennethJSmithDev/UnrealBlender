"""Packaging and offline FBX-orchestration tests; no engine modules required."""
from __future__ import annotations
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch
from test_bridge_contract import ROOT, contract, rgba_png
from test_export_graph import image, scene, s

package=ROOT/"blender_addon"/"blender_ue_bridge"
spec=importlib.util.spec_from_file_location("test_bue_addon",package/"__init__.py",submodule_search_locations=[str(package)])
addon=importlib.util.module_from_spec(spec);sys.modules[spec.name]=addon;spec.loader.exec_module(addon)


class BundleExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.calls=[]
        self.mat,self.principled,self.output=scene()
        obj=N(name="Hero",type="MESH",find_armature=lambda:None,data=N(uv_layers=[N(name="UVMap",active_render=True)]),
              material_slots=[N(material=self.mat)])
        self.mesh=obj
        self.context=N(mode="OBJECT",selected_objects=[obj])
        self.bpy=N(app=N(version=(4,4,0)),path=N(abspath=lambda p,library=None:p),
                   ops=N(export_scene=N(fbx=self.fake_fbx)))
    def fake_fbx(self,**kw):
        self.calls.append(kw);Path(kw["filepath"]).write_bytes(b"; stub: only API-call/packaging tested");return {"FINISHED"}
    def export(self):
        with patch.dict(sys.modules,{"bpy":self.bpy}):
            return addon.export_bundle(self.context,self.root/"hero.uebridge",strict=True)
    def test_successful_packed_texture_bytes_relocated_and_hashed(self):
        tex,out=image()
        payload=rgba_png();tex.image.packed_file=N(data=payload)
        tex.image.is_dirty=False;tex.image.as_pointer=lambda:1234
        self.principled.inputs["Base Color"]=s(link=(tex,out))
        result=self.export();bundle=self.root/"hero.uebridge"
        self.assertEqual(result["mesh_type"],"static")
        descriptor=result["materials"][0]["textures"]["base_color"]
        uri="textures/"+hashlib.sha256(payload).hexdigest()+".png"
        self.assertEqual(descriptor["path"],uri)
        self.assertEqual((bundle/uri).read_bytes(),payload)
        check=contract.prepare_bundle(bundle/"manifest.json")
        self.assertEqual(check["manifest"],result)
        self.assertTrue(self.calls[0]["use_selection"])
        self.assertEqual(self.calls[0]["object_types"],{"MESH","ARMATURE"})
        self.assertFalse(self.calls[0]["embed_textures"])
        self.assertFalse(self.calls[0]["bake_anim"])
    def test_selected_single_armature_declares_skeletal(self):
        rig=N(name="Rig",type="ARMATURE")
        self.mesh.find_armature=lambda:rig
        self.context.selected_objects.append(rig)
        result=self.export()
        self.assertEqual(result["mesh_type"],"skeletal")
        check=contract.prepare_bundle(self.root/"hero.uebridge"/"manifest.json")
        self.assertEqual(check["manifest"]["mesh_type"],"skeletal")
        self.assertFalse(self.calls[0]["bake_anim"])
    def test_extraneous_armature_and_mixed_mesh_types_rejected(self):
        rig=N(name="Rig",type="ARMATURE")
        self.context.selected_objects.append(rig)
        with self.assertRaises(ValueError):self.export()
        self.mesh.find_armature=lambda:rig
        static=N(name="Other",type="MESH",find_armature=lambda:None)
        self.context.selected_objects.append(static)
        with self.assertRaises(ValueError):self.export()
        self.assertEqual(self.calls,[])
        self.assertFalse((self.root/"hero.uebridge").exists())
    def test_existing_artist_bundle_untouched(self):
        target=self.root/"hero.uebridge";target.mkdir();(target/"artist-note.txt").write_bytes(b"original")
        with self.assertRaises(FileExistsError):self.export()
        self.assertEqual((target/"artist-note.txt").read_bytes(),b"original")
        self.assertEqual(list(target.iterdir()),[target/"artist-note.txt"])
        self.assertEqual(self.calls,[])
    def test_unsupported_shader_leaves_no_export_folder(self):
        self.principled.inputs["Base Color"]=s(link=(N(type="TEX_NOISE"),"Color"))
        with self.assertRaises(ValueError):self.export()
        self.assertFalse((self.root/"hero.uebridge").exists())
        self.assertEqual(list(self.root.iterdir()),[])
        self.assertEqual(self.calls,[])
    def test_omitted_armature_rejected_before_fbx_call(self):
        self.mesh.find_armature=lambda:N(name="Rig",type="ARMATURE")
        with self.assertRaises(ValueError):self.export()
        self.assertEqual(self.calls,[])
    def test_grayscale_proof_uses_all_pixels(self):
        self.assertTrue(addon._prove_grayscale(N(size=(2,1),pixels=[.1,.1,.1,1,.2,.2,.2,.7])))
        self.assertFalse(addon._prove_grayscale(N(size=(2,1),pixels=[.1,.1,.1,1,.2,.3,.2,.7])))
        self.assertFalse(addon._prove_grayscale(N(size=(0,0),pixels=[])))


if __name__=="__main__":
    unittest.main()
