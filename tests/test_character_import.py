"""Offline native FBX character import configuration and nonmutating asset readback."""
from __future__ import annotations
from types import SimpleNamespace as N
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from test_import_adapter import UObject, SkeletalMesh, StaticMesh, fbx_ui
import test_import_adapter as adapter
from test_bridge_contract import manifest
import bridge_character as character
import blender_ue_bridge as bridge


class Clip(UObject):
    def get_play_length(self):return self.props["duration"]
    def get_name(self):return self.path.rsplit("/",1)[-1].split(".")[0]


def char_spec():
    return {"armature":"MotionRig","mesh":"MotionVest","bones":["Root","Upper"],
        "morph_targets":["RaiseTip"],"animation":{"source_action":"UpperWave","frame_start":1,"frame_end":25,
             "fps":24.,"expected_duration_seconds":1.}}


def info(**props):
    obj=UObject();obj.props.update(props);return obj


class NativeCharacterReadbackTests(unittest.TestCase):
    def setUp(self):
        self.spec=char_spec()
        self.out="/Game/Bridge/B_123/Geometry"
        self.skel=UObject(self.out+"/Rig.Rig")
        self.mesh=SkeletalMesh(self.out+"/Vest.Vest")
        self.mesh.props["skeleton"]=self.skel
        self.clip=Clip(self.out+"/MotionRig_Anim.MotionRig_Anim")
        self.clip.props.update(skeleton=self.skel,duration=1.)
        self.bone_info=[info(name="Root",parent_name="None"),info(name="Upper",parent_name="Root")]
        self.morph_info=[info(name="RaiseTip",lod_indices=[0])]
        self.frames=24;self.keys=25;self.tracks=["Root","Upper"]
        self.editor=N(list_bones=lambda mesh:self.bone_info,list_morph_targets=lambda mesh:self.morph_info)
        self.u=N(SkeletalMesh=SkeletalMesh,AnimSequence=Clip,SkeletalMeshEditorSubsystem=object,
                 get_editor_subsystem=lambda cls:self.editor,
                 AnimationLibrary=N(get_num_frames=lambda clip:self.frames,get_num_keys=lambda clip:self.keys,
                                    get_animation_track_names=lambda clip:self.tracks))
    def check(self,geo=None):
        return character.read_character(self.u,[self.mesh],[self.mesh,self.skel,self.clip] if geo is None else geo,self.spec)

    def test_exact_native_readback_keeps_distinct_source_and_sequence_names(self):
        got=self.check()
        self.assertEqual(got["source"],self.spec)
        self.assertEqual(got["mesh"],self.mesh.path);self.assertEqual(got["skeleton"],self.skel.path)
        self.assertEqual(got["bones"],["Root","Upper"])
        self.assertEqual(got["morph_targets"],{"RaiseTip":[0]})
        actual=got["animation"];self.assertEqual(actual["source_action"],"UpperWave")
        self.assertEqual(actual["name"],"MotionRig_Anim")
        self.assertEqual(actual["path"],self.clip.path)
        self.assertEqual((actual["duration_seconds"],actual["sampled_frames"],actual["sampled_keys"],actual["sampled_fps"]),(1.,24,25,24.))
        self.assertEqual(got,self.check())

    def test_optional_synthetic_root_only_if_exact_armature_and_root(self):
        self.bone_info.insert(0,info(name="MotionRig",parent_name="None"))
        self.bone_info[1].props["parent_name"]="MotionRig"
        self.assertEqual(self.check()["bones"],["MotionRig","Root","Upper"])
        self.bone_info[0].props["parent_name"]="Upper"
        with self.assertRaisesRegex(RuntimeError,"Unexpected native bones"):self.check()
        self.bone_info[0].props.update(name="WrongRoot",parent_name="None")
        with self.assertRaises(RuntimeError):self.check()
        self.bone_info=[info(name="Root",parent_name="None")]
        with self.assertRaisesRegex(RuntimeError,"bone identity mismatch"):self.check()

    def test_missing_or_duplicate_mesh_and_skeleton_fail(self):
        for meshes in ([],[self.mesh,self.mesh],[StaticMesh()]):
            with self.subTest(meshes=meshes),self.assertRaises(RuntimeError):
                character.read_character(self.u,meshes,[],self.spec)
        self.mesh.props["skeleton"]=None
        with self.assertRaisesRegex(RuntimeError,"skeleton missing"):self.check()
        self.mesh.props["skeleton"]=self.skel
        self.bone_info.append(info(name="Upper",parent_name="Root"))
        with self.assertRaisesRegex(RuntimeError,"bone identity mismatch"):self.check()

    def test_morph_identity_and_base_lod_required(self):
        self.morph_info[0].props["lod_indices"]=[1]
        with self.assertRaisesRegex(RuntimeError,"base LOD"):self.check()
        self.morph_info[0].props["lod_indices"]=[0]
        self.morph_info[0].props["name"]="OtherTarget"
        with self.assertRaisesRegex(RuntimeError,"morph target identity mismatch"):self.check()
        self.morph_info=[]
        with self.assertRaisesRegex(RuntimeError,"morph target identity mismatch"):self.check()
        self.morph_info=[info(name="RaiseTip",lod_indices=[0]),info(name="RaiseTip",lod_indices=[0])]
        with self.assertRaises(RuntimeError):self.check()

    def test_animation_count_skeleton_duration_keys_and_tracks_fail_closed(self):
        for geo in ([self.mesh,self.skel],[self.mesh,self.skel,self.clip,Clip()]):
            with self.assertRaisesRegex(RuntimeError,"sequence count"):self.check(geo)
        self.clip.props["skeleton"]=UObject("/Game/User/OtherRig.OtherRig")
        with self.assertRaisesRegex(RuntimeError,"different skeleton"):self.check()
        self.clip.props["skeleton"]=self.skel
        for duration in (0.,2.,float("nan")):
            self.clip.props["duration"]=duration
            with self.assertRaisesRegex(RuntimeError,"duration"):self.check()
        self.clip.props["duration"]=1.
        self.keys=24
        with self.assertRaisesRegex(RuntimeError,"frame/key count"):self.check()
        self.keys=25
        for tracks in ([],["Root","Root"],["OtherBone"],["Root","OtherBone"]):
            self.tracks=tracks
            with self.assertRaisesRegex(RuntimeError,"tracks"):self.check()

    def test_observed_unreal_fname_case_preserves_raw_and_canonical_tracks(self):
        self.bone_info.insert(0,info(name="MotionRig",parent_name="None"))
        self.bone_info[1].props["parent_name"]="MotionRig"
        self.tracks=["motionrig","root","upper"]
        got=self.check()["animation"]
        self.assertEqual(got["tracks"],["MotionRig","Root","Upper"])
        self.assertEqual(got["raw_track_names"],self.tracks)
        self.assertEqual(got["library_raw_track_names"],self.tracks)
        self.assertEqual(got["track_readback_api"],"animation_library")
        for bad in (["root","Root"],["UPPER","upper"],["motionrig"],["root","missing"],[" root"]):
            self.tracks=bad
            with self.subTest(bad=bad),self.assertRaises(RuntimeError):self.check()
        self.tracks=["root","upper"]
        self.bone_info.append(info(name="root",parent_name="MotionRig"))
        with self.assertRaises(RuntimeError):self.check()

    def test_native_model_fallback_only_when_library_has_no_tracks(self):
        self.clip.props["data_model_interface"]=N(get_bone_track_names=lambda:["root","upper"])
        self.assertEqual(self.check()["animation"]["track_readback_api"],"animation_library")
        self.tracks=[]
        got=self.check()["animation"]
        self.assertEqual(got["track_readback_api"],"native_animation_data_model")
        self.assertEqual(got["tracks"],["Root","Upper"])
        self.assertEqual(got["raw_track_names"],["root","upper"])
        self.assertEqual(got["library_raw_track_names"],[])
        # A contradictory nonempty result cannot be repaired by guessing.
        self.tracks=["Other"]
        with self.assertRaisesRegex(RuntimeError,"raw return"):self.check()
        self.tracks=[]
        self.clip.props["data_model_interface"]=N(get_bone_track_names=lambda:["Missing"])
        with self.assertRaisesRegex(RuntimeError,"model_tracks"):self.check()
        self.clip.props["data_model_interface"]=None
        with self.assertRaisesRegex(RuntimeError,"model interface unavailable"):self.check()

    def test_morph_only_has_no_animation_and_animation_only_no_morphs(self):
        self.spec["animation"]=None
        self.assertIsNone(self.check([self.mesh,self.skel])["animation"])
        with self.assertRaisesRegex(RuntimeError,"sequence count"):self.check()
        self.spec=char_spec();self.spec["morph_targets"]=[]
        self.morph_info=[]
        self.assertEqual(self.check()["morph_targets"],{})
    def test_evaluated_motion_requires_each_changing_track(self):
        self.spec["animation"]["evaluation"]={
            "mode":"sampled_same_armature_constraints","changing_bones":["Upper"]}
        actual=self.check()["animation"]["evaluation"]
        self.assertTrue(actual["changing_tracks_present"])
        self.assertEqual(actual["source"],self.spec["animation"]["evaluation"])
        self.tracks=["Root"]
        with self.assertRaisesRegex(RuntimeError,"changing evaluated bone track"):self.check()
        self.spec["animation"]["evaluation"]["changing_bones"]=["Unknown"]
        with self.assertRaisesRegex(RuntimeError,"Invalid evaluated"):self.check()


class NativeCharacterFlagsTests(unittest.TestCase):
    def setUp(self):
        self.opt=UObject();self.skel_data=UObject();self.anim_data=UObject()
        self.opt.props.update(skeletal_mesh_import_data=self.skel_data,anim_sequence_import_data=self.anim_data)
        self.u=N(FBXAnimationLengthImportType=N(FBXALIT_EXPORTED_TIME="exported"))
    def test_legacy_static_and_skeletal_disable_animation_and_morph_import(self):
        character.configure_fbx(self.u,self.opt,"static",None)
        self.assertFalse(self.opt.props["import_animations"])
        self.assertEqual(self.skel_data.props,{})
        character.configure_fbx(self.u,self.opt,"skeletal",None)
        self.assertFalse(self.skel_data.props["import_morph_targets"])
        self.assertEqual(self.anim_data.props,{})
    def test_optin_named_morph_and_animation_native_flags_are_explicit(self):
        spec=char_spec();character.configure_fbx(self.u,self.opt,"skeletal",spec)
        self.assertTrue(self.opt.props["import_animations"])
        self.assertTrue(self.skel_data.props["import_morph_targets"])
        self.assertEqual(self.anim_data.props,{"animation_length":"exported","use_default_sample_rate":False,
                                               "custom_sample_rate":24,"import_bone_tracks":True})
        spec["morph_targets"]=[];character.configure_fbx(self.u,self.opt,"skeletal",spec)
        self.assertFalse(self.skel_data.props["import_morph_targets"])
        spec["animation"]=None;character.configure_fbx(self.u,self.opt,"skeletal",spec)
        self.assertFalse(self.opt.props["import_animations"])


class CharacterImportOrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.adapter=adapter.AdapterTests();self.adapter.setUp()
        self.u=self.adapter.u;self.lib=self.adapter.lib
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.path=self.root/"manifest.json"
        (self.root/"scene.fbx").write_bytes(b"; fake native import")
        self.doc=manifest();self.doc["mesh_type"]="skeletal"
        self.doc["character"]=char_spec()
        matrix=[1.,0.,0.,1.5,0.,1.,0.,2.,0.,0.,1.,3.,0.,0.,0.,1.]
        self.doc["scene"]={"unit_system":"METRIC","scale_length":1.,"fps":24.,
            "objects":[{"name":"MotionRig","type":"ARMATURE","parent":None,"matrix_world":matrix},
                       {"name":"MotionVest","type":"MESH","parent":"MotionRig","matrix_world":matrix}]}
        self.path.write_text(json.dumps(self.doc),encoding="utf8")
        self.u.Paths=N(convert_relative_path_to_full=lambda x:x,project_saved_dir=lambda:str(self.root/"Saved"))
        self.u.AssetToolsHelpers=N(get_asset_tools=lambda:self.adapter.tools)
        self.u.FbxImportUI=fbx_ui
        self.u.FBXImportType=N(FBXIT_STATIC_MESH="static",FBXIT_SKELETAL_MESH="skeletal")
        self.u.FBXAnimationLengthImportType=N(FBXALIT_EXPORTED_TIME="exported")
        self.u.log=self.u.log_warning=self.u.log_error=lambda _:None
        self.readback=NativeCharacterReadbackTests();self.readback.setUp()
        for k in ("AnimSequence","get_editor_subsystem","SkeletalMeshEditorSubsystem","AnimationLibrary"):
            setattr(self.u,k,getattr(self.readback.u,k))
        self.actual_clip=None;self.native_calls=0
    def native_import(self,u,tools,source,out,options=None):
        self.native_calls+=1
        self.native_flags=dict(options.props)
        mesh=SkeletalMesh(out+"/Vest.Vest");self.actual_mesh=mesh
        skel=UObject(out+"/Rig.Rig")
        mesh.props["skeleton"]=skel
        row=UObject();row.props.update(imported_material_slot_name="Jacket",material_slot_name="Jacket",material_interface=None)
        mesh.props["materials"]=[row]
        clip=Clip(out+"/MotionRig_Anim.MotionRig_Anim");self.actual_clip=clip
        clip.props.update(skeleton=skel,duration=1.)
        self.lib.assets.update({mesh.path:mesh,skel.path:skel,clip.path:clip})
        return [mesh]  # Registry recovery must include skeleton and sequence.
    def test_character_receipt_captures_source_geometry_and_repeat_is_read_only(self):
        with patch.dict(sys.modules,{"unreal":self.u}),patch.object(bridge,"_native_import",side_effect=self.native_import):
            got=bridge.import_bundle(self.path)
            self.assertEqual(got["character"]["source"],self.doc["character"])
            self.assertEqual(got["scene_source"],self.doc["scene"])
            self.assertEqual(got["character"]["animation"]["path"],self.actual_clip.path)
            self.assertTrue(got["skeletal_material_usage"])
            self.assertTrue(self.native_flags["import_animations"])
            self.assertTrue(self.native_flags["skeletal_mesh_import_data"].props["import_morph_targets"])
            saves=list(self.lib.saves)
            second=bridge.import_bundle(self.path)
            self.assertEqual(second["state"],"already_imported")
            self.assertEqual(second["character"],got["character"])
            self.assertEqual(self.native_calls,1)
            self.assertEqual(self.lib.saves,saves)
            receipt=Path(got["receipt"])
            original=receipt.read_bytes()
            altered=json.loads(original);altered["scene_source"]["scale_length"]=2.
            receipt.write_text(json.dumps(altered),encoding="utf8")
            with self.assertRaisesRegex(RuntimeError,"Source scene metadata changed"):
                bridge.import_bundle(self.path)
            receipt.write_bytes(original)
            self.actual_clip.props["duration"]=2.
            with self.assertRaisesRegex(RuntimeError,"duration"):bridge.import_bundle(self.path)
            self.assertEqual(self.native_calls,1)
            self.assertEqual(self.lib.saves,saves)
    def test_static_scene_metadata_only_never_requires_world_or_actor_api(self):
        self.doc["mesh_type"]="static";del self.doc["character"]
        self.doc["scene"]["objects"]=[{"name":"Stage","type":"MESH","parent":None,
                                       "matrix_world":self.doc["scene"]["objects"][0]["matrix_world"]}]
        self.path.write_text(json.dumps(self.doc),encoding="utf8")
        def one_static(u,tools,source,out,options=None):
            mesh=StaticMesh(out+"/Stage.Stage")
            row=UObject();row.props.update(imported_material_slot_name="Jacket",material_slot_name="Jacket",material_interface=None)
            mesh.props["static_materials"]=[row]
            self.lib.assets[mesh.path]=mesh
            self.assertFalse(options.props["import_animations"])
            return [mesh]
        with patch.dict(sys.modules,{"unreal":self.u}),patch.object(bridge,"_native_import",side_effect=one_static):
            receipt=bridge.import_bundle(self.path)
        self.assertEqual(receipt["scene_source"],self.doc["scene"])
        self.assertNotIn("character",receipt)
        self.assertFalse(receipt["skeletal_material_usage"])
    def test_missing_requested_morph_prevents_material_edits_and_complete_receipt(self):
        self.readback.morph_info=[]
        with patch.dict(sys.modules,{"unreal":self.u}),patch.object(bridge,"_native_import",side_effect=self.native_import),            patch.object(bridge,"_build_material",side_effect=AssertionError("material mutation before declared character admission")):
            with self.assertRaisesRegex(RuntimeError,"morph target identity mismatch"):
                bridge.import_bundle(self.path)
        self.assertEqual(self.native_calls,1)
        self.assertEqual(self.lib.saves,[])
        self.assertEqual(list((self.root/"Saved").rglob("*.json")),[])
if __name__=="__main__":unittest.main()
