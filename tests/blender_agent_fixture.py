"""Tiny native Blender proof. Optional --handoff-root retains one bundle for cross-host qualification."""
from contextlib import nullcontext
import bpy
import json
import hashlib
from pathlib import Path
import sys
import tempfile

repo=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(repo))
sys.path.insert(0,str(repo/"blender_addon"))
from agent_tools.provider import LocalTools

args=sys.argv[sys.argv.index("--")+1:]
assert len(args)==1 or (len(args)==3 and args[1]=='--handoff-root')
receipt=Path(args[0]).resolve()
handoff_root=Path(args[2]).resolve(strict=True) if len(args)==3 else None
if handoff_root is not None:
    assert handoff_root.is_dir() and not list(handoff_root.iterdir())
    assert receipt.parent==handoff_root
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
with (nullcontext(handoff_root) if handoff_root else tempfile.TemporaryDirectory(prefix="uebridge-agent-fixture-")) as d:
    root=Path(d).resolve()
    host=LocalTools('blender',allowed_roots=[root],allow_write=True)
    assert set(t['name'] for t in host.list_tools())=={'inspect_selected','export_selected'}
    req={"protocol_version":1,"request_id":"synthetic-check","operation":"inspect_selected",
         "scene_name":scene.name,"selected_objects":[obj.name],"blend_path":None}
    inspected=host.call_tool('inspect_selected',req)
    assert inspected["state"]=="inspected", inspected
    assert inspected["inspection"]["admission"]=="strict_direct", inspected
    output=root/"Fixture.uebridge"
    export_req={**req,"operation":"export_selected","request_id":"synthetic-export","allow_dirty":True,
                "output_directory":str(output)}
    exported=host.call_tool('export_selected',export_req)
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
           "selected_unchanged":True,"result_path_free":True,
           "request_ids":[inspected['request_id'],exported['request_id']]}
proof["temporary_bundle_removed"]=not output.exists()
proof["source_sha256"]={name:hashlib.sha256((repo/"agent_tools"/name).read_bytes()).hexdigest()
                        for name in ("protocol.py","blender_host.py","unreal_host.py","request.schema.json","provider.py")}
with receipt.open("x",encoding="utf-8") as f:json.dump(proof,f,separators=(",",":"))
print(json.dumps(proof))
