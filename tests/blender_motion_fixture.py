"""Independent synthetic motion/morph + scene-metadata fixture (headless Blender).

Run only with Blender's background process:
  blender -b -noaudio -P tests/blender_motion_fixture.py -- <empty output> [addon parent]

No external assets, renders, source saves or private data. This script performs a
Blender FBX round-trip and produces JSON-readback and two portable bundles; UE
import is a separate qualification.
"""
from __future__ import annotations
from pathlib import Path
import json
import math
import sys
import traceback


def matrix_rows(matrix):
    return [float(v) for row in matrix for v in row]


def run(out, addon):
    import bpy
    sys.path.insert(0,str(addon))
    from blender_ue_bridge import export_bundle
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.unit_settings.system="METRIC"
    scene.unit_settings.scale_length=1.
    scene.render.fps=24
    scene.render.fps_base=1.
    scene.frame_start,scene.frame_end=1,25

    def material(name):
        mat=bpy.data.materials.new(name);mat.use_nodes=True
        bsdf=next(n for n in mat.node_tree.nodes if n.type=="BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value=(.2,.4,.8,1.)
        bsdf.inputs["Roughness"].default_value=.36
        return mat

    def mesh(name,mat):
        data=bpy.data.meshes.new(name+"Data")
        data.from_pydata([(-.5,0,0),(.5,0,0),(-.5,0,1),(.5,0,1),(-.25,0,1.5),(.25,0,1.5)],[],
                         [(0,1,3),(0,3,2),(2,3,5),(2,5,4)])
        data.update();data.materials.append(mat)
        obj=bpy.data.objects.new(name,data);bpy.context.collection.objects.link(obj)
        uv=data.uv_layers.new(name="UVMap");uv.active_render=True
        for polygon in data.polygons:
            for i in polygon.loop_indices:
                co=data.vertices[data.loops[i].vertex_index].co
                uv.data[i].uv=(co.x+.5,co.z/1.5)
        return obj

    mat=material("MotionMat")
    obj=mesh("MotionVest",mat)
    data=bpy.data.armatures.new("MotionArmature")
    rig=bpy.data.objects.new("MotionRig",data);bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active=rig;rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    root=data.edit_bones.new("Root");root.head=(0,0,0);root.tail=(0,0,.8)
    upper=data.edit_bones.new("Upper");upper.head=root.tail;upper.tail=(0,0,1.5);upper.parent=root;upper.use_connect=True
    bpy.ops.object.mode_set(mode="OBJECT")
    obj.parent=rig
    mod=obj.modifiers.new("Skin","ARMATURE");mod.object=rig
    g0=obj.vertex_groups.new(name="Root");g1=obj.vertex_groups.new(name="Upper")
    g0.add([0,1],1.,"REPLACE");g0.add([2,3],.4,"REPLACE")
    g1.add([2,3],.6,"REPLACE");g1.add([4,5],1.,"REPLACE")
    basis=obj.shape_key_add(name="Basis")
    puff=obj.shape_key_add(name="RaiseTip")
    puff.data[4].co.z+=.2;puff.data[5].co.z+=.2;puff.value=0.
    b=rig.pose.bones["Upper"];b.rotation_mode="XYZ"
    for frame,value in ((1,0.),(13,.4),(25,-.25)):
        scene.frame_set(frame)
        b.rotation_euler=(0.,value,0.)
        b.keyframe_insert(data_path="rotation_euler",frame=frame,group="Upper")
    action=rig.animation_data.action;action.name="UpperWave"
    obj.select_set(True);rig.select_set(True);bpy.context.view_layer.objects.active=obj
    def motion_samples(frames):
        result=[]
        for frame in frames:
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            result.append(matrix_rows(rig.pose.bones["Upper"].matrix_basis))
        return result
    source_motion=motion_samples((1,13,25))
    scene.frame_set(1);bpy.context.view_layer.update()
    source={
        "bones":[bone.name for bone in rig.data.bones],
        "vertices":len(obj.data.vertices),"triangles":len(obj.data.polygons),
        "weight_sums":[sum(float(group.weight) for group in v.groups) for v in obj.data.vertices],
        "shape_targets":[k.name for k in obj.data.shape_keys.key_blocks if k!=basis],
        "morph_max_delta":max((puff.data[i].co-basis.data[i].co).length for i in range(len(obj.data.vertices))),
        "action_name":action.name,"action_range":list(action.frame_range),"fps":scene.render.fps,
        "motion_basis_matrices":source_motion,
        "world_matrices":{o.name:matrix_rows(o.matrix_world) for o in bpy.context.selected_objects},
    }
    assert source["morph_max_delta"]>.19
    assert source_motion[0]!=source_motion[1]!=source_motion[2]
    source_state=(scene.frame_current,action.name,tuple(o.name for o in bpy.context.selected_objects),float(puff.value))
    animated=out/"MotionVest.uebridge"
    doc=export_bundle(bpy.context,str(animated),strict=True,export_animation=True,export_morphs=True,scene_metadata=True)
    character=doc["character"]
    assert doc["mesh_type"]=="skeletal" and not doc["warnings"],doc
    assert character["armature"]==rig.name and character["mesh"]==obj.name
    assert set(character["bones"])==set(source["bones"])
    assert character["morph_targets"]==["RaiseTip"]
    motion=character["animation"]
    assert motion["source_action"]=="UpperWave"
    assert motion["frame_start"]==1 and motion["frame_end"]==25 and motion["fps"]==24
    assert math.isclose(motion["expected_duration_seconds"],1.,abs_tol=1e-6)
    meta=doc["scene"]
    assert meta["unit_system"]=="METRIC" and meta["scale_length"]==1. and meta["fps"]==24
    assert set(row["name"] for row in meta["objects"])==set(source["world_matrices"])
    for row in meta["objects"]:
        assert all(abs(a-b)<1e-5 for a,b in zip(row["matrix_world"],source["world_matrices"][row["name"]]))
    assert source_state==(scene.frame_current,action.name,tuple(o.name for o in bpy.context.selected_objects),float(puff.value))
    # Reopen actual FBX without relying on exporter-side source data.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps=24;bpy.context.scene.render.fps_base=1.
    assert "FINISHED" in bpy.ops.import_scene.fbx(filepath=str(animated/doc["fbx"]),use_anim=True)
    meshes=[o for o in bpy.context.scene.objects if o.type=="MESH"]
    rigs=[o for o in bpy.context.scene.objects if o.type=="ARMATURE"]
    assert len(meshes)==len(rigs)==1
    obj_read,rig_read=meshes[0],rigs[0]
    bones=[x.name for x in rig_read.data.bones]
    k=obj_read.data.shape_keys.key_blocks
    names=[x.name for x in k]
    assert set(bones)==set(source["bones"])
    assert "RaiseTip" in names,names
    delta=max((k["RaiseTip"].data[i].co-k[0].data[i].co).length for i in range(len(obj_read.data.vertices)))
    assert delta>1e-5,delta
    imported_action=rig_read.animation_data.action if rig_read.animation_data else None
    assert imported_action is not None
    ar=[float(x) for x in imported_action.frame_range]
    assert abs(ar[1]-ar[0]-24.)<1.001,ar
    frame_values=[]
    for frame in (round(ar[0]),round((ar[0]+ar[1])/2),round(ar[1])):
        bpy.context.scene.frame_set(frame)
        frame_values.append(matrix_rows(rig_read.pose.bones["Upper"].matrix_basis))
    deviation=lambda a,b:max(abs(x-y) for x,y in zip(a,b))
    assert deviation(frame_values[0],frame_values[1])>.05
    assert deviation(frame_values[1],frame_values[2])>.05
    imported={
        "mesh":obj_read.name,"bones":bones,"shape_key_names":names,
        "shape_max_delta":delta,"action_name":imported_action.name,"action_range":ar,
        "pose_samples":frame_values,
        "weight_sums":[sum(float(group.weight) for group in v.groups) for v in obj_read.data.vertices]
    }

    # Separate static metadata witness: arbitrary transforms retained in Blender
    # source basis, not a claim Unreal automatically spawns or places actors.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc=bpy.context.scene;sc.unit_settings.system="METRIC";sc.unit_settings.scale_length=.01
    sc.render.fps=30;sc.render.fps_base=1.
    mt=material("SceneMat")
    first=mesh("ParentMesh",mt);first.location=(1.,2.,3.);first.rotation_euler.z=.4
    child=mesh("ChildMesh",mt);child.parent=first;child.location=(.3,.5,.7);child.scale=(1.,2.,1.)
    first.select_set(True);child.select_set(True);bpy.context.view_layer.update()
    bpy.context.view_layer.objects.active=first
    matrices={o.name:matrix_rows(o.matrix_world) for o in bpy.context.selected_objects}
    static=export_bundle(bpy.context,str(out/"StaticScene.uebridge"),strict=True,scene_metadata=True)
    assert static["mesh_type"]=="static"
    assert "character" not in static
    rows={r["name"]:r for r in static["scene"]["objects"]}
    assert rows["ChildMesh"]["parent"]=="ParentMesh" and rows["ParentMesh"]["parent"] is None
    assert math.isclose(static["scene"]["scale_length"],.01,abs_tol=1e-7) and static["scene"]["fps"]==30
    assert all(all(abs(a-b)<1e-5 for a,b in zip(r["matrix_world"],matrices[n])) for n,r in rows.items())
    return {"passed":True,"blender":bpy.app.version_string,"source":source,"character_manifest":character,
            "character_scene_metadata":doc["scene"],"independent_fbx_readback":imported,"static_scene_metadata":static["scene"]}


if __name__=="__main__":
    args=sys.argv[sys.argv.index("--")+1:]
    output=Path(args[0]).resolve()
    output.mkdir(parents=True,exist_ok=True)
    if any(output.iterdir()):raise RuntimeError("Select a fresh empty output folder")
    addon=Path(args[1]).resolve() if len(args)>1 else Path(__file__).resolve().parents[1]/"blender_addon"
    try:result=run(output,addon)
    except BaseException:
        (output/"blender-motion-result.json").write_text(json.dumps({"passed":False,"error":traceback.format_exc()},indent=2),encoding="utf8")
        raise
    (output/"blender-motion-result.json").write_text(json.dumps(result,indent=2,allow_nan=False),encoding="utf8")
