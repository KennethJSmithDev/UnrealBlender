"""Run inside UnrealEditor-Cmd using -run=pythonscript -script=this_file."""
import json, os, sys, traceback, time
from pathlib import Path
import unreal as u
q=Path(__file__).resolve().parent
src=Path(os.environ.get("BRIDGE_QUAL_BUNDLE",str(q/"live01"/"BridgeVest.uebridge"))).resolve()
loc=Path(os.environ.get("BRIDGE_QUAL_RESULT",str(q/"live01"/"ue-result.json"))).resolve()
dest=os.environ.get("BRIDGE_QUAL_ASSETS","/Game/Qualification01")
begin=time.perf_counter()
def prop(obj,name): return obj.get_editor_property(name)
def run():
    import blender_ue_bridge as bridge
    before={"engine":u.SystemLibrary.get_engine_version(),"null_rhi":("-nullrhi" in u.SystemLibrary.get_command_line().lower())}
    r=bridge.import_bundle(str(src/"manifest.json"),destination=dest)
    second=bridge.import_bundle(str(src/"manifest.json"),destination=dest)
    assert second["state"]=="already_imported" and second["digest"]==r["digest"],second
    mesh_table={}
    for path,names in r["mesh_slots"].items():
        m=u.load_asset(path)
        assert isinstance(m,u.SkeletalMesh),"Expected skeletal mesh, not a static fallback"
        skel=prop(m,"skeleton");assert skel is not None
        mesh_table[m.get_name()]={"slots":names,"skeleton":skel.get_name()}
        assert names==["Jacket","Trim"],names
        if hasattr(u,"SkeletalMeshEditorSubsystem"):
            sm=u.get_editor_subsystem(u.SkeletalMeshEditorSubsystem)
            if hasattr(sm,"get_num_lods"): mesh_table[m.get_name()]["lods"]=sm.get_num_lods(m)
        component=u.SkeletalMeshComponent()
        component.set_skinned_asset_and_update(m,True)
        bones=[str(component.get_bone_name(i)) for i in range(component.get_num_bones())]
        assert {"Root","Upper"} <= set(bones),bones
        mesh_table[m.get_name()]["bones"]=bones
        assert str(component.get_parent_bone("Upper"))=="Root"
        mesh_table[m.get_name()]["upper_parent"]="Root"
    materials={}
    mel=u.MaterialEditingLibrary
    for name,path in r["materials"].items():
        mat=u.load_asset(path)
        assert isinstance(mat,u.Material)
        ports={}
        for attr in ["MP_BASE_COLOR","MP_METALLIC","MP_ROUGHNESS","MP_EMISSIVE_COLOR","MP_NORMAL"]:
            if name=="Trim" and attr=="MP_NORMAL":continue
            p=getattr(u.MaterialProperty,attr)
            # Stock material expression read-back when available; importer separately checks while authoring.
            if hasattr(mel,"get_material_property_input_node"):
                node=mel.get_material_property_input_node(mat,p)
                assert node is not None,f"{name}:{attr} not wired"
                ports[attr]={"node":node.get_class().get_name(),"output":str(mel.get_material_property_input_node_output_name(mat,p))}
                expected={"MP_BASE_COLOR":"RGB","MP_ROUGHNESS":"G","MP_METALLIC":"B","MP_NORMAL":"RGB"}
                if name=="Jacket" and attr in expected:
                    assert ports[attr]["output"].upper()==expected[attr],ports
                if name=="Trim" and attr in {"MP_ROUGHNESS","MP_METALLIC"}:
                    value=float(prop(node,"r"))
                    assert abs(value-({"MP_ROUGHNESS":.36,"MP_METALLIC":.75}[attr]))<1e-5
                    ports[attr]["value"]=value
        source=next(x for x in json.loads((src/"manifest.json").read_text())["materials"] if x["name"]==name)
        if source["opacity"] < 1:
            assert prop(mat,"blend_mode")==u.BlendMode.BLEND_TRANSLUCENT
            opacity_node=mel.get_material_property_input_node(mat,u.MaterialProperty.MP_OPACITY)
            value=float(prop(opacity_node,"r"))
            assert abs(source["opacity"]-value)<1e-5
            ports["opacity"]={"value":value,"blend_mode":str(prop(mat,"blend_mode"))}
        if hasattr(mel, "get_material_error_expressions"):
            errors=mel.get_material_error_expressions(mat)
            assert not errors,errors
            ports["expression_error_count"]=len(errors)
        if hasattr(mel, "get_statistics"):
            stats=mel.get_statistics(mat)
            ports["compiled_shader_stats"]={k:int(prop(stats,k)) for k in ["num_vertex_shader_instructions","num_pixel_shader_instructions","num_samplers"]}
        materials[name]=ports
    texts=[]
    for path in r["textures"]:
        tex=u.load_asset(path);assert isinstance(tex,u.Texture2D)
        texts.append({"name":tex.get_name(),"sRGB":bool(prop(tex,"srgb")),"compression":str(prop(tex,"compression_settings")),"flip_green":bool(prop(tex,"flip_green_channel"))})
    assert len(texts)==3 and sum(t["sRGB"] for t in texts)==1 and sum(t["flip_green"] for t in texts)==1,texts
    return {**before,"passed":True,"import":r["state"],"repeat":second["state"],"source_digest":r["digest"],"meshes":mesh_table,"materials":materials,"textures":texts,"warnings":r["warnings"],"asset_count":len(r["assets"]),"duration_seconds":round(time.perf_counter()-begin,2)}
try:
    result=run()
except BaseException:
    result={"passed":False,"error":traceback.format_exc(),"engine":u.SystemLibrary.get_engine_version()}
    loc.write_text(json.dumps(result,indent=2),encoding="utf8");u.log_error(result["error"])
    raise
loc.write_text(json.dumps(result,indent=2),encoding="utf8")
u.log("BRIDGE_QUAL_OK")
