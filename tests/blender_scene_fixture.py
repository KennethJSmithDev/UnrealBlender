"""Tiny deterministic native Blender scene test; one JSON receipt, no retained FBX.
Run Blender --background --factory-startup --disable-autoexec --python-exit-code 1
-P blender_scene_fixture.py -- <new receipt path>
"""
import bpy
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile

repo=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(repo/"blender_addon"))
from blender_ue_bridge.scene_export import export_scene_bundle, scene_preflight, scene_geometry_fingerprints
from blender_ue_bridge.bridge_scene import plan_scene, compare_scene, route_from_admission
from blender_ue_bridge.preflight import inspect_selection

receipt=Path(sys.argv[sys.argv.index("--")+1]).resolve()
assert not receipt.exists()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene
scene.unit_settings.system="METRIC"
scene.unit_settings.scale_length=1.
scene.render.fps=24

mat=bpy.data.materials.new("FixturePBR")
mat.use_nodes=True
shader=next(n for n in mat.node_tree.nodes if n.type=="BSDF_PRINCIPLED")
shader.inputs["Roughness"].default_value=.37
shader.inputs["Base Color"].default_value=(.25,.5,.75,1.)
mesh=bpy.data.meshes.new("SharedFixture")
mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2)])
mesh.update()
mesh.materials.append(mat)
uv=mesh.uv_layers.new(name="UVMap")
uv.active_render=True
for i,co in enumerate(((0,0),(1,0),(0,1))):uv.data[i].uv=co

parent=bpy.data.objects.new("RootFixture",None)
a=bpy.data.objects.new("ChildA",mesh)
b=bpy.data.objects.new("ChildB",mesh)
for o in (parent,a,b):scene.collection.objects.link(o)
parent.location=(.2,.4,.1)
parent.rotation_euler.z=.25
a.parent=parent;b.parent=parent
a.location=(.5,.1,.2);a.rotation_euler.z=.15
b.location=(-.2,.8,.4);b.scale=(1.5,1.5,1.5)
for o in (parent,a,b):o.select_set(True)
bpy.context.view_layer.objects.active=a
bpy.context.view_layer.update()
rows=scene_preflight(scene,[a,b,parent])["scene"]["objects"]
initial={r["name"]:r for r in rows}
source_fp=scene_geometry_fingerprints([a,b,parent])
assert len(source_fp)==1
rec={"fixture":"synthetic_shared_static_geometry","blender":bpy.app.version_string,
     "source_meshes":1,"source_objects":3,"scripts_disabled":True}
inspection=inspect_selection(bpy.context,inspect_static_scene=True)
scene_row=next(row for row in inspection["rows"] if row["domain"]=="scene")
route=route_from_admission("static_scene",scene_row)
assert route["source_status"]=="direct" and route["qualification"]=="source_only_target_scene_unqualified"
rec["inspector_route"]={"status":route["source_status"],"qualification":route["qualification"],"authority":route["authority"]}
rec["source_hashes"]={name:hashlib.sha256((repo/"blender_addon"/"blender_ue_bridge"/name).read_bytes()).hexdigest()
                      for name in ("scene_export.py","bridge_scene.py","preflight.py")}

with tempfile.TemporaryDirectory(prefix="ueb-scene-test-") as d:
    target=Path(d)/"scene.uebridge"
    manifest=export_scene_bundle(bpy.context,target,include_source_plan=True)
    original=manifest["source_plan"]
    assert len(original["geometry"])==1 and len(original["actors"])==3
    assert original["geometry"][0]["members"]==["ChildA","ChildB"]
    rec.update(source_plan_sha256=original["plan_sha256"],geometry_fingerprint=source_fp["SharedFixture"],
               fbx_bytes=(target/"scene.fbx").stat().st_size,manifest_bytes=(target/"manifest.json").stat().st_size,
               shared_geometry_planned=1,actor_order=[row["source_name"] for row in original["actors"]])
    # Compute source delta without making another FBX or saving a copy.
    b.location.x+=.125
    bpy.context.view_layer.update()
    moved={**manifest,"scene":scene_preflight(scene,[a,b,parent])["scene"]}
    move_plan=plan_scene(moved,scene_geometry_fingerprints([a,b,parent]),None)
    delta=compare_scene(original,move_plan)
    assert delta["actors"]["transform_changed"]==["ChildB"]
    assert not delta["geometry"]["observed_geometry_changed"] and delta["native_readback_required"]
    rec["transform_delta"]=delta["actors"]["transform_changed"]
    mesh.vertices[0].co.x+=.125
    mesh.update()
    morph_plan=plan_scene(moved,scene_geometry_fingerprints([a,b,parent]),None)
    delta_mesh=compare_scene(move_plan,morph_plan)
    assert delta_mesh["geometry"]["observed_geometry_changed"]==["SharedFixture"]
    rec["geometry_delta"]=delta_mesh["geometry"]["observed_geometry_changed"]
    # Independent real Blender importer readback of the single prior FBX.
    # The factory reset clears only the synthetic test scene.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(target/"scene.fbx"))
    bpy.context.view_layer.update()
    readback={o.name:o for o in bpy.context.scene.objects}
    assert set(initial)==set(readback), (set(initial),set(readback))
    assert all((readback[n].parent.name if readback[n].parent else None)==r["parent"] for n,r in initial.items())
    errors=[]
    for name,row in initial.items():
        for field in ("matrix_local","matrix_world"):
            native=[float(x) for rr in getattr(readback[name],field) for x in rr]
            errors+= [abs(x-y) for x,y in zip(native,row[field])]
    max_error=max(errors)
    mesh_ids={o.data.as_pointer() for o in readback.values() if o.type=="MESH"}
    rec["blender_readback"]=dict(objects=len(readback),shared_geometry_data_blocks=len(mesh_ids),
                                  hierarchy_match=True,max_matrix_abs_error=max_error)
    # Exact source geometry sharing and transforms are native Blender readback
    # only, not Unreal or WebForge qualification.
    rec["blender_readback"]["passed"]=len(mesh_ids)==1 and max_error<=1.e-4
rec["temporary_bundle_removed"]=not target.exists()
rec["target_unreal_scene_qualified"]=False
with receipt.open("x",encoding="utf-8") as f:json.dump(rec,f,separators=(",",":"),allow_nan=False)
print(json.dumps(rec))
assert rec["blender_readback"]["passed"], "Native FBX readback did not meet shared geometry/transforms"
