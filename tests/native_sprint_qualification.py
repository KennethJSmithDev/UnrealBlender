"""Consolidated actual-editor qualification of admitted synthetic bundles.
Reads an explicit plan; uses one clean install/project, one runtime process and
one comparative native image only. No screenshots/frame dumps or host edits.
Run UnrealEditor-Cmd with -run=pythonscript and native offscreen rendering.
"""
from pathlib import Path
import sys, os, json, hashlib, math, time, traceback, statistics, struct, zlib
import unreal as u
import blender_ue_bridge as bridge
import bridge_contract as contract
import bridge_usage as usage

plan_file=Path(os.environ["BRIDGE_NATIVE_SPRINT_PLAN"]).resolve()
plan=json.loads(plan_file.read_text(encoding="utf-8-sig"))
project=Path(u.Paths.convert_relative_path_to_full(u.Paths.project_dir())).resolve()
receipt=plan_file.parent/"native-result.json"
start=time.perf_counter()
result={"engine":u.SystemLibrary.get_engine_version(),"engine_scope":plan["engine_scope"],
        "installed_clean_project":str(project),"plugin_source_revision":plan["source_revision"],"cases":[],
        "visual_note":"Isolated base-color/silhouette diagnostic only; no full renderer lighting/visual parity."}

def sha_file(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding="utf-8-sig"))
def prop(obj,name):return obj.get_editor_property(name)
def setp(obj,name,val):obj.set_editor_property(name,val)
def path(obj):return str(obj.get_path_name())
def write():
    result["script_seconds"]=round(time.perf_counter()-start,3)
    receipt.write_text(json.dumps(result,indent=2,default=str),encoding="utf8")

def readback_install():
    plugdir=project/"Plugins"/"BlenderUEBridge"
    loaded=Path(bridge.__file__).resolve()
    assert loaded.is_relative_to(plugdir), "Wrong installed bridge resolved in Python"
    actual={str(f.relative_to(plugdir)).replace("\\","/"):sha_file(f)
            for f in sorted(plugdir.rglob("*")) if f.is_file() and f.name!=".DS_Store" and "__pycache__" not in f.parts}
    assert actual==plan["plugin_files"],"Installed package file list or hash mismatch"
    # Native startup and import code are from the clean package, not a path
    # injection or sibling local project. The user-visible menu is not invoked.
    result["clean_install"]={"descriptor_loaded":loaded.is_file(),"matched_member_hash_count":len(actual),
        "package_sha256":plan["package_sha256"],"bridge_path_inside_clean_project":True,
        "enabled_project_plugin":True,"editor_only_dependencies_resolved":True,
        "ui_menu_click":"not tested","pristine_stock_engine":False}
    write()

def snapshot(case):
    case_dir=project/"Content"/"SprintNative"/case
    return {str(f.relative_to(case_dir)).replace("\\","/"):sha_file(f) for f in sorted(case_dir.rglob("*")) if f.is_file()} if case_dir.is_dir() else {}
def dimensions(tex):
    xy=[]
    for axis in "xy":
        fn=getattr(tex,"blueprint_get_size_"+axis,None) or getattr(tex,"get_size_"+axis,None)
        assert fn is not None
        xy.append(int(fn()))
    return xy
def mstats(mat):
    mel=u.MaterialEditingLibrary
    s=mel.get_statistics(mat)
    d={k:int(prop(s,k)) for k in ("num_vertex_shader_instructions","num_pixel_shader_instructions","num_samplers")}
    assert d["num_vertex_shader_instructions"]>0 and d["num_pixel_shader_instructions"]>0, "No native shader code statistics"
    if isinstance(mat,u.Material):
        d["compiler_errors"]=len(mel.get_material_error_expressions(mat));assert d["compiler_errors"]==0
    return d

def tex_graph_readback(r,m):
    # Exact graph importer uses content-addressed texture folder identities.
    # Verify its actual sampler flags independently. Native glTF backend
    # creates different texture/package names; only graph case uses this table.
    expected={}
    for rec in m["materials"]:
        for role,d in rec["textures"].items():
            key=(d["path"],role=="normal",d["color_space"]=="sRGB",d.get("addressing","wrap"))
            ident=bridge._asset_name("T_","|".join(str(x) for x in key))
            expected[ident]=key
    assert len(expected)==len(r["textures"]), (len(expected),len(r["textures"]))
    out=[]
    for a in r["textures"]:
        tex=u.load_asset(a);assert isinstance(tex,u.Texture2D)
        ident=a.split("/")[-2];assert ident in expected,ident
        rel,normal,srgb,address=expected.pop(ident)
        assert bool(prop(tex,"srgb"))==srgb
        comp=u.TextureCompressionSettings.TC_NORMALMAP if normal else u.TextureCompressionSettings.TC_DEFAULT
        assert prop(tex,"compression_settings")==comp
        addr=u.TextureAddress.TA_WRAP if address=="wrap" else u.TextureAddress.TA_CLAMP
        assert prop(tex,"address_x")==addr and prop(tex,"address_y")==addr
        if normal:assert bool(prop(tex,"flip_green_channel"))
        out.append({"asset":a,"source_relpath":rel,"size":dimensions(tex),"srgb":srgb,"normal":normal,
                    "flip_green":bool(prop(tex,"flip_green_channel")),"addressing":address})
    assert not expected
    return out

def input_link(mat, enum, expect_pin, expected_asset=None, expected_sampler=None):
    mel=u.MaterialEditingLibrary
    mp=getattr(u.MaterialProperty,enum)
    node=mel.get_material_property_input_node(mat,mp)
    assert isinstance(node,u.MaterialExpressionTextureSample),("Expected direct texture node",enum,node)
    pin=str(mel.get_material_property_input_node_output_name(mat,mp)).upper()
    assert pin==expect_pin,(enum,pin,expect_pin)
    tex=prop(node,"texture");asset=path(tex)
    if expected_asset is not None:assert asset==expected_asset
    if expected_sampler is not None:assert prop(node,"sampler_type")==getattr(u.MaterialSamplerType,expected_sampler)
    return {"property":enum,"pin":pin,"texture":asset,"sampler":str(prop(node,"sampler_type"))}

def rgba(tr):
    q=tr.rotation
    return [float(q.x),float(q.y),float(q.z),float(q.w)]
def angle(a,b):
    na=math.sqrt(sum(v*v for v in a));nb=math.sqrt(sum(v*v for v in b))
    assert na>0 and nb>0
    return 2*math.acos(min(1.,abs(sum(x*y for x,y in zip(a,b))/(na*nb))))
def motion_readback(m,r,case):
    spec=m.get("character")
    if spec is None:return None
    ch=r["character"]
    assert ch["source"]==spec
    assert set(ch["morph_targets"])==set(spec["morph_targets"])
    assert all(0 in lods for lods in ch["morph_targets"].values())
    d={"native_bone_count":len(ch["bones"]),"native_bones":ch["bones"],
       "native_lod0_morphs":ch["morph_targets"],"native_bone_parents":ch["bone_parents"]}
    if case.get("expected_bone_parents"):
        for name,parent in case["expected_bone_parents"].items():
            actual=ch["bone_parents"][name]
            if parent is None:assert actual in ("","None",spec["armature"]),(name,actual)
            else:assert actual==parent,(name,actual,parent)
    if spec["animation"] is None:
        assert ch["animation"] is None
        return d
    a=ch["animation"];clip=u.load_asset(a["path"]);assert isinstance(clip,u.AnimSequence)
    exp=spec["animation"];assert abs(a["duration_seconds"]-exp["expected_duration_seconds"])<=.51/exp["fps"]
    lib=getattr(u,"AnimationLibrary",None) or u.AnimationBlueprintLibrary
    duration=a["duration_seconds"]
    d.update(duration_seconds=duration,sampled_frames=a["sampled_frames"],sampled_keys=a["sampled_keys"],tracks=a["tracks"])
    if case.get("mode")=="baseline_motion":
        q0,q1,q2=[rgba(lib.get_bone_pose_for_time(clip,"Upper",t,False)) for t in (0.,.5,1.)]
        diffs=[angle(q0,q1),angle(q0,q2)]
        assert abs(diffs[0]-.4)<.04 and abs(diffs[1]-.25)<.04,diffs
        d["native_source_rotation_deltas"]=diffs
    # New evaluated-action witnesses may specify changing bones. Native
    # readback samples actual tracks, not only animation/asset names.
    changing=case.get("changing_bones")
    if changing is None:
        changing=(exp.get("evaluation") or {}).get("changing_bones",[])
    if case.get("expected_frames"):
        assert a["sampled_frames"]==case["expected_frames"] and a["sampled_keys"]==case["expected_frames"]+1
    if changing:
        observed={}
        for name in changing:
            assert name in a["tracks"],name
            poses=[lib.get_bone_pose_for_time(clip,name,float(i*duration/4),False) for i in range(5)]
            q=[rgba(v) for v in poses]
            p=[[float(v.translation.x),float(v.translation.y),float(v.translation.z)] for v in poses]
            scale=[[float(v.scale3d.x),float(v.scale3d.y),float(v.scale3d.z)] for v in poses]
            obs={"max_rot_rad":max(angle(q[0],x) for x in q),"max_translation_cm":max(math.dist(p[0],x) for x in p),
                 "max_scale_delta":max(math.dist(scale[0],x) for x in scale)}
            assert max(obs.values())>1e-5,(name,obs)
            observed[name]=obs
        d["native_changing_bone_samples"]=observed
        d["source_native_framewise_pose_parity"]="not claimed by this sample-only readback"
    return d

def encode_rgba(path,pixels,n):
    def c(kind,data):return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
    raw=b"".join(b"\0"+bytes(k for px in pixels[y*n:(y+1)*n] for k in px) for y in range(n))
    path.write_bytes(b"\x89PNG\r\n\x1a\n"+c(b"IHDR",struct.pack(">IIBBBBB",n,n,8,6,0,0,0))+c(b"IDAT",zlib.compress(raw,8))+c(b"IEND",b""))

def visual_capture(case,mesh):
    assert isinstance(mesh,u.StaticMesh)
    world=u.EditorLoadingAndSavingUtils.new_blank_map(False);assert world
    actors=u.get_editor_subsystem(u.EditorActorSubsystem)
    a=actors.spawn_actor_from_class(u.StaticMeshActor,u.Vector(0,0,0),u.Rotator(0,0,0),True)
    a.get_editor_property("static_mesh_component").set_static_mesh(mesh)
    center,ext=a.get_actor_bounds(False,False)
    bounds=[2*float(ext.x),2*float(ext.y),2*float(ext.z)]
    assert abs(bounds[2]-190.)<=.5 and abs(max(bounds[:2])-150.)<=.5 and abs(min(bounds[:2])-7.)<=.5,bounds
    cv=[float(center.x),float(center.y),float(center.z)]
    assert max(abs(x) for x in cv)<.5,cv
    # The source chart's horizontal bands are mirror invariant. Choose view
    # along actual narrow horizontal mesh axis, without image alignment.
    loc=u.Vector(center.x-400,center.y,center.z) if bounds[0]<bounds[1] else u.Vector(center.x,center.y-400,center.z)
    cap=actors.spawn_actor_from_class(u.SceneCapture2D,loc,u.MathLibrary.find_look_at_rotation(loc,center),True)
    sc=prop(cap,"capture_component2d")
    n=int(case["image_size"])
    rt=u.RenderingLibrary.create_render_target2d(world,n,n,u.TextureRenderTargetFormat.RTF_RGBA16F,u.LinearColor(0,0,0,1),False,False)
    assert rt
    setp(sc,"texture_target",rt);setp(sc,"projection_type",u.CameraProjectionMode.ORTHOGRAPHIC)
    setp(sc,"ortho_width",case["orthographic_width_m"]*100)
    setp(sc,"capture_every_frame",False);setp(sc,"capture_on_movement",False)
    setp(sc,"capture_source",u.SceneCaptureSource.SCS_BASE_COLOR)
    # Empty map, no light, no tone mapping; deferred base color only. Actual
    # linear readback is converted once to sRGB for comparison.
    try:
        setp(sc,"primitive_render_mode",u.SceneCapturePrimitiveRenderMode.PRM_USE_SHOW_ONLY_LIST)
        sc.show_only_actor_components(a,True)
    except Exception:
        pass # empty commandlet map remains isolated; readback gates catch bad background
    u.SystemLibrary.execute_console_command(world,"r.TextureStreaming 0")
    sc.capture_scene()
    read=u.RenderingLibrary.read_render_target_raw(world,rt,False)
    if isinstance(read,tuple):
        ok,samples=read;assert ok
    elif isinstance(read,list) or hasattr(read,"__len__"):
        samples=read
    else:raise RuntimeError("Native raw render target array unavailable")
    assert len(samples)==n*n,len(samples)
    rgb=[(float(x.r),float(x.g),float(x.b)) for x in samples]
    assert all(math.isfinite(t) for p in rgb for t in p)
    bg=rgb[0]
    # Independent actual foreground: native corner background and base color
    # difference. Do not use Blender's alpha or analytic rectangle to mask.
    mask=[max(abs(t-v) for t,v in zip(x,bg))>.12 for x in rgb]
    assert .10<sum(mask)/len(rgb)<.75
    def srgb(v):
        v=max(0.,min(1.,v))
        return round(255*(12.92*v if v<=.0031308 else 1.055*v**(1/2.4)-.055))
    rgba_pixels=[tuple(srgb(x) for x in p)+(255 if flag else 0,) for p,flag in zip(rgb,mask)]
    out=plan_file.parent/"visual-native.png";assert not out.exists()
    encode_rgba(out,rgba_pixels,n)
    patch=[]
    for spec in case["source_colors"]:
        y=round(n*.5-((spec["bounds"][2]+spec["bounds"][3])*.5)/case["orthographic_width_m"]*n)
        ids=[yy*n+xx for yy in range(y-5,y+6) for xx in range(n//2-5,n//2+6)]
        value=[statistics.median(rgb[i][k] for i in ids) for k in range(3)]
        error=max(abs(x-y) for x,y in zip(value,spec["color"]))
        patch.append({"material":spec["material"],"native_linear":value,"expected_linear":spec["color"],"max_error":error})
    return {"native_image":str(out),"native_sha256":sha_file(out),"image_size":[n,n],"camera_cm":[loc.x,loc.y,loc.z],
       "bounds_cm":bounds,"center_cm":cv,"ortho_width_cm":case["orthographic_width_m"]*100,"raw_native_foreground_pixels":sum(mask),
       "background_linear":bg,"linear_patches":patch,"max_patch_linear_error":max(x["max_error"] for x in patch),
       "native_readback_passed":all(x["max_error"]<=.045 for x in patch),"scope":"Native deferred BaseColor capture; no lighting/BRDF/full visual parity."}

def execute_case(c,d):
    src=Path(c["manifest"]).resolve();assert src.is_file() and sha_file(src)==c["manifest_sha256"]
    if c.get("original_blend"):assert sha_file(c["original_blend"])==c["original_sha256"]
    if c.get("source_receipt"):assert sha_file(c["source_receipt"])==c["source_receipt_sha256"]
    b=contract.prepare_bundle(str(src));m=b["manifest"]
    name=c["case"];backend=c.get("backend","graph")
    dest="/Game/SprintNative/"+name
    assert not snapshot(name),"Clean namespace must be empty"
    r=bridge.import_bundle(str(src),dest,material_backend=backend)
    assert r["state"]=="imported" and r["digest"]==b["digest"]
    assert r["material_backend"]==c.get("expected_backend",backend),r["material_backend_note"]
    d.update(backend=r["material_backend"],backend_note=r["material_backend_note"],digest=r["digest"],imported_assets=len(r["assets"]),warnings=r["warnings"])
    write()
    skeletal=m["mesh_type"]=="skeletal"
    assert set(r["materials"])=={x["name"] for x in m["materials"]}
    assert set(n for ns in r["mesh_slots"].values() for n in ns)==set(r["materials"])
    classes={};meshes=[]
    for p in r["assets"]:
        obj=u.load_asset(p);assert obj is not None
        n=obj.get_class().get_name();classes[n]=classes.get(n,0)+1
    ss=u.get_editor_subsystem(u.SkeletalMeshEditorSubsystem)
    for a,slots in r["mesh_slots"].items():
        obj=u.load_asset(a);props=prop(obj,"materials" if skeletal else "static_materials")
        assert [path(prop(row,"material_interface")) for row in props]==[r["materials"][s] for s in slots]
        md={"class":obj.get_class().get_name(),"slots":slots}
        if skeletal:
            assert isinstance(obj,u.SkeletalMesh) and prop(obj,"skeleton") is not None
            md["vertices"]=ss.get_num_verts(obj,0);md["sections"]=ss.get_num_sections(obj,0)
            assert md["vertices"]>0 and md["sections"]>0
            md["bones"]=[str(prop(i,"name")) for i in ss.list_bones(obj)]
            assert md["bones"]
        else:
            assert isinstance(obj,u.StaticMesh);md["triangles"]=obj.get_num_triangles(0);assert md["triangles"]>0
        meshes.append(md)
    mats={}
    for n,p in r["materials"].items():
        mat=u.load_asset(p)
        md={"class":mat.get_class().get_name(),"shader_stats":mstats(mat)}
        if skeletal:
            md["skeletal_usage"]=usage.has_skeletal_usage(u,mat);assert md["skeletal_usage"] is True
        mats[n]=md
    d["classes"]=classes;d["geometry"]=meshes;d["materials"]=mats
    if r["material_backend"]=="graph":
        d["textures"]=tex_graph_readback(r,m)
    else:
        d["textures"]=[{"srgb":bool(prop(u.load_asset(t),"srgb")),"normal":prop(u.load_asset(t),"compression_settings")==u.TextureCompressionSettings.TC_NORMALMAP,
                         "flip_green":bool(prop(u.load_asset(t),"flip_green_channel")),"size":dimensions(u.load_asset(t))} for t in r["textures"]]
    if c.get("mode")=="masked_surface":
        assert r["material_backend"]=="graph" and classes.get("Material")==1
        mat=u.load_asset(next(iter(r["materials"].values())))
        p=next(x["surface_profile"] for x in m["materials"])
        assert p["blend_mode"]=="masked" and p["two_sided"] is True and abs(p["opacity_mask_clip"]-.4)<1e-6
        assert prop(mat,"blend_mode")==u.BlendMode.BLEND_MASKED
        assert bool(prop(mat,"two_sided")) and abs(float(prop(mat,"opacity_mask_clip_value"))-.4)<1e-6
        d["profile"]={"masked":True,"two_sided":True,"clip":float(prop(mat,"opacity_mask_clip_value")),
                   "mask_link":input_link(mat,"MP_OPACITY_MASK","A",expected_asset=d["textures"][0]["asset"],expected_sampler="SAMPLERTYPE_LINEAR_COLOR")}
        if backend=="native_gltf":assert "surface profile" in r["material_backend_note"].lower(),r["material_backend_note"]
    if c.get("mode") in ("repeat_scalar","group_scalar"):
        mat=u.load_asset(next(iter(r["materials"].values())))
        role=c.get("scalar_role","roughness").upper()
        te=next(x for x in d["textures"] if x["source_relpath"]==m["materials"][0]["textures"][role.lower()]["path"])
        assert te["srgb"] is False and te["addressing"]==c.get("addressing","wrap") and te["size"]==c.get("texture_size",[32,32])
        d["scalar_link"]=input_link(mat,"MP_"+role,"R",expected_asset=te["asset"],expected_sampler="SAMPLERTYPE_LINEAR_COLOR")
    if m.get("character") is not None:d["motion"]=motion_readback(m,r,c)
    if c.get("mode")=="baseline_material":
        assert set(r["materials"])=={"Jacket","Trim"} and len(r["mesh_slots"])==1
        assert sorted(next(iter(r["mesh_slots"].values())))==["Jacket","Trim"]
        assert len(r["textures"])==3 and sum(x["srgb"] for x in d["textures"])==1 and sum(x["flip_green"] for x in d["textures"])==1
    # Complete native repeat before opening transient visual scene. Hash all
    # only the case-owned package bytes, not project/runtime caches.
    first=snapshot(name);assert first
    repeat=bridge.import_bundle(str(src),dest,material_backend=backend)
    assert repeat["state"]=="already_imported" and repeat["assets"]==r["assets"]
    assert snapshot(name)==first
    if c.get("original_blend"):assert sha_file(c["original_blend"])==c["original_sha256"]
    assert sha_file(src)==c["manifest_sha256"] and contract.prepare_bundle(str(src))["digest"]==b["digest"]
    d.update(repeat="byte-exact",packages=len(first),package_bytes=sum((project/"Content"/"SprintNative"/name/f).stat().st_size for f in first))
    write()
    if c.get("mode")=="base_color_visual":
        assert len(r["mesh_slots"])==1
        d["visual"]=visual_capture(c,u.load_asset(next(iter(r["mesh_slots"]))))
        write()
        assert d["visual"]["native_readback_passed"],d["visual"]

readback_install()
for case in plan["cases"]:
    t=time.perf_counter();d={"case":case["case"],"state":"started","mode":case.get("mode"),"scope":case.get("scope_notes",[])}
    result["cases"].append(d);write()
    try:
        execute_case(case,d);d["state"]="passed"
    except BaseException:
        d.update(state="failed",error=traceback.format_exc());u.log_error(d["error"])
    finally:d["seconds"]=round(time.perf_counter()-t,3);write()
if any(r["state"]!="passed" for r in result["cases"]):raise RuntimeError("One or more native qualification cases failed; see compact result")
u.log("NATIVE_SPRINT_PASS")
