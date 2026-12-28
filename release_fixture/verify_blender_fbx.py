"""Independent stock Blender FBX readback, with no changes to artist files."""
from pathlib import Path
import bpy,sys,json,traceback
out=Path(sys.argv[sys.argv.index('--')+1]).resolve() if '--' in sys.argv else Path(__file__).resolve().parent/'live01'
try:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    r=bpy.ops.import_scene.fbx(filepath=str(out/'BridgeVest.uebridge'/'scene.fbx'),use_anim=False)
    assert 'FINISHED' in r,r
    meshes=[o for o in bpy.context.scene.objects if o.type=='MESH']
    rigs=[o for o in bpy.context.scene.objects if o.type=='ARMATURE']
    assert len(meshes)==len(rigs)==1
    m=meshes[0];r=rigs[0]; b={bone.name for bone in r.data.bones}
    assert {'Root','Upper'}<=b and m.find_armature()==r
    sums=[sum(e.weight for e in v.groups) for v in m.data.vertices]
    assert all(abs(x-1)<1e-4 for x in sums),sums
    names=[s.name for s in m.material_slots];assert names==['Jacket','Trim'],names
    res={'passed':True,'blender':bpy.app.version_string,'mesh':m.name,'bones':sorted(b),'skin_influences':[len(v.groups) for v in m.data.vertices],'slots':names,'uv_layers':len(m.data.uv_layers)}
except Exception:
    res={'passed':False,'error':traceback.format_exc()}
(out/'fbx-readback.json').write_text(json.dumps(res,indent=2))
