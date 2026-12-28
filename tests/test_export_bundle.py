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
    def export(self,**kwargs):
        with patch.dict(sys.modules,{"bpy":self.bpy}):
            return addon.export_bundle(self.context,self.root/"hero.uebridge",**kwargs)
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
    def test_failed_gray_candidate_is_not_published_and_reused_source_retained(self):
        # Scalar Color->R proof stages exact source bytes first. When that proof
        # fails, a non-strict export must not retain an orphan copy.
        tex,out=image("Non-Color")
        payload=rgba_png((10,20,30,255))
        tex.image.packed_file=N(data=payload)
        tex.image.is_dirty=False;tex.image.as_pointer=lambda:77
        tex.image.size=(1,1);tex.image.pixels=[.1,.2,.3,1.]
        self.principled.inputs["Roughness"]=s(link=(tex,out))
        first=self.export(strict=False)
        self.assertNotIn("roughness",first["materials"][0]["textures"])
        self.assertTrue(first["warnings"])
        base=self.root/"hero.uebridge"
        self.assertEqual(list((base/"textures").iterdir()),[])
        # If another role independently needs the same color image, it must
        # survive pruning despite the scalar proof not succeeding.
        self.principled.inputs["Base Color"]=s(link=(tex,out))
        with patch.dict(sys.modules,{"bpy":self.bpy}):
            second=addon.export_bundle(self.context,self.root/"second.uebridge",strict=False)
        desc=second["materials"][0]["textures"]
        self.assertEqual(set(desc),{"base_color"})
        asset=self.root/"second.uebridge"/desc["base_color"]["path"]
        self.assertEqual(asset.read_bytes(),payload)
        self.assertEqual(list(asset.parent.iterdir()),[asset])
        self.assertEqual(tex.image.packed_file.data,payload)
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
    def test_baked_bundle_publishes_hashed_clamped_texture(self):
        from test_bue_addon.bake_channels import ChannelBaker
        uv=N(type="TEX_COORD",inputs={})
        noise=N(type="TEX_NOISE",noise_dimensions="3D",inputs={"Vector":s(link=(uv,"UV"))})
        source=s(link=(noise,"Fac"))
        self.principled.inputs["Roughness"]=source
        self.mesh.data.uv_layers[0].data=[N(uv=(0,0)),N(uv=(1,1))]
        with patch.object(ChannelBaker,"_bake",return_value=[.4,.4,.4,1.]*(32*32)) as call:
            result=self.export(bake_procedural=True,bake_resolution=32)
            self.assertEqual(call.call_count,1)
        tex=result["materials"][0]["textures"]["roughness"]
        self.assertEqual(tex["channel"],"r")
        self.assertEqual(tex["color_space"],"Linear")
        self.assertEqual(tex["addressing"],"clamp")
        target=self.root/"hero.uebridge"
        data=(target/tex["path"]).read_bytes()
        self.assertEqual(Path(tex["path"]).name,hashlib.sha256(data).hexdigest()+".png")
        self.assertEqual(contract.prepare_bundle(target/"manifest.json")["manifest"],result)
        self.assertIs(self.principled.inputs["Roughness"],source)
        self.assertEqual(self.context.selected_objects,[self.mesh])
        self.assertEqual(len(self.calls),1)
    def test_bake_failure_or_uv_domain_error_publishes_no_bundle(self):
        from test_bue_addon.bake_channels import ChannelBaker
        uv=N(type="TEX_COORD",inputs={})
        noise=N(type="TEX_NOISE",noise_dimensions="3D",inputs={"Vector":s(link=(uv,"UV"))})
        self.principled.inputs["Roughness"]=s(link=(noise,"Fac"))
        self.mesh.data.uv_layers[0].data=[N(uv=(0,0)),N(uv=(1.1,1))]
        with patch.object(ChannelBaker,"_bake",side_effect=AssertionError("bake must not start")):
            with self.assertRaises(ValueError):self.export(bake_procedural=True,bake_resolution=32)
        self.mesh.data.uv_layers[0].data=[N(uv=(0,0)),N(uv=(1,1))]
        with patch.object(ChannelBaker,"_bake",return_value=[0.,0.,0.,0.]*(32*32)):
            with self.assertRaises(ValueError):self.export(bake_procedural=True,bake_resolution=32)
        self.assertEqual(list(self.root.iterdir()),[])
        self.assertEqual(self.calls,[])
    def test_explicit_surface_profile_and_invalid_target(self):
        self.principled.inputs["Alpha"]=s(.5)
        profile={"blend_mode":"masked","two_sided":True,"opacity_mask_clip":.4}
        result=self.export(surface_profiles={self.mat.name:profile})
        self.assertEqual(result["materials"][0]["surface_profile"],profile)
        self.assertEqual(contract.prepare_bundle(self.root/"hero.uebridge"/"manifest.json")["manifest"],result)
        with patch.dict(sys.modules,{"bpy":self.bpy}):
            with self.assertRaises(ValueError):
                addon.export_bundle(self.context,self.root/"bad.uebridge",surface_profiles={"unselected":profile})
            with self.assertRaises(ValueError):
                addon.export_bundle(self.context,self.root/"bad.uebridge",surface_profiles={self.mat.name:{"blend_mode":"opaque","two_sided":True}})
        self.assertFalse((self.root/"bad.uebridge").exists())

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
