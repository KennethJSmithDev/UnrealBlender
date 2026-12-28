"""Original two-panel, two-joint reproducibility fixture. Run in Blender background.
No external content. Input uses generated 4x4 PNG swatches; mesh dimensions in metres.
Usage: blender -b -noaudio -P make_fixture.py -- <empty output folder> [addon parent]
"""
from pathlib import Path
import sys, json, struct, zlib, traceback, time, hashlib, os

def png(path, pixels, width=4, height=4):
    def ck(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload)&0xffffffff)
    raster = b''.join(b'\0'+bytes(sum((list(px) for px in pixels[y*width:(y+1)*width]), [])) for y in range(height))
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+ck(b'IHDR', struct.pack('>IIBBBBB',width,height,8,6,0,0,0))+ck(b'IDAT',zlib.compress(raster))+ck(b'IEND',b''))

def run(out, addon):
    import bpy
    from mathutils import Vector
    sys.path.insert(0,str(addon))
    from blender_ue_bridge import export_bundle, register, unregister
    register()
    try:
        assert bpy.ops.export_scene.ue_material_bundle.get_rna_type().identifier == "EXPORT_SCENE_OT_ue_material_bundle"
    finally:
        unregister()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    tex=out/'source_textures'
    tex.mkdir(exist_ok=True)
    # All bytes algorithmically generated, no third-party textures.
    png(tex/'Jacket.png', [(224,32,55,255) if (i+i//4)%2 else (32,144,238,255) for i in range(16)])
    png(tex/'PackedMR.png', [(0,70+i,195-i,255) for i in range(16)])
    png(tex/'Normal.png', [(131,126,255,255)]*16)
    def mat(name):
        m=bpy.data.materials.new(name); m.use_nodes=True
        p=next(n for n in m.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
        return m,p
    def texnode(m, filename, cs):
        n=m.node_tree.nodes.new('ShaderNodeTexImage')
        im=bpy.data.images.load(str(tex/filename)); im.colorspace_settings.name=cs
        im.pack(); n.image=im; return n
    m0,p=mat('Jacket'); nt=m0.node_tree
    color=texnode(m0,'Jacket.png','sRGB'); nt.links.new(color.outputs['Color'],p.inputs['Base Color'])
    pack=texnode(m0,'PackedMR.png','Non-Color'); separate=nt.nodes.new('ShaderNodeSeparateColor')
    nt.links.new(pack.outputs['Color'],separate.inputs['Color'])
    nt.links.new(separate.outputs['Green'],p.inputs['Roughness']); nt.links.new(separate.outputs['Blue'],p.inputs['Metallic'])
    norm=texnode(m0,'Normal.png','Non-Color'); nm=nt.nodes.new('ShaderNodeNormalMap')
    nt.links.new(norm.outputs['Color'],nm.inputs['Color']); nt.links.new(nm.outputs['Normal'],p.inputs['Normal'])
    m1,p1=mat('Trim'); p1.inputs['Base Color'].default_value=(0.16,0.22,0.3,1); p1.inputs['Roughness'].default_value=0.36; p1.inputs['Metallic'].default_value=0.75
    p1.inputs['Alpha'].default_value=float(__import__('os').environ.get('BRIDGE_FIXTURE_OPACITY','1'))
    p1.inputs['Emission Color'].default_value=(0.125,0.25,0.375,1);p1.inputs['Emission Strength'].default_value=2.
    me=bpy.data.meshes.new('BridgeVestMesh')
    me.from_pydata([(-.5,0,0),(.5,0,0),(-.5,0,1),(.5,0,1),(-.3,0,1.5),(.3,0,1.5)],[],[(0,1,3),(0,3,2),(2,3,5),(2,5,4)])
    me.update()
    obj=bpy.data.objects.new('BridgeVest',me)
    bpy.context.collection.objects.link(obj)
    me.materials.append(m0);me.materials.append(m1)
    uv=me.uv_layers.new(name='UVMap')
    for i,face in enumerate(me.polygons):
        face.material_index=0 if i<2 else 1
        for idx in face.loop_indices:
            co=me.vertices[me.loops[idx].vertex_index].co
            uv.data[idx].uv=(co.x+.5,co.z/1.5)
    data=bpy.data.armatures.new('BridgeArmature')
    rig=bpy.data.objects.new('BridgeRig',data);bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active=rig; rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    r=data.edit_bones.new('Root');r.head=(0,0,0);r.tail=(0,0,.8)
    b=data.edit_bones.new('Upper');b.head=r.tail;b.tail=(0,0,1.5);b.parent=r;b.use_connect=True
    bpy.ops.object.mode_set(mode='OBJECT')
    obj.parent=rig; mod=obj.modifiers.new('BridgeSkin','ARMATURE');mod.object=rig
    gr=obj.vertex_groups.new(name='Root'); gu=obj.vertex_groups.new(name='Upper')
    gr.add([0,1],1.0,'REPLACE');gr.add([2,3],0.4,'REPLACE');gu.add([2,3],0.6,'REPLACE');gu.add([4,5],1.0,'REPLACE')
    obj.select_set(True); rig.select_set(True); bpy.context.view_layer.objects.active=obj
    start=time.perf_counter()
    doc=export_bundle(bpy.context,str(out/'BridgeVest.uebridge'),strict=True)
    m={row['name']:row for row in doc['materials']}; assert set(m)=={'Jacket','Trim'} and not doc['warnings'],doc
    assert m['Jacket']['textures']['roughness']['channel']=='g' and m['Jacket']['textures']['metallic']['channel']=='b',m
    assert set(m['Jacket']['textures'])=={'roughness','metallic','base_color','normal'}
    assert m['Jacket']['textures']['roughness']['path']==m['Jacket']['textures']['metallic']['path']
    assert len(list((out/'BridgeVest.uebridge'/'textures').glob('*')))==3
    fbx=(out/'BridgeVest.uebridge'/doc['fbx']).read_bytes();assert fbx.startswith(b'Kaydara FBX Binary')
    nt2=m1.node_tree;noise=nt2.nodes.new('ShaderNodeTexNoise'); nt2.links.new(noise.outputs['Color'],p1.inputs['Base Color'])
    try:
        export_bundle(bpy.context,str(out/'ShouldNotExist.uebridge'),strict=True)
    except Exception as exc:
        assert not (out/'ShouldNotExist.uebridge').exists()
        msg=str(exc)
    else: raise AssertionError('Unsupported graph was silently accepted')
    return {'passed':True,'blender':bpy.app.version_string,'addon_registration':'RNA operator registered and unregistered','synthetic_fixture':'two-material weighted two-bone mesh with one UV set','faces':len(me.polygons),'bones':len(data.bones),'slots':list(m),'texture_srgb':m['Jacket']['textures']['base_color']['color_space'],'roughness_channel':'g','metallic_channel':'b','texture_payloads':3,'strict_negative':msg,'fbx_bytes':len(fbx),'fbx_sha256':hashlib.sha256(fbx).hexdigest(),'duration_seconds':round(time.perf_counter()-start,3)}
if __name__=='__main__':
    argv=sys.argv[sys.argv.index('--')+1:];out=Path(argv[0]).resolve();out.mkdir(parents=True,exist_ok=True)
    addon=Path(argv[1]).resolve() if len(argv)>1 else Path(__file__).resolve().parents[1]/'blender_addon'
    try:
        result=run(out,addon)
    except BaseException:
        result={'passed':False,'error':traceback.format_exc()}
        (out/'blender-result.json').write_text(json.dumps(result,indent=2),encoding='utf8')
        raise
    (out/'blender-result.json').write_text(json.dumps(result,indent=2),encoding='utf8')
