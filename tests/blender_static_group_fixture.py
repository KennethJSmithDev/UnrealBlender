"""Tiny native Blender proof for nested static group channel baking.

Use the registered Blender headless launcher with autoexec disabled and
--python-exit-code 1 -P this_file -- NEW_RECEIPT.json. All generated images
and bundles are temporary; only the JSON result persists.
"""
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import traceback

sys.path.insert(0,str(Path(__file__).resolve().parent))
import blender_mapping_fixture as oracle


def run(folder):
    import bpy
    assert bpy.app.background
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"blender_addon"))
    from blender_ue_bridge import export_bundle
    from blender_ue_bridge.pbr_export import UnsupportedGraph
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add()
    obj=bpy.context.object
    mat=bpy.data.materials.new("NestedStaticOracle")
    mat.use_nodes=True
    obj.data.materials.append(mat)
    root=mat.node_tree
    shader=next(node for node in root.nodes if node.type=="BSDF_PRINCIPLED")
    uv=root.nodes.new("ShaderNodeTexCoord")
    n=32
    src=folder/"generated-linear.png"
    oracle.make_ramp(src,n)
    original=src.read_bytes()
    image=bpy.data.images.load(str(src))
    image.colorspace_settings.name="Non-Color"
    def group(name):
        tree=bpy.data.node_groups.new(name,"ShaderNodeTree")
        tree.interface.new_socket(name="UV",in_out="INPUT",socket_type="NodeSocketVector")
        tint=tree.interface.new_socket(name="Tint",in_out="INPUT",socket_type="NodeSocketColor")
        tint.default_value=(.1,.2,.3,1)
        tree.interface.new_socket(name="Color",in_out="OUTPUT",socket_type="NodeSocketColor")
        group_in=tree.nodes.new("NodeGroupInput")
        group_out=tree.nodes.new("NodeGroupOutput")
        return tree,group_in,group_out
    inner,ingress,egress=group("InnerStatic")
    mapping=inner.nodes.new("ShaderNodeMapping")
    mapping.inputs["Location"].default_value=(.75,.15,0)
    mapping.inputs["Rotation"].default_value=(0,0,math.pi/2)
    mapping.inputs["Scale"].default_value=(.6,.5,1.)
    tex=inner.nodes.new("ShaderNodeTexImage")
    tex.image=image
    mix=inner.nodes.new("ShaderNodeMix")
    mix.data_type="RGBA";mix.blend_type="MIX";mix.factor_mode="UNIFORM"
    inputs={port.identifier:port for port in mix.inputs}
    outputs={port.identifier:port for port in mix.outputs}
    inputs["Factor_Float"].default_value=.5
    inner.links.new(ingress.outputs["UV"],mapping.inputs["Vector"])
    inner.links.new(mapping.outputs["Vector"],tex.inputs["Vector"])
    inner.links.new(tex.outputs["Color"],inputs["A_Color"])
    inner.links.new(ingress.outputs["Tint"],inputs["B_Color"])
    inner.links.new(outputs["Result_Color"],egress.inputs["Color"])
    outer,outer_in,outer_out=group("OuterStatic")
    instance=outer.nodes.new("ShaderNodeGroup")
    instance.node_tree=inner
    outer.links.new(outer_in.outputs["UV"],instance.inputs["UV"])
    outer.links.new(outer_in.outputs["Tint"],instance.inputs["Tint"])
    outer.links.new(instance.outputs["Color"],outer_out.inputs["Color"])
    wrapper=root.nodes.new("ShaderNodeGroup")
    wrapper.node_tree=outer
    tint=(.25,.5,.75,1)
    wrapper.inputs["Tint"].default_value=tint
    root.links.new(uv.outputs["UV"],wrapper.inputs["UV"])
    root.links.new(wrapper.outputs["Color"],shader.inputs["Base Color"])
    def state():
        datablocks=tuple(tuple(sorted(item.name for item in getattr(bpy.data,key)))
                         for key in ("objects","meshes","images","materials","scenes","node_groups"))
        graphs=tuple(tuple(sorted((l.from_node.name,l.from_socket.identifier,
                                   l.to_node.name,l.to_socket.identifier) for l in tree.links))
                     for tree in (root,outer,inner))
        return datablocks,graphs
    before=state()
    negatives={}
    def reject(name,bake=True):
        dest=folder/name
        try: export_bundle(bpy.context,dest,bake_procedural=bake,bake_resolution=n)
        except UnsupportedGraph as exc: negatives[name]=str(exc)
        else: raise AssertionError("expected rejection: "+name)
        assert not dest.exists()
    reject("strict_group_without_bake",False)
    results=[]; maximum_error=0
    for i in (0,1):
        dest=folder/str(i)
        manifest=export_bundle(bpy.context,dest,bake_procedural=True,bake_resolution=n)
        desc=manifest["materials"][0]["textures"]["base_color"]
        assert (desc["color_space"],desc["addressing"],desc["channel"])==("sRGB","clamp","rgb")
        data=(dest/desc["path"]).read_bytes()
        sample=oracle.output_pixels(data,n)
        for y in range(n):
            for x in range(n):
                u,v=(x+.5)/n,(y+.5)/n
                source=(.75-.5*v,.15+.6*u,64/255)
                expected=[oracle.s8((a+b)*.5) for a,b in zip(source,tint[:3])]+[255]
                maximum_error=max(maximum_error,max(abs(a-b) for a,b in zip(expected,sample(x,y))))
        assert state()==before and src.read_bytes()==original
        assert tuple(wrapper.inputs["Tint"].default_value)==tint
        results.append((manifest,hashlib.sha256(data).hexdigest()))
    assert maximum_error<=2,maximum_error
    assert results[0]==results[1]
    # A disconnected unsupported node still makes the nested group ineligible.
    bad=inner.nodes.new("ShaderNodeTexWave")
    reject("unsupported_group_node")
    inner.nodes.remove(bad)
    root.links.new(uv.outputs["Generated"],wrapper.inputs["UV"])
    reject("non_uv_group_input")
    assert "UV" in negatives["non_uv_group_input"]
    assert src.read_bytes()==original
    return {"passed":True,"blender":bpy.app.version_string,"nested_group_depth":2,
            "pixels_per_run":n*n,"runs":2,"max_srgb8_error":maximum_error,
            "png_sha256":results[0][1],"repeat_identical":True,"source_and_group_links_preserved":True,
            "negative_results":negatives,"limits":"Top-level Principled with static whitelisted nested groups; native Blender bake only. Group-wrapped BSDF, arbitrary shader nodes and repeat periodicity remain unqualified."}


if __name__=="__main__":
    receipt=Path(sys.argv[sys.argv.index("--")+1])
    try:
        with tempfile.TemporaryDirectory() as temp: result=run(Path(temp))
    except Exception:
        result={"passed":False,"error":traceback.format_exc()}
    with receipt.open("x",encoding="utf-8") as handle:json.dump(result,handle,indent=2)
    print("STATIC_GROUP_ORACLE "+json.dumps(result))
    if not result["passed"]: raise RuntimeError(result["error"])
