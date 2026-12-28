"""Supplemental live Blender operator and scalar shortcut check; generated PNG only."""
from pathlib import Path
import sys, json, traceback
import bpy
q=Path(__file__).resolve().parent;sys.path.insert(0,str(q.parent/'blender_addon'));sys.path.insert(0,str(q))
import blender_ue_bridge as bridge
from make_fixture import png
out=q/'live01'
try:
    bridge.register()
    op=bpy.ops.export_scene.ue_material_bundle.get_rna_type().identifier
    assert op=="EXPORT_SCENE_OT_ue_material_bundle",op
    bridge.unregister()
    path=out/'source_textures'/'Gray.png';png(path,[(i*17,i*17,i*17,255) for i in range(16)])
    mat=bpy.data.materials.new('GrayProof');mat.use_nodes=True;n=mat.node_tree.nodes.new('ShaderNodeTexImage')
    im=bpy.data.images.load(str(path));im.colorspace_settings.name='Non-Color';n.image=im
    p=next(i for i in mat.node_tree.nodes if i.type=='BSDF_PRINCIPLED');mat.node_tree.links.new(n.outputs['Color'],p.inputs['Roughness'])
    rec,notes=bridge.analyse_material(mat,[('UVMap','UVMap')],lambda img:'textures/gray.png',strict=True,grayscale_proof=bridge._prove_grayscale)
    assert rec['textures']['roughness']['channel']=='r' and not notes,(rec,notes)
    result={'passed':True,'blender':bpy.app.version_string,'RNA_operator':op,'gray_image_to_roughness':rec['textures']['roughness']}
except BaseException:
    result={'passed':False,'error':traceback.format_exc()}
(out/'operator-result.json').write_text(json.dumps(result,indent=2))
