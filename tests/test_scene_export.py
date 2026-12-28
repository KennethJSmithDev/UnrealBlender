"""Offline static scene bundle selection, spatial identity, and export guard tests."""
from __future__ import annotations
import copy
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch
from test_export_bundle import addon
from test_bridge_contract import contract
from test_export_graph import scene as shader_scene
from test_bue_addon import scene_export as se
from test_bue_addon import bridge_scene as bs

IDENTITY=[[1.,0.,0.,0.],[0.,1.,0.,0.],[0.,0.,1.,0.],[0.,0.,0.,1.]]


def matrix_at(x,y,z):
    mat=copy.deepcopy(IDENTITY)
    for i,v in enumerate((x,y,z)):mat[i][3]=v
    return mat


class SceneObjects:
    def __init__(self):
        self.scene=N(unit_settings=N(system="METRIC",scale_length=.01),render=N(fps=30,fps_base=1.))
        mat,_,_=shader_scene()
        self.mat=mat
        self.group=N(name="Parent",type="EMPTY",parent=None,data=None,matrix_local=matrix_at(1.,2.,3.),matrix_world=matrix_at(1.,2.,3.))
        self.shared=N(name="SharedMesh",vertices=[1,2,3],polygons=[0],uv_layers=[N(name="UVMap",active_render=True)])
        self.a=N(name="ChildA",type="MESH",parent=self.group,data=self.shared,material_slots=[N(material=mat)],
                 find_armature=lambda:None,matrix_local=matrix_at(.2,.3,.4),matrix_world=matrix_at(1.2,2.3,3.4))
        self.b=N(name="ChildB",type="MESH",parent=self.group,data=self.shared,material_slots=[N(material=mat)],
                 find_armature=lambda:None,matrix_local=matrix_at(2.,0.,0.),matrix_world=matrix_at(3.,2.,3.))
        self.objects=[self.group,self.b,self.a]
        self.context=N(mode="OBJECT",scene=self.scene,selected_objects=self.objects)
    def plan(self):
        return se.scene_preflight(self.scene,self.objects)


class ScenePreflightTests(unittest.TestCase):
    def setUp(self):self.f=SceneObjects()
    def test_parent_children_shared_geometry_identity_material_slots_and_transforms(self):
        f=self.f;result=f.plan();rows=result["scene"]["objects"]
        self.assertEqual([r["name"] for r in rows],["ChildA","ChildB","Parent"])
        self.assertEqual([r["parent"] for r in rows],["Parent","Parent",None])
        self.assertEqual([r["data_name"] for r in rows],["SharedMesh","SharedMesh",None])
        self.assertEqual([r["material_slots"] for r in rows],[["Jacket"],["Jacket"],[]])
        self.assertEqual(rows[0]["matrix_local"],[v for r in f.a.matrix_local for v in r])
        self.assertEqual(rows[0]["matrix_world"],[v for r in f.a.matrix_world for v in r])
        self.assertEqual(result["materials"],{"jacket":f.mat})
        self.assertEqual(result["uv_owners"],{"jacket":[("UVMap","UVMap"),("UVMap","UVMap")]})
        self.assertEqual(result["scene"]["scale_length"],.01)
        # Input selection order cannot change the manifest ordering.
        self.assertEqual(result,se.scene_preflight(f.scene,list(reversed(f.objects))))
    def test_incomplete_or_cyclic_parent_and_nonstatic_scene_reject(self):
        f=self.f;f.objects=[f.a,f.b]
        with self.assertRaisesRegex(ValueError,"complete parent hierarchy"):f.plan()
        f.objects=[f.group,f.a,f.b];f.group.parent=f.a
        with self.assertRaisesRegex(ValueError,"Cyclic"):f.plan()
        f.group.parent=None;f.a.type="ARMATURE"
        with self.assertRaises(ValueError):f.plan()
    def test_unsupported_hidden_constraints_instances_modifiers_armature_and_morph_reject(self):
        f=self.f
        for obj,field,bad in [(f.group,"instance_type","COLLECTION"),(f.group,"constraints",[1]),
                              (f.a,"hide_render",True),(f.a,"animation_data",N(action=object())),
                              (f.a,"modifiers",[1]),(f.a,"parent_type","BONE"),
                              (f.a.data,"animation_data",N(action=object())),
                              (f.a.data,"shape_keys",N(key_blocks=[1,2])),(f.a,"find_armature",lambda:object())]:
            with self.subTest(field=field):
                existed=hasattr(obj,field);old=getattr(obj,field,None);setattr(obj,field,bad)
                with self.assertRaises(ValueError):f.plan()
                if existed:setattr(obj,field,old)
                else:delattr(obj,field)
    def test_shared_mesh_data_name_collision_or_material_override_never_alias(self):
        f=self.f;f.b.data=copy.deepcopy(f.shared)
        with self.assertRaisesRegex(ValueError,"Shared mesh identity"):f.plan()
        f.b.data=f.shared
        other,_,_=shader_scene();other.name="OtherMaterial"
        f.b.material_slots=[N(material=other)]
        with self.assertRaisesRegex(ValueError,"Shared mesh identity"):f.plan()
        f.b.material_slots=[N(material=f.mat)];f.b.name="childa"
        with self.assertRaises(ValueError):f.plan()
    def test_affine_finite_positive_scale_and_no_shear(self):
        f=self.f;source=copy.deepcopy(f.a.matrix_world)
        f.a.matrix_world[0][0]=2.;f.a.matrix_world[1][1]=.5
        f.a.matrix_local[0][0]=2.;f.a.matrix_local[1][1]=.5
        f.plan()  # nonuniform but orthogonal positive scale allowed
        f.a.matrix_local=matrix_at(.2,.3,.4)
        with self.assertRaisesRegex(ValueError,"Local/world transform"):f.plan()
        for row,col,bad,pattern in [(0,0,0.,"Singular"),(0,0,-1.,"Reflected"),
                                    (0,1,.3,"Sheared"),(3,0,.05,"Non-affine"),(1,3,float("nan"),"Nonfinite")]:
            with self.subTest(bad=bad):
                f.a.matrix_world=copy.deepcopy(source);f.a.matrix_world[row][col]=bad
                with self.assertRaisesRegex(ValueError,pattern):f.plan()


class SceneExportCallTests(unittest.TestCase):
    def setUp(self):
        self.f=SceneObjects();tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.calls=[]
        def write(**kw):
            self.calls.append(kw);Path(kw["filepath"]).write_bytes(b"; FBX scene call spy");return {"FINISHED"}
        self.bpy=N(app=N(version=(5,3,1)),ops=N(export_scene=N(fbx=write)))
    def export(self,dest):
        with patch.dict(sys.modules,{"bpy":self.bpy}):
            return se.export_scene_bundle(self.f.context,dest)
    def test_native_scene_export_separate_kind_no_animation_or_modifier_bake(self):
        got=self.export(self.root/"Stage.uebridge")
        self.assertEqual(got["kind"],"scene_bundle");self.assertNotIn("character",got)
        self.assertEqual(got["scene"],self.f.plan()["scene"])
        self.assertEqual(len(got["materials"]),1);self.assertFalse(got["warnings"])
        self.assertEqual(self.calls[0]["object_types"],{"MESH","EMPTY"})
        self.assertFalse(self.calls[0]["bake_anim"]);self.assertFalse(self.calls[0]["use_mesh_modifiers"])
        self.assertFalse(self.calls[0]["embed_textures"])
        self.assertEqual((self.root/"Stage.uebridge"/"scene.fbx").read_bytes(),b"; FBX scene call spy")
        with self.assertRaisesRegex(ValueError,"mesh_type"):contract.prepare_bundle(self.root/"Stage.uebridge"/"manifest.json")
    def test_no_overwrite_failed_hierarchy_or_native_writer_never_publish(self):
        dest=self.root/"Existing";dest.mkdir();(dest/"artist.txt").write_bytes(b"original")
        with self.assertRaises(ValueError):self.export(dest)
        self.assertEqual((dest/"artist.txt").read_bytes(),b"original")
        self.f.a.parent=N(name="Unselected")
        with self.assertRaises(ValueError):self.export(self.root/"NoPublish")
        self.assertEqual(self.calls,[])
        self.f.a.parent=self.f.group
        self.bpy.ops.export_scene.fbx=lambda **kw:{"CANCELLED"}
        with self.assertRaises(RuntimeError):self.export(self.root/"NoPublish")
        self.assertFalse((self.root/"NoPublish").exists())
        self.assertEqual(list(self.root.iterdir()),[dest])



class ScenePlanTests(unittest.TestCase):
    def setUp(self):
        self.f = SceneObjects()
        self.manifest={"kind":"scene_bundle","schema_version":1,
                       "scene":self.f.plan()["scene"],"materials":[{"name":"Jacket","textures":{},"roughness":.4}],
                       "fbx":"scene.fbx","warnings":[]}
        self.fp={"SharedMesh":{"scope":bs.FINGERPRINT_SCOPE,"sha256":"a"*64,"untracked":[]}}
    def plan(self, manifest=None, fp=None, payload="b"*64):
        return bs.plan_scene(self.manifest if manifest is None else manifest, self.fp if fp is None else fp, payload)
    def test_dedup_and_topological_order_deterministic(self):
        p=self.plan()
        self.assertEqual(len(p["geometry"]),1)
        self.assertEqual(p["geometry"][0]["members"],["ChildA","ChildB"])
        self.assertEqual([o["source_name"] for o in p["actors"]],["Parent","ChildA","ChildB"])
        self.assertEqual([o["geometry"] for o in p["actors"]],[None,"SharedMesh","SharedMesh"])
        self.assertNotIn("matrix_local",p["actors"][1]) # authoritative arrays only in scene.objects
        self.assertTrue(p["actors"][1]["matrix_local_sha256"])
        m=copy.deepcopy(self.manifest);m["scene"]["objects"].reverse()
        self.assertEqual(p,self.plan(m))
        m["scene"]["objects"][1]["data_name"]="OtherMesh"
        # Separate source data with equal fingerprint remains separate.
        both={**self.fp,"OtherMesh":copy.deepcopy(self.fp["SharedMesh"])}
        self.assertEqual(len(self.plan(m,both)["geometry"]),2)
    def test_component_delta_blocks_mutation_and_payload_changes(self):
        old=self.plan()
        m=copy.deepcopy(self.manifest)
        m["scene"]["objects"][0]["matrix_local"][3]+=1
        m["scene"]["objects"][0]["matrix_world"][3]+=1
        m["materials"][0]["roughness"]=0.7
        new=self.plan(m,payload="c"*64)
        d=bs.compare_scene(old,new)
        self.assertEqual(d["actors"]["transform_changed"],["ChildA"])
        self.assertEqual(d["geometry"]["observed_geometry_changed"],[])
        self.assertEqual(d["materials"]["changed"],["Jacket"])
        self.assertTrue(d["native_readback_required"])
        self.assertFalse(d["fbx_payload_exactly_unchanged"])
        self.assertEqual(d["authority"],"none")
        m["scene"]["objects"].pop(1)
        changed=copy.deepcopy(self.fp);changed["SharedMesh"]["sha256"]="d"*64
        d=bs.compare_scene(old,self.plan(m,changed))
        self.assertEqual(d["actors"]["removed_retain_pending_review"],["ChildB"])
        self.assertEqual(d["geometry"]["observed_geometry_changed"],["SharedMesh"])
        self.assertTrue(d["native_readback_required"])
    def test_unknown_fingerprint_and_tampered_plan_fail_safe(self):
        old=self.plan()
        unknown=copy.deepcopy(self.fp);unknown["SharedMesh"]["untracked"]=["attribute:color"]
        d=bs.compare_scene(old,self.plan(fp=unknown,payload=None))
        self.assertEqual(d["geometry"]["unproven_geometry_identity"],["SharedMesh"])
        self.assertTrue(d["native_readback_required"])
        old["actors"][1]["parent"]="Bogus"
        with self.assertRaisesRegex(ValueError,"digest mismatch"):bs.compare_scene(old,self.plan())
        m=copy.deepcopy(self.manifest);m["scene"]["objects"][0]["parent"]="Missing"
        with self.assertRaisesRegex(ValueError,"hierarchy"):self.plan(m)
        m=copy.deepcopy(self.manifest);m["scene"]["objects"][0]["material_slots"]=["Unknown"]
        with self.assertRaisesRegex(ValueError,"material"):self.plan(m)
    def test_provider_routes_carry_actual_preflight_status_not_reclassification(self):
        row={"domain":"selection","name":"Selected","status":"direct","reason":"shared scope gate",
             "recommendation":"strict FBX","details":{"mesh_type":"static"}}
        direct=bs.route_from_admission("static_mesh",row)
        self.assertEqual(direct["inspection_decision"],row);self.assertEqual(direct["source_status"],"direct")
        self.assertEqual(direct["authority"],"none")
        with self.assertRaises(ValueError):bs.route_from_admission("skeletal_mesh",row)
        blocked={**row,"status":"unsupported"}
        usd=bs.route_from_admission("usd_scene",blocked)
        self.assertEqual(usd["source_status"],"unsupported")
        self.assertEqual(usd["qualification"],"provider_api_identified_not_bridge_qualified")
        self.assertEqual(bs.route_from_admission("static_scene",{**row,"domain":"scene"})["qualification"],"source_only_target_scene_unqualified")
        with self.assertRaises(ValueError):bs.route_from_admission("materials",row)
    def test_source_fingerprint_changes_geometry_but_tracks_unknowns(self):
        def vertices():
            return [N(co=[0.,0.,0.]),N(co=[1.,0.,0.]),N(co=[0.,1.,0.])]
        def data():
            return N(name="Mesh",vertices=vertices(),edges=[N(vertices=[0,1],use_edge_sharp=False)],
                     loops=[N(vertex_index=0,edge_index=0),N(vertex_index=1,edge_index=0),N(vertex_index=2,edge_index=0)],
                     polygons=[N(loop_start=0,loop_total=3,material_index=0,use_smooth=False)],
                     corner_normals=[N(vector=[0.,0.,1.]) for _ in range(3)],
                     uv_layers=[N(name="UVMap",active_render=True,data=[N(uv=[0.,0.]),N(uv=[1.,0.]),N(uv=[0.,1.])])],
                     attributes=[N(name="position"),N(name="UVMap")])
        mesh=data();before=se.mesh_fingerprint(mesh)
        self.assertEqual(before["untracked"],[])
        self.assertEqual(before,se.mesh_fingerprint(mesh))
        mesh.vertices[0].co[0]=.1
        self.assertNotEqual(before["sha256"],se.mesh_fingerprint(mesh)["sha256"])
        mesh.attributes.append(N(name="color"))
        self.assertEqual(se.mesh_fingerprint(mesh)["untracked"],["attribute:color"])
        self.f.a.data=self.f.b.data=mesh
        self.assertEqual(list(se.scene_geometry_fingerprints(self.f.objects)),["Mesh"])
        self.f.b.data=data(); self.f.b.data.name="Other"
        with patch.object(se,"MAX_FINGERPRINT_ELEMENTS",20):
            with self.assertRaisesRegex(ValueError,"aggregate observation budget"):
                se.scene_geometry_fingerprints(self.f.objects)

if __name__=="__main__":unittest.main()
