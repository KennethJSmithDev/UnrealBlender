"""Synthetic internal IK/Copy Rotation + two morphs, native FBX round trip.

Run with --background --factory-startup --disable-autoexec -t 2.
No assets, screenshots, installs, renders or source saves.
"""
from pathlib import Path
import hashlib
import json
import math
import sys
import traceback


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def vectors(obj):
    import bpy
    dg = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(dg)
    mesh = evaluated.to_mesh()
    try:
        return [tuple(evaluated.matrix_world @ v.co) for v in mesh.vertices]
    finally:
        evaluated.to_mesh_clear()


def max_nearest(a,b):
    # Compare actual deformed mesh positions, robust to FBX vertex reordering.
    # Require equal cardinality both ways, not just an endpoint sample.
    if len(a) != len(b):
        raise RuntimeError("Geometry vertex cardinality differs")
    def nearest(src,dst):
        return max(min(math.dist(x,y) for y in dst) for x in src)
    return max(nearest(a,b), nearest(b,a))


def evaluate(scene,obj,frame):
    scene.frame_set(frame)
    return vectors(obj)


def run(out, addon):
    import bpy
    sys.path.insert(0, str(addon))
    from blender_ue_bridge import export_bundle
    from blender_ue_bridge.character_transfer import character_record
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.unit_settings.system="METRIC"
    scene.unit_settings.scale_length=1.
    scene.render.fps=24
    scene.render.fps_base=1.
    scene.frame_start,scene.frame_end=1,25
    data=bpy.data.armatures.new("EvalArmature")
    rig=bpy.data.objects.new("EvalRig",data)
    bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active=rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    def make(name,head,tail,parent=None,deform=True,connect=False):
        b=data.edit_bones.new(name)
        b.head=head;b.tail=tail;b.use_deform=deform
        if parent is not None:b.parent=parent;b.use_connect=connect
        return b
    root=make("Root",(0,0,0),(0,0,.45))
    upper=make("Upper",(0,0,.45),(0,0,1.25),root,connect=True)
    fore=make("Fore",(0,0,1.25),(0,0,2.0),upper,connect=True)
    make("Target",(.45,0,1.75),(.45,0,2.0),root,deform=False)
    make("CopyDriven",(-.45,0,.35),(-.45,0,1.0),root)
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.pose.bones["Upper"].ik_stretch=0.
    rig.pose.bones["Fore"].ik_stretch=0.
    ik=rig.pose.bones["Fore"].constraints.new("IK")
    ik.target=rig;ik.subtarget="Target";ik.chain_count=2
    ik.use_stretch=False
    copy=rig.pose.bones["CopyDriven"].constraints.new("COPY_ROTATION")
    copy.target=rig;copy.subtarget="Target"
    copy.owner_space="LOCAL";copy.target_space="LOCAL"

    positions=[(x,0,z) for z in (0,.4,.9,1.25,1.65,2.0) for x in (-.17,.17)]
    positions.extend([(-.55,0,.35),(-.35,0,.35),(-.55,0,1.0),(-.35,0,1.0)])
    faces=[]
    for i in range(0,10,2):faces.extend([(i,i+1,i+3),(i,i+3,i+2)])
    faces.extend([(12,13,15),(12,15,14)])
    md=bpy.data.meshes.new("EvalSkinData")
    md.from_pydata(positions,[],faces);md.update()
    mat=bpy.data.materials.new("EvalMat");mat.use_nodes=True
    bs=next(n for n in mat.node_tree.nodes if n.type=="BSDF_PRINCIPLED")
    bs.inputs["Base Color"].default_value=(.2,.4,.7,1.)
    bs.inputs["Roughness"].default_value=.4
    md.materials.append(mat)
    obj=bpy.data.objects.new("EvalSkin",md);bpy.context.collection.objects.link(obj)
    obj.parent=rig
    arm=obj.modifiers.new("Skin","ARMATURE");arm.object=rig
    groups={n:obj.vertex_groups.new(name=n) for n in ("Root","Upper","Fore","CopyDriven")}
    for ids,weights in [
        ([0,1],{"Root":1.}),([2,3],{"Root":.5,"Upper":.5}),
        ([4,5],{"Upper":1.}),([6,7],{"Upper":.5,"Fore":.5}),
        ([8,9,10,11],{"Fore":1.}),([12,13,14,15],{"CopyDriven":1.})]:
        for n,w in weights.items():groups[n].add(ids,w,"REPLACE")
    uv=md.uv_layers.new(name="UVMap")
    uv.active_render=True
    for i,loop in enumerate(md.loops):
        co=md.vertices[loop.vertex_index].co
        uv.data[i].uv=((co.x+.6)/.9,co.z/2.1)
    basis=obj.shape_key_add(name="Basis")
    lift=obj.shape_key_add(name="LiftTip")
    spread=obj.shape_key_add(name="SpreadBranch")
    for i in (10,11):lift.data[i].co.z+=.13
    for i in (14,15):spread.data[i].co.x-=.09
    lift.value=spread.value=0.
    target=rig.pose.bones["Target"];target.rotation_mode="XYZ"
    for frame,loc,rot in ((1,(0,0,0),0.),(13,(.18,-.1,.12),.36),(25,(-.14,.08,-.06),-.45)):
        scene.frame_set(frame);target.location=loc;target.rotation_euler=(rot,.15*rot,0.)
        target.keyframe_insert(data_path="location",frame=frame,group="Target")
        target.keyframe_insert(data_path="rotation_euler",frame=frame,group="Target")
    action=rig.animation_data.action;action.name="EvaluatedInternalControl"
    obj.select_set(True);rig.select_set(True);bpy.context.view_layer.objects.active=obj
    source_frames=[evaluate(scene,obj,frame) for frame in range(1,26)]
    source_parents={b.name:b.parent.name if b.parent else None for b in rig.data.bones}
    def weight_map(mesh_obj,vertex):
        return {mesh_obj.vertex_groups[g.group].name:float(g.weight) for g in vertex.groups if g.weight>0}
    source_weights=[weight_map(obj,v) for v in obj.data.vertices]
    moving_error=max_nearest(source_frames[0],source_frames[12])
    assert moving_error>.02, moving_error
    morph_samples={}
    for name,key in (("LiftTip",lift),("SpreadBranch",spread)):
        key.value=1.;morph_samples[name]=evaluate(scene,obj,13);key.value=0.
    scene.frame_set(7,subframe=.25)
    source_at_time=vectors(obj)
    state=(scene.frame_start,scene.frame_end,scene.frame_current,scene.frame_subframe,
           action.name,tuple(b.name for b in rig.data.bones),tuple(k.name for k in obj.data.shape_keys.key_blocks),
           tuple(o.name for o in bpy.context.selected_objects))
    declaration=character_record(scene,[obj],[rig],True,True)
    assert declaration["animation"]["evaluation"]["mode"]=="sampled_same_armature_constraints"
    assert {"Upper","Fore","CopyDriven","Target"} <= set(declaration["animation"]["evaluation"]["changing_bones"]),declaration
    assert declaration["morph_targets"]==["LiftTip","SpreadBranch"]
    # Positive transfer must preserve source timeline and both control/deform
    # identities, without baking/stripping/modifying source rig data.
    bundle=out/"EvaluatedSkin.uebridge"
    manifest=export_bundle(bpy.context,bundle,strict=True,export_animation=True,export_morphs=True)
    assert manifest["character"]==declaration
    assert state==(scene.frame_start,scene.frame_end,scene.frame_current,scene.frame_subframe,
                   action.name,tuple(b.name for b in rig.data.bones),tuple(k.name for k in obj.data.shape_keys.key_blocks),
                   tuple(o.name for o in bpy.context.selected_objects))
    assert max_nearest(source_at_time,vectors(obj))<1e-6
    assert ik.target==rig and copy.target==rig and lift.value==spread.value==0.
    # Negative witnesses are evaluated before preparing any second bundle.
    rejected={}
    external=bpy.data.objects.new("ExternalTarget",None)
    bpy.context.collection.objects.link(external)
    ik.target=external
    try:
        character_record(scene,[obj],[rig],True,True)
        raise AssertionError("External target unexpectedly admitted")
    except ValueError as exc:rejected["external_target"]=str(exc)
    ik.target=rig;ik.subtarget="Target";ik.chain_count=0
    try:
        character_record(scene,[obj],[rig],True,True)
        raise AssertionError("Unbounded IK unexpectedly admitted")
    except ValueError as exc:rejected["unbounded_chain"]=str(exc)
    ik.chain_count=2

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene;scene.render.fps=24;scene.render.fps_base=1.
    assert "FINISHED" in bpy.ops.import_scene.fbx(filepath=str(bundle/manifest["fbx"]),use_anim=True)
    read_rig,=[o for o in scene.objects if o.type=="ARMATURE"]
    read_mesh,=[o for o in scene.objects if o.type=="MESH"]
    assert set(b.name for b in read_rig.data.bones)==set(declaration["bones"])
    assert {b.name:b.parent.name if b.parent else None for b in read_rig.data.bones}==source_parents
    read_keys=read_mesh.data.shape_keys.key_blocks
    assert set(k.name for k in read_keys)=={"Basis","LiftTip","SpreadBranch"}
    read_action=read_rig.animation_data.action
    assert read_action is not None
    a,b=map(float,read_action.frame_range)
    assert abs((b-a)-24.)<.001,(a,b)
    start=round(a)
    errors=[max_nearest(source_frames[i],evaluate(scene,read_mesh,start+i)) for i in range(25)]
    max_error=max(errors)
    assert max_error<.002,("evaluated animation deformed vertex parity",max_error,errors)
    imported_first=evaluate(scene,read_mesh,start)
    correspondence=[min(range(len(imported_first)),key=lambda j:math.dist(p,imported_first[j]))
                    for p in source_frames[0]]
    assert len(set(correspondence))==len(source_weights),"Ambiguous vertex correspondence"
    weight_error=0.
    for i,j in enumerate(correspondence):
        imported=weight_map(read_mesh,read_mesh.data.vertices[j])
        expected=source_weights[i]
        assert set(imported)==set(expected),(i,expected,imported)
        weight_error=max(weight_error,max(abs(imported[n]-expected[n]) for n in expected))
    assert weight_error<1e-4,weight_error
    # The native FBX importer can attach an all-zero shape-key Action even
    # when the source only asked for neutral shape targets. Verify the actual
    # embedded deltas independently of that imported timeline: set the frame
    # first, then the requested shape value; do not erase the rig's Action.
    morph_errors={}
    shape_anim=read_mesh.data.shape_keys.animation_data
    scene.frame_set(start+12)
    imported_shape_action=shape_anim.action.name if shape_anim and shape_anim.action else None
    for name,reference in morph_samples.items():
        read_keys[name].value=1.
        bpy.context.view_layer.update()
        morph_errors[name]=max_nearest(reference,vectors(read_mesh))
        read_keys[name].value=0.
        bpy.context.view_layer.update()
    assert max(morph_errors.values())<.002,("morph deformation parity",morph_errors)
    groups=[sum(g.weight for g in v.groups) for v in read_mesh.data.vertices]
    assert all(abs(total-1.)<1e-4 for total in groups)
    return {"status":"passed","blender":bpy.app.version_string,"bundle":str(bundle),
            "fbx_sha256":sha(bundle/manifest["fbx"]),"manifest_sha256":sha(bundle/"manifest.json"),
            "source_bones":declaration["bones"],"changing_bones":declaration["animation"]["evaluation"]["changing_bones"],
            "source_vertices":len(source_frames[0]),"sampled_frames":25,
            "maximum_deformed_vertex_error_m":max_error,"source_motion_change_m":moving_error,
            "morph_max_errors_m":morph_errors,"imported_shape_action":imported_shape_action,
            "source_time_and_identities_preserved":True,
            "control_bone_kept":True,"weight_sums_match":True,"bone_parent_map":source_parents,
            "skin_weight_max_error":weight_error,"native_roundtrip_action_range":[a,b],
            "negative_witnesses":rejected,"scope":"Blender native FBX evaluated pose and neutral morph round-trip only; not native UE pose parity"}


if __name__=="__main__":
    args=sys.argv[sys.argv.index("--")+1:]
    out=Path(args[0]);out.mkdir(exist_ok=False,parents=True)
    try:
        report=run(out,Path(args[1]))
    except Exception:
        report={"status":"failed","traceback":traceback.format_exc()}
    (out/"receipt.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report))
    if report["status"]!="passed":raise RuntimeError(report["traceback"])
