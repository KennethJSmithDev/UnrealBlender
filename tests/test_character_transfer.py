"""Offline character extension source guards and native FBX call orchestration."""
from __future__ import annotations
import copy
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch
from test_export_bundle import addon
from test_export_graph import scene as shader_scene
from test_bridge_contract import contract
from test_bue_addon import character_transfer as motion

IDENTITY=[[1.,0.,0.,0.],[0.,1.,0.,0.],[0.,0.,1.,0.],[0.,0.,0.,1.]]


class CharacterSource:
    def __init__(self):
        self.scene=N(unit_settings=N(system="METRIC",scale_length=.01),
                     render=N(fps=24,fps_base=1.),
                     frame_start=3,frame_end=30,frame_current=14,frame_subframe=.25)
        self.frames=[]
        def set_frame(frame,subframe=0.):
            self.frames.append((frame,subframe))
            self.scene.frame_current=frame;self.scene.frame_subframe=subframe
        self.scene.frame_set=set_frame
        self.bones=[N(name="Root"),N(name="Upper")]
        self.curve=N(data_path='pose.bones["Upper"].rotation_euler',keyframe_points=[1,13,25],mute=False,modifiers=[])
        self.action=N(name="UpperWave",frame_range=(1.,25.),fcurves=[self.curve])
        self.anim=N(action=self.action,nla_tracks=[],drivers=[],action_blend_type="REPLACE",action_influence=1.)
        self.rig=N(name="MotionRig",type="ARMATURE",data=N(bones=self.bones),
                   animation_data=self.anim,parent=None,constraints=[],pose=N(bones=[N(constraints=[])]),
                   matrix_world=copy.deepcopy(IDENTITY))
        self.basis=N(name="Basis",data=list(range(6)))
        self.morph=N(name="RaiseTip",data=list(range(6)),relative_key=self.basis,mute=False,value=0.,vertex_group="")
        self.keys=N(use_relative=True,key_blocks=[self.basis,self.morph],animation_data=None)
        mat,_,_=shader_scene()
        self.mesh=N(name="MotionVest",type="MESH",find_armature=lambda:self.rig,parent=self.rig,
            constraints=[],animation_data=None,matrix_world=copy.deepcopy(IDENTITY),
            material_slots=[N(material=mat)],data=N(shape_keys=self.keys,uv_layers=[N(name="UVMap",active_render=True)]))
        self.mesh.matrix_world[0][3]=1.5
        self.context=N(scene=self.scene,mode="OBJECT",selected_objects=[self.mesh,self.rig])
    def character(self,animation=True,morphs=True):
        return motion.character_record(self.scene,[self.mesh],[self.rig],animation,morphs)


class CharacterSourceTests(unittest.TestCase):
    def setUp(self):self.f=CharacterSource()
    def test_exact_animation_and_morph_metadata(self):
        f=self.f;got=f.character()
        self.assertEqual(got,{"armature":"MotionRig","mesh":"MotionVest","bones":["Root","Upper"],
                             "morph_targets":["RaiseTip"],"animation":{"source_action":"UpperWave","frame_start":1,"frame_end":25,
                                                                     "fps":24.,"expected_duration_seconds":1.}})
        self.assertEqual(f.character(animation=False)["animation"],None)
        self.assertEqual(f.character(morphs=False)["morph_targets"],[])
    def test_layered_action_keeps_active_slot_and_rejects_ambiguity(self):
        f=self.f;slot=N(name="Active");f.anim.action_slot=slot
        strip=N(type="KEYFRAME",channelbag=lambda s:N(fcurves=[f.curve]))
        f.action.is_action_layered=True;f.action.slots=[slot];f.action.layers=[N(strips=[strip])]
        self.assertEqual(f.character()["animation"]["source_action"],"UpperWave")
        f.action.slots.append(N(name="Other"))
        with self.assertRaises(ValueError):f.character()
        f.action.slots=[slot];f.action.layers[0].strips=[strip,strip]
        with self.assertRaises(ValueError):f.character()
        f.action.layers[0].strips=[strip];f.anim.action_slot=N(name="Different")
        with self.assertRaises(ValueError):f.character()
    def test_animation_rejects_nonbone_driven_nla_and_constraints(self):
        f=self.f
        faults=[(f.curve,"data_path","location"),(f.curve,"data_path",'pose.bones["Missing"].scale'),
                (f.curve,"mute",True),(f.curve,"modifiers",[object()]),(f.curve,"keyframe_points",[]),
                (f.anim,"nla_tracks",[N(strips=[object()])]),(f.anim,"drivers",[object()]),
                (f.anim,"action_blend_type","ADD"),(f.anim,"action_influence",.4),(f.anim,"action_influence",float("nan")),
                (f.rig,"constraints",[object()]),(f.rig,"parent",N(name="Parent")),
                (f.mesh,"animation_data",N(action=object())),(f.keys,"animation_data",N(drivers=[object()])),
                (f.mesh,"constraints",[object()])]
        for obj,field,bad in faults:
            with self.subTest(field=field,bad=bad):
                old=getattr(obj,field);setattr(obj,field,bad)
                with self.assertRaises(ValueError):f.character()
                setattr(obj,field,old)
        with self.assertRaises(ValueError):
            motion.character_record(f.scene,[f.mesh,f.mesh],[f.rig],True,True)
    def test_animation_range_and_rate_are_integral_finite_and_bounded(self):
        f=self.f
        for bad in ((-1,25),(1,1),(1.1,25),(1,10001),(1,float("inf")),(float("nan"),25)):
            with self.subTest(bad=bad):
                f.action.frame_range=bad
                with self.assertRaises(ValueError):f.character()
        f.action.frame_range=(1.,25.)
        for fps in (0,241,29.97,float("nan")):
            with self.subTest(fps=fps):
                f.scene.render.fps=fps
                with self.assertRaises(ValueError):f.character()
        f.scene.render.fps=24;f.scene.render.fps_base=0
        with self.assertRaises(ValueError):f.character()
    def test_shape_targets_neutral_basis_relative_unmasked_and_unanimated(self):
        f=self.f
        for obj,field,bad in [(f.keys,"use_relative",False),(f.keys,"key_blocks",[f.basis]),
                            (f.morph,"relative_key",f.morph),(f.morph,"mute",True),(f.morph,"value",.2),(f.morph,"value",float("nan")),
                            (f.morph,"vertex_group","subset"),(f.morph,"data",[1,2,3]),
                            (f.keys,"animation_data",N(action=object())),(f.morph,"name","A bad/native name")]:
            with self.subTest(field=field):
                old=getattr(obj,field);setattr(obj,field,bad)
                with self.assertRaises(ValueError):f.character()
                setattr(obj,field,old)
        f.bones.append(N(name="upper"))
        with self.assertRaises(ValueError):f.character()
    def test_multiple_neutral_basis_relative_morphs_are_declared(self):
        f=self.f
        f.keys.key_blocks.append(N(name="SpreadTip",data=list(range(6)),relative_key=f.basis,
                                    mute=False,value=0.,vertex_group=""))
        self.assertEqual(f.character()["morph_targets"],["RaiseTip","SpreadTip"])
    def test_bounded_constraint_dependency_graph_rejects_external_and_cycles(self):
        root=N(name="Root",parent=None,constraints=[])
        arm=N(name="Upper",parent=root,constraints=[])
        fore=N(name="Fore",parent=arm,constraints=[])
        target=N(name="Target",parent=root,constraints=[])
        rig=N(pose=N(bones=[root,arm,fore,target]))
        # Blender RNA objects compare by stable identity; mock rig equality is
        # also safe here because every admitted target is the same object.
        c=N(type="IK",target=rig,subtarget="Target",chain_count=2,pole_target=None,
            mute=False,is_valid=True,influence=1.,space_object=None)
        fore.constraints=[c]
        motion._constraint_dependencies(rig)
        for field,bad,match in [
            ("target",N(name="External"),"same-armature"),
            ("subtarget","Fore","Cyclic"),
            ("chain_count",0,"explicit bounded"),
            ("chain_count",4,"exceeds source"),
            ("pole_target",N(name="ExternalPole"),"same-armature"),
            ("mute",True,"invalid"),
            ("is_valid",False,"invalid"),
            ("owner_space","CUSTOM","invalid"),
            ("type","SHRINKWRAP","Unsupported")]:
            with self.subTest(field=field,bad=bad):
                existed=hasattr(c,field);old=getattr(c,field,None)
                setattr(c,field,bad)
                with self.assertRaisesRegex(ValueError,match):motion._constraint_dependencies(rig)
                if existed:setattr(c,field,old)
                else:delattr(c,field)
        c.type="COPY_ROTATION";c.subtarget="Target"
        motion._constraint_dependencies(rig)
    def test_evaluated_branch_declares_only_sampled_changing_bones(self):
        f=self.f
        f.rig.pose.bones=[N(name="Root",constraints=[N(type="COPY_ROTATION")])]
        with patch.object(motion,"_constraint_dependencies") as dependencies, patch.object(motion,"_evaluated_mesh_domain") as domain, patch.object(motion,"_sample_evaluated_motion",return_value=["Upper"]) as sample:
            rec=f.character()
            self.assertEqual(rec["animation"]["evaluation"],
                {"mode":"sampled_same_armature_constraints","changing_bones":["Upper"]})
            dependencies.assert_called_once_with(f.rig)
            domain.assert_called_once_with(f.mesh,f.rig)
            sample.assert_called_once_with(f.scene,f.mesh,f.rig,1,25)
            with self.assertRaisesRegex(ValueError,"Constraint sampling required"):
                motion.character_record(f.scene,[f.mesh],[f.rig],True,True,sample_constraints=False)
            self.assertEqual(sample.call_count,1)
            f.action.frame_range=(1.,602.)
            with self.assertRaisesRegex(ValueError,"bounded"):f.character()
    def test_evaluated_skin_guards_linear_weights_and_modifier_domain(self):
        root=N(name="Root",use_deform=True,bbone_segments=1)
        control=N(name="Target",use_deform=False,bbone_segments=1)
        rig=N(data=N(bones=[root,control],pose_position="POSE",animation_data=None))
        skin=N(type="ARMATURE",object=rig,show_viewport=True,show_render=True,
               use_vertex_groups=True,use_bone_envelopes=False,
               use_deform_preserve_volume=False,use_multi_modifier=False,vertex_group="")
        v=N(groups=[N(group=0,weight=1.)])
        shape=N(name="LiftTip",value=0.)
        mesh=N(parent=rig,modifiers=[skin],vertex_groups=[N(index=0,name="Root"),N(index=1,name="Target")],
               data=N(animation_data=None,vertices=[v],shape_keys=N(key_blocks=[N(name="Basis"),shape])))
        motion._evaluated_mesh_domain(mesh,rig)
        for obj,field,bad in [
            (skin,"use_deform_preserve_volume",True),(skin,"use_bone_envelopes",True),
            (skin,"show_render",False),(skin,"vertex_group","Masked"),
            (root,"bbone_segments",2),(rig.data,"pose_position","REST"),
            (v.groups[0],"weight",.8),(v.groups[0],"weight",float("nan")),
            (v.groups[0],"group",1),(shape,"value",.2),(mesh,"parent",N(name="External"))]:
            with self.subTest(field=field,bad=bad):
                old=getattr(obj,field);setattr(obj,field,bad)
                with self.assertRaises(ValueError):motion._evaluated_mesh_domain(mesh,rig)
                setattr(obj,field,old)
    def test_scene_metadata_source_space_parent_matrix_and_units(self):
        f=self.f;s=motion.scene_record(f.scene,[f.mesh,f.rig,N(type="LIGHT",name="Ignored")])
        self.assertEqual(s["unit_system"],"METRIC");self.assertEqual(s["scale_length"],.01)
        self.assertEqual(s["fps"],24.)
        self.assertEqual([row["name"] for row in s["objects"]],["MotionRig","MotionVest"])
        mesh=s["objects"][1];self.assertEqual(mesh["parent"],"MotionRig")
        self.assertEqual(mesh["matrix_world"],[v for row in f.mesh.matrix_world for v in row])
        f.mesh.matrix_world[0][0]=float("nan")
        with self.assertRaises(ValueError):motion.scene_record(f.scene,[f.mesh,f.rig])


class CharacterExportCallTests(unittest.TestCase):
    def setUp(self):
        self.f=CharacterSource()
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.calls=[]
        def fake_fbx(**kw):
            self.calls.append((dict(kw),self.f.scene.frame_start,self.f.scene.frame_end))
            Path(kw["filepath"]).write_bytes(b"; FBX orchestration spy")
            return {"FINISHED"}
        self.fake=N(app=N(version=(5,3,1)),ops=N(export_scene=N(fbx=fake_fbx)))
    def export(self,**opts):
        with patch.dict(sys.modules,{"bpy":self.fake}):
            return addon.export_bundle(self.f.context,self.root/"Motion.uebridge",**opts)
    def test_optin_metadata_native_sampling_and_source_time_restore(self):
        f=self.f;got=self.export(export_animation=True,export_morphs=True,scene_metadata=True)
        self.assertEqual(got["character"],f.character())
        self.assertEqual(got["scene"],motion.scene_record(f.scene,f.context.selected_objects))
        kwargs,start,end=self.calls[0]
        self.assertEqual((start,end),(1,25))
        self.assertTrue(kwargs["bake_anim"])
        self.assertFalse(kwargs["bake_anim_use_nla_strips"])
        self.assertFalse(kwargs["bake_anim_use_all_actions"])
        self.assertEqual(kwargs["bake_anim_step"],1.)
        self.assertEqual(kwargs["bake_anim_simplify_factor"],0.)
        self.assertFalse(kwargs["use_mesh_modifiers"])
        self.assertEqual((f.scene.frame_start,f.scene.frame_end,f.scene.frame_current,f.scene.frame_subframe),(3,30,14,.25))
        self.assertEqual(contract.prepare_bundle(self.root/"Motion.uebridge"/"manifest.json")["manifest"],got)
    def test_legacy_default_no_character_scene_or_motion_flag(self):
        got=self.export()
        self.assertNotIn("character",got);self.assertNotIn("scene",got)
        self.assertFalse(self.calls[0][0]["bake_anim"])
    def test_rejected_source_and_fbx_error_never_publish_and_restore_timeline(self):
        f=self.f;f.anim.nla_tracks=[N(strips=[object()])]
        with self.assertRaises(ValueError):self.export(export_animation=True)
        self.assertEqual(self.calls,[]);self.assertEqual(list(self.root.iterdir()),[])
        f.anim.nla_tracks=[]
        def fail(**kw):raise RuntimeError("FBX writer failed")
        self.fake.ops.export_scene.fbx=fail
        with self.assertRaisesRegex(RuntimeError,"writer failed"):self.export(export_animation=True)
        self.assertEqual((f.scene.frame_start,f.scene.frame_end,f.scene.frame_current,f.scene.frame_subframe),(3,30,14,.25))
        self.assertEqual(list(self.root.iterdir()),[])


if __name__=="__main__":unittest.main()
