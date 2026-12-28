"""Tiny actual Blender agent source-side test; temporary bundle is removed."""
import bpy
import json
import hashlib
from pathlib import Path
import sys
import tempfile

repo=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(repo))
sys.path.insert(0,str(repo/"blender_addon"))
from agent_tools.blender_host import run

receipt=Path(sys.argv[sys.argv.index("--")+1]).resolve()
assert not receipt.exists()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene
mat=bpy.data.materials.new("FixtureMaterial")
mat.use_nodes=True
mesh=bpy.data.meshes.new("FixtureMesh")
mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2)])
mesh.update()
mesh.materials.append(mat)
uv=mesh.uv_layers.new(name="UVMap")
for i,co in enumerate(((0,0),(1,0),(0,1))):uv.data[i].uv=co
obj=bpy.data.objects.new("FixtureObject",mesh)
scene.collection.objects.link(obj)
obj.select_set(True)
bpy.context.view_layer.objects.active=obj
bpy.context.view_layer.update()
with tempfile.TemporaryDirectory(prefix="uebridge-agent-fixture-") as d:
    root=Path(d).resolve()
    req={"protocol_version":1,"request_id":"synthetic-check","operation":"inspect_selected",
         "scene_name":scene.name,"selected_objects":[obj.name],"blend_path":None}
    inspected=run(req,allowed_roots=[root],bpy_module=bpy)
    assert inspected["state"]=="inspected", inspected
    assert inspected["inspection"]["admission"]=="strict_direct", inspected
    output=root/"Fixture.uebridge"
    exported=run({**req,"operation":"export_selected","request_id":"synthetic-export","allow_dirty":True,
                  "output_directory":str(output)},allowed_roots=[root],bpy_module=bpy)
    assert exported["state"]=="exported",exported
    assert exported["manifest_sha256"]==hashlib.sha256((output/"manifest.json").read_bytes()).hexdigest()
    assert str(root) not in json.dumps(exported) and str(root) not in json.dumps(inspected)
    assert len(bpy.context.selected_objects)==1 and bpy.context.selected_objects[0]==obj and not bpy.data.filepath
    size=sum(f.stat().st_size for f in output.rglob("*") if f.is_file())
    proof={"scope":"actual Blender synthetic source-side agent wrapper, native Unreal host not executed",
           "blender":bpy.app.version_string,"inspector_admission":inspected["inspection"]["admission"],
           "export_state":exported["state"],"mesh_type":exported["mesh_type"],"materials":exported["materials"],
           "payload_files":exported["payload_files"],"temporary_bundle_bytes":size,
           "manifest_sha256":exported["manifest_sha256"],"bundle_digest":exported["bundle_digest"],
           "selected_unchanged":True,"result_path_free":True}
proof["temporary_bundle_removed"]=not output.exists()
proof["source_sha256"]={name:hashlib.sha256((repo/"agent_tools"/name).read_bytes()).hexdigest()
                        for name in ("protocol.py","blender_host.py","unreal_host.py","request.schema.json")}
with receipt.open("x",encoding="utf-8") as f:json.dump(proof,f,separators=(",",":"))
print(json.dumps(proof))
