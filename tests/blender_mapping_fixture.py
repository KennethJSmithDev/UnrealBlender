"""Headless UV0 POINT Mapping bake oracle. Synthetic inputs only; no saved assets.

blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P tests/blender_mapping_fixture.py
"""
from pathlib import Path
import hashlib
import json
import math
import struct
import sys
import tempfile
import zlib


def chunk(name, data):
    return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data))


def make_ramp(path, n):
    # Linear data texels store source UV in R,G. PNG rows start at the top.
    rows=[]
    for y in reversed(range(n)):
        rows.append(b"\0"+b"".join(bytes((round(255*(x+.5)/n), round(255*(y+.5)/n),64,255)) for x in range(n)))
    path.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",n,n,8,6,0,0,0))
                     +chunk(b"IDAT",zlib.compress(b"".join(rows)))+chunk(b"IEND",b""))


def output_pixels(data, n):
    offset=8; blocks=[]
    while offset<len(data):
        size,kind=struct.unpack(">I4s",data[offset:offset+8])
        if kind==b"IDAT":
            blocks.append(data[offset+8:offset+8+size])
        offset+=size+12
    raw=zlib.decompress(b"".join(blocks))
    assert len(raw)==(4*n+1)*n and all(raw[y*(4*n+1)]==0 for y in range(n))
    return lambda x,y: raw[(n-1-y)*(4*n+1)+1+x*4:][:4]


def s8(v):
    return round(255*(12.92*v if v<=.0031308 else 1.055*v**(1/2.4)-.055))


def run():
    import bpy
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"blender_addon"))
    from blender_ue_bridge import export_bundle
    from blender_ue_bridge.pbr_export import UnsupportedGraph
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add()
    obj=bpy.context.object
    mat=bpy.data.materials.new("MappingOracle"); mat.use_nodes=True
    obj.data.materials.append(mat)
    tree=mat.node_tree; nodes=tree.nodes
    shader=next(node for node in nodes if node.type=="BSDF_PRINCIPLED")
    uv=nodes.new("ShaderNodeTexCoord")
    mapping=nodes.new("ShaderNodeMapping")
    mapping.vector_type="POINT"
    mapping.inputs["Location"].default_value=(.75,.15,0)
    mapping.inputs["Rotation"].default_value=(0,0,math.pi/2)
    mapping.inputs["Scale"].default_value=(.6,.5,1)
    tex=nodes.new("ShaderNodeTexImage")
    tree.links.new(uv.outputs["UV"],mapping.inputs["Vector"])
    tree.links.new(mapping.outputs["Vector"],tex.inputs["Vector"])
    tree.links.new(tex.outputs["Color"],shader.inputs["Base Color"])
    n=32
    with tempfile.TemporaryDirectory() as temp:
        folder=Path(temp); src=folder/"linear-gradient.png"; make_ramp(src,n)
        original=src.read_bytes()
        tex.image=bpy.data.images.load(str(src)); tex.image.colorspace_settings.name="Non-Color"
        keys=("objects","meshes","images","materials","scenes")
        def snapshot():
            return tuple(tuple(sorted(item.name for item in getattr(bpy.data,key))) for key in keys)
        before=snapshot()
        for enable_bake,badmode in [(False,False),(True,True)]:
            mapping.vector_type="NORMAL" if badmode else "POINT"
            dest=folder/("negative-normal" if badmode else "negative-default")
            try: export_bundle(bpy.context,dest,bake_procedural=enable_bake,bake_resolution=n)
            except UnsupportedGraph: pass
            else: raise AssertionError("expected unsupported graph to reject")
            assert not dest.exists()
        mapping.vector_type="POINT"
        outcomes=[]; max_error=0
        for i in range(2):
            dest=folder/str(i)
            manifest=export_bundle(bpy.context,dest,bake_procedural=True,bake_resolution=n)
            rec=manifest["materials"][0]["textures"]["base_color"]
            assert (rec["color_space"],rec["addressing"])==("sRGB","clamp")
            data=(dest/rec["path"]).read_bytes()
            sample=output_pixels(data,n)
            for y in range(n):
                for x in range(n):
                    u,v=(x+.5)/n,(y+.5)/n
                    # Blender POINT is scale, then rotate, then translate.
                    expected=[s8(.75-.5*v),s8(.15+.6*u),s8(64/255),255]
                    err=max(abs(b-a) for a,b in zip(expected,sample(x,y)))
                    max_error=max(err,max_error)
            outcomes.append((manifest,hashlib.sha256(data).hexdigest()))
            assert src.read_bytes()==original and before==snapshot()
        # Allow source 8-bit quantization and the bake raster sampler.
        assert max_error<=2, max_error
        assert outcomes[0]==outcomes[1]
        return {"passed":True,"blender":bpy.app.version_string,"pixels_per_run":n*n,
                "runs":2,"max_srgb8_error":max_error,"sha256":outcomes[0][1],"strict_rejections":2}


if __name__=="__main__":
    import traceback
    receipt=Path(sys.argv[sys.argv.index("--")+1]) if "--" in sys.argv else None
    try:
        result=run()
    except Exception:
        result={"passed":False,"error":traceback.format_exc()}
    if receipt is not None:
        with receipt.open("x",encoding="utf-8") as handle: json.dump(result,handle,indent=2)
    print("MAPPING_ORACLE "+json.dumps(result))
    if not result["passed"]: raise RuntimeError(result["error"])
