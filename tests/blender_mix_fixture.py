"""Native UV0 POINT Mapping persistence and uniform RGBA MIX oracle.

Run with factory startup, background, disabled autoexec, and a NEW output dir:
  blender-launcher.exe --background --factory-startup --disable-autoexec -t 2
      --python-exit-code 1 -P tests/blender_mix_fixture.py -- OUTPUT_DIR

All pixels and geometry are generated; no private inputs. Only the Mapping
fixture and its bundle persist for the separate native Unreal qualification.
Transient Mix bundles are deleted after their pixel oracles.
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


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main(folder):
    import bpy
    addon=Path(__file__).resolve().parents[1]/"blender_addon"
    sys.path.insert(0,str(addon))
    from blender_ue_bridge import export_bundle
    from blender_ue_bridge.pbr_export import UnsupportedGraph
    bpy.ops.wm.read_factory_settings(use_empty=True)
    assert bpy.app.background
    bpy.ops.mesh.primitive_plane_add()
    obj=bpy.context.object
    mat=bpy.data.materials.new("MappingOracle")
    mat.use_nodes=True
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
    keys=("objects","meshes","images","materials","scenes")
    def snapshot():
        return tuple(tuple(sorted(item.name for item in getattr(bpy.data,key))) for key in keys)

    with tempfile.TemporaryDirectory() as temp:
        temp=Path(temp); src=temp/"linear-gradient.png"; oracle.make_ramp(src,n)
        source_hash=sha(src)
        tex.image=bpy.data.images.load(str(src))
        tex.image.colorspace_settings.name="Non-Color"
        tex.image.pack()
        original=folder/"point-mapping.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(original),compress=True)
        blend_hash=sha(original); before=snapshot()
        dest=folder/"mapping.uebridge"
        manifest=export_bundle(bpy.context,dest,bake_procedural=True,bake_resolution=n)
        rec=manifest["materials"][0]["textures"]["base_color"]
        png=dest/rec["path"]; mapped_hash=sha(png)
        assert mapped_hash=="763f208e009e521c66db69f89a27f5b088ab10ab9b7e75d5b9bba9bb60d2a87d",mapped_hash
        assert before==snapshot() and blend_hash==sha(original)
        manifest_path=dest/"manifest.json"
        mapping_record={
            "case":"Synthetic_POINT_Mapping",
            "source_scope":"whole",
            "original_blend":str(original),
            "original_sha256":blend_hash,
            "manifest":str(manifest_path),
            "manifest_sha256":sha(manifest_path),
            "png_sha256":mapped_hash,
            "limitation":"Whole synthetic plane only; packed linear UV gradient with static POINT Mapping; opt-in 32x32 snapshot, not arbitrary material equivalence.",
        }
        print("MAPPING_FIXTURE_OK "+json.dumps(mapping_record))

        # The saved source stays Mapping-only. No additional Blender save.
        mix=nodes.new("ShaderNodeMix")
        mix.data_type="RGBA";mix.blend_type="MIX";mix.factor_mode="UNIFORM"
        by_id={s.identifier:s for s in mix.inputs}
        out_by_id={s.identifier:s for s in mix.outputs}
        factor=by_id["Factor_Float"]; a=by_id["A_Color"]; b=by_id["B_Color"]
        tree.links.new(tex.outputs["Color"],a)
        b.default_value=(.25,.5,.75,1.)
        tree.links.new(out_by_id["Result_Color"],shader.inputs["Base Color"])
        before=snapshot(); proofs=[]
        for idx,f in enumerate((0.,.5,1.)):
            factor.default_value=f
            out=temp/("mix-"+str(idx))
            result=export_bundle(bpy.context,out,bake_procedural=True,bake_resolution=n)
            rec=result["materials"][0]["textures"]["base_color"]
            assert rec["addressing"]=="clamp" and rec["color_space"]=="sRGB"
            data=(out/rec["path"]).read_bytes()
            sample=oracle.output_pixels(data,n)
            max_error=0
            for y in range(n):
                for x in range(n):
                    u,v=(x+.5)/n,(y+.5)/n
                    expected_a=(.75-.5*v,.15+.6*u,64/255)
                    expected_b=(.25,.5,.75)
                    expected=[oracle.s8((1-f)*pa+f*pb) for pa,pb in zip(expected_a,expected_b)]+[255]
                    max_error=max(max_error,max(abs(pa-pb) for pa,pb in zip(expected,sample(x,y))))
            assert max_error<=2,(f,max_error)
            assert before==snapshot() and source_hash==sha(src) and blend_hash==sha(original)
            proofs.append({"factor":f,"pixels":n*n,"max_srgb8_error":max_error,
                           "sha256":hashlib.sha256(data).hexdigest()})
        assert proofs[0]["sha256"]==mapped_hash
        negatives={}
        def reject(name,bake=True):
            dest=temp/name
            try: export_bundle(bpy.context,dest,bake_procedural=bake,bake_resolution=n)
            except UnsupportedGraph as exc: negatives[name]=str(exc)
            else: raise AssertionError("expected rejection: "+name)
            assert not dest.exists()
        reject("strict-no-bake",False)
        mix.blend_type="MULTIPLY";reject("unsupported-blend")
        mix.blend_type="MIX";mix.data_type="FLOAT"
        tree.links.new(out_by_id["Result_Float"],shader.inputs["Base Color"])
        reject("unsupported-data")
        assert blend_hash==sha(original) and source_hash==sha(src)
        assert len({r["sha256"] for r in proofs})==3
        return {"passed":True,"blender":bpy.app.version_string,"mapping":mapping_record,
                "rgba_mix":proofs,"negative_results":negatives,
                "candidate_source_sha256":sha(addon/"blender_ue_bridge"/"bake_channels.py")}


if __name__=="__main__":
    folder=Path(sys.argv[sys.argv.index("--")+1])
    folder.mkdir()
    receipt=folder/"receipt.json"
    try: result=main(folder)
    except Exception: result={"passed":False,"error":traceback.format_exc()}
    with receipt.open("x",encoding="utf-8") as handle: json.dump(result,handle,indent=2)
    print("MIX_ORACLE "+json.dumps(result))
    if not result["passed"]: raise RuntimeError(result["error"])
