from pathlib import Path
import bpy,sys,json,traceback
q=Path(__file__).resolve().parent;sys.path.insert(0,str(q.parent/'blender_addon'));out=q/'live02'
from blender_ue_bridge import analyse_material
try:
    m=bpy.data.materials.new("GroupProbe");m.use_nodes=True; N=m.node_tree.nodes; L=m.node_tree.links;N.clear()
    t=bpy.data.node_groups.new("OpenPBR", "ShaderNodeTree")
    t.interface.new_socket(name="ColorIn", in_out="INPUT",socket_type="NodeSocketColor")
    t.interface.new_socket(name="RoughIn", in_out="INPUT",socket_type="NodeSocketFloat")
    t.interface.new_socket(name="Surface", in_out="OUTPUT",socket_type="NodeSocketShader")
    gi=t.nodes.new("NodeGroupInput");go=t.nodes.new("NodeGroupOutput");p=t.nodes.new("ShaderNodeBsdfPrincipled")
    t.links.new(gi.outputs["ColorIn"],p.inputs["Base Color"]);t.links.new(gi.outputs["RoughIn"],p.inputs["Roughness"]);t.links.new(p.outputs["BSDF"],go.inputs["Surface"])
    mt=N.new("ShaderNodeGroup");mt.node_tree=t;mt.inputs["RoughIn"].default_value=.375
    dst=N.new("ShaderNodeOutputMaterial");L.new(mt.outputs["Surface"],dst.inputs["Surface"])
    img=N.new("ShaderNodeTexImage")
    source=out/'source_textures'/'Jacket.png'
    img.image=bpy.data.images.load(str(source));img.image.colorspace_settings.name='sRGB';L.new(img.outputs["Color"],mt.inputs["ColorIn"])
    rec,notes=analyse_material(m,[('UVMap','UVMap')],lambda img:'textures/test.png',strict=True)
    assert rec["textures"]["base_color"]=={"path":"textures/test.png","channel":"rgb","color_space":"sRGB"} and rec["roughness"]==.375 and not notes,(rec,notes)
    r={"passed":True,"blender":bpy.app.version_string,"base_color":rec["textures"]["base_color"],"roughness":rec["roughness"],"warnings":notes}
except BaseException:
    r={"passed":False,"error":traceback.format_exc()}
(out/"group-readback.json").write_text(json.dumps(r,indent=2))
