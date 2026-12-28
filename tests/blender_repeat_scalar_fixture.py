"""Synthetic native Blender oracle for periodic UV0 color-to-luminance.

Run with --background --factory-startup --disable-autoexec -t 2
--python-exit-code 1 -P this_file -- NEW_RECEIPT.json.
No external assets, saved scenes, or retained intermediate bundles.
"""
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import traceback
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_mapping_fixture import output_pixels, chunk

N = 32


def texel(x, y):
    # Use opaque non-gray sRGB source bytes and a discontinuity at each seam.
    return ((37*x+19*y+23)%256, (11*x+43*y+67)%256, (91*x+5*y+149)%256)


def linear(v):
    v /= 255
    return v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4


def luminance(x, y):
    r, g, b = (linear(v) for v in texel(x%N, y%N))
    return .2126*r + .7152*g + .0722*b


def interpolate(sample, u, v):
    """Independent period-one bilinear filtering in texel-center coordinates."""
    x, y = u*N-.5, v*N-.5
    x0, y0 = math.floor(x), math.floor(y)
    dx, dy = x-x0, y-y0
    return sum(wx*wy*sample((x0+i)%N,(y0+j)%N)
               for i,wx in ((0,1-dx),(1,dx)) for j,wy in ((0,1-dy),(1,dy)))


def run(folder, bundle=None):
    import bpy
    addon = Path(__file__).resolve().parents[1]/"blender_addon"
    sys.path.insert(0, str(addon))
    from blender_ue_bridge import export_bundle
    from blender_ue_bridge.pbr_export import UnsupportedGraph
    assert bpy.app.background
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.object
    mesh = obj.data
    layer = mesh.uv_layers[0]
    values = [(-1.25,-.5),(1.75,-.5),(1.75,2.5),(-1.25,2.5)]
    for loop, uv in zip(layer.data,values):
        loop.uv = uv
    expected_domain = tuple(tuple(loop.uv) for loop in layer.data)
    mat = bpy.data.materials.new("RepeatScalarOracle")
    mat.use_nodes = True
    obj.data.materials.append(mat)
    tree = mat.node_tree
    shader = next(node for node in tree.nodes if node.type=="BSDF_PRINCIPLED")
    source = tree.nodes.new("ShaderNodeTexImage")
    uv = tree.nodes.new("ShaderNodeTexCoord")
    tree.links.new(uv.outputs["UV"], source.inputs["Vector"])
    source_path = folder/"synthetic-srgb.png"
    source_rows = [b"\0"+b"".join(bytes((*texel(x,y),255)) for x in range(N))
                   for y in reversed(range(N))]
    source_path.write_bytes(b"\x89PNG\r\n\x1a\n"
        +chunk(b"IHDR",struct.pack(">IIBBBBB",N,N,8,6,0,0,0))
        +chunk(b"sRGB",b"\0")+chunk(b"IDAT",zlib.compress(b"".join(source_rows)))+chunk(b"IEND",b""))
    original = source_path.read_bytes()
    source.image = bpy.data.images.load(str(source_path))
    source.image.colorspace_settings.name = "sRGB"
    tree.links.new(source.outputs["Color"], shader.inputs["Roughness"])
    def state():
        return tuple(tuple(sorted(item.name for item in getattr(bpy.data,key)))
                     for key in ("objects","meshes","images","materials","scenes"))
    before = state()
    negatives = {}
    def reject(name, bake):
        dest=folder/name
        try: export_bundle(bpy.context,dest,bake_procedural=bake,bake_resolution=N)
        except UnsupportedGraph as exc: negatives[name]=str(exc)
        else: raise AssertionError("expected rejection: "+name)
        assert not dest.exists()
    reject("strict_no_bake",False)
    outcomes=[]
    error=0.
    seam_error=0.
    seams = [(-1.001,.3),(.999,.3),(1.001,.3),(.001,.3),(.3,-.001),(.3,.999),
             (.3,1.001),(.3,.001),(2.17,-3.6),(-2.8,4.2),(-.001,-.001),(.999,.999)]
    for index in range(2):
        dest=folder/str(index)
        manifest = export_bundle(bpy.context,dest,bake_procedural=True,bake_resolution=N)
        desc = manifest["materials"][0]["textures"]["roughness"]
        assert (desc["channel"],desc["color_space"],desc["addressing"])==("r","Linear","wrap"),desc
        assert any("periodic scene-linear luminance" in w for w in manifest["warnings"])
        data=(dest/desc["path"]).read_bytes()
        sample=output_pixels(data,N)
        for y in range(N):
            for x in range(N):
                expected=round(255*luminance(x,y))
                pixel=sample(x,y)
                assert pixel[:3]==bytes([pixel[0]])*3 and pixel[3]==255
                error=max(error,abs(pixel[0]-expected))
        for u,v in seams:
            actual=interpolate(lambda x,y: sample(x,y)[0],u,v)
            expected=255*interpolate(luminance,u,v)
            seam_error=max(seam_error,abs(actual-expected))
        assert before==state() and original==source_path.read_bytes()
        assert tuple(tuple(loop.uv) for loop in layer.data)==expected_domain
        outcomes.append((manifest,hashlib.sha256(data).hexdigest()))
    assert outcomes[0]==outcomes[1]
    assert error<=2,("texel error",error)
    assert seam_error<=2,("seam error",seam_error)

    # A preceding valid repeated channel must not make a later nonperiodic
    # graph eligible for these tiled UVs. Metallic is analyzed before Roughness.
    tree.links.new(source.outputs["Color"], shader.inputs["Metallic"])
    noise=tree.nodes.new("ShaderNodeTexNoise")
    tree.links.new(uv.outputs["UV"],noise.inputs["Vector"])
    tree.links.new(noise.outputs["Fac"],shader.inputs["Roughness"])
    reject("mixed_repeat_then_nonperiodic",True)
    assert "[0,1]" in negatives["mixed_repeat_then_nonperiodic"]
    assert original==source_path.read_bytes()
    receipt={"passed":True,"blender":bpy.app.version_string,"resolution":[N,N],
            "tiled_uv_bounds":[[-1.25,-.5],[1.75,2.5]],"runs":2,"texels_per_run":N*N,
            "seam_samples_per_run":len(seams),"max_linear8_texel_error":error,
            "max_linear8_repeat_seam_error":seam_error,"png_sha256":outcomes[0][1],
            "repeat_identical_and_source_unchanged":True,"rejections":negatives,
            "limits":"Actual native Blender bake pixels; analytic repeat sampling, not engine renderer or mip fidelity."}
    if bundle is not None:
        if bundle.exists():
            raise ValueError("choose a new bundle directory")
        shutil.copytree(folder/"0",bundle)
        receipt["retained_bundle_manifest_sha256"]=hashlib.sha256((bundle/"manifest.json").read_bytes()).hexdigest()
    return receipt


if __name__=="__main__":
    args=sys.argv[sys.argv.index("--")+1:]
    receipt=Path(args[0])
    bundle=Path(args[1]) if len(args)>1 else None
    try:
        with tempfile.TemporaryDirectory() as temp:
            result=run(Path(temp),bundle)
    except Exception:
        result={"passed":False,"error":traceback.format_exc()}
    with receipt.open("x",encoding="utf-8") as target:
        json.dump(result,target,indent=2)
    print("REPEAT_SCALAR_ORACLE "+json.dumps(result))
    if not result["passed"]:
        raise RuntimeError(result["error"])
