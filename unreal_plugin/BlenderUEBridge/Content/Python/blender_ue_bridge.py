"""Blender UE Material Bridge. Execute inside the Unreal Editor's Python environment."""
import hashlib
import json
from pathlib import Path
import re

import bridge_contract as contract
import bridge_native as native
import bridge_usage as usage
import bridge_character as character

def _asset_name(prefix, name):
    stem = re.sub(r"[^A-Za-z0-9_]+","_",name).strip("_")[:35] or "Asset"
    return prefix + stem + "_" + hashlib.sha256(name.encode("utf8")).hexdigest()[:10]

def _object_path(obj):
    return str(obj.get_path_name())

def _checked(ok, msg):
    if not ok:
        raise RuntimeError(msg)

def _set(obj, name, value):
    obj.set_editor_property(name,value)

def _get(obj,name):
    return obj.get_editor_property(name)

def _save(u, obj):
    _checked(u.EditorAssetLibrary.save_loaded_asset(obj,only_if_is_dirty=False),"Failed to save " + _object_path(obj))

def _native_import(u, tools, source, out, options=None):
    # Uses Unreal's native AssetImportTask -> imported paths -> registry verification pattern.
    task = u.AssetImportTask()
    for k,v in dict(filename=str(source),destination_path=out,automated=True,replace_existing=False,save=False).items():
        _set(task,k,v)
    if options is not None:
        _set(task,"options",options)
    tools.import_asset_tasks([task])
    paths = [str(x) for x in _get(task,"imported_object_paths")]
    _checked(paths,"No imported objects reported for " + source.name)
    objs = []
    for p in paths:
        _checked(p.startswith(out+"/"),"Native importer reported an object outside the requested folder")
        obj = u.EditorAssetLibrary.load_asset(p)
        _checked(obj is not None,"Native import path could not be loaded: " + p)
        objs.append(obj)
    return objs

def _texture(u, tools, workspace, files, role, desc, cache):
    is_normal = role == "normal"
    srgb = desc["color_space"] == "sRGB"
    addressing = desc.get("addressing","wrap")
    key = (desc["path"],is_normal,srgb,addressing)
    if key not in cache:
        identity = _asset_name("T_", "|".join(str(x) for x in key))
        objects = _native_import(u,tools,files[desc["path"]],workspace+"/Textures/"+identity)
        textures = [x for x in objects if isinstance(x,u.Texture2D)]
        _checked(len(textures)==1,"Expected exactly one 2D texture for " + desc["path"])
        tex = textures[0]
        # Do not store packed alpha/ORM using normal-map compression, even if the file name looked normal-like.
        _set(tex,"compression_settings",u.TextureCompressionSettings.TC_NORMALMAP if is_normal else u.TextureCompressionSettings.TC_DEFAULT)
        _set(tex,"srgb",srgb)
        address=u.TextureAddress.TA_CLAMP if addressing=="clamp" else u.TextureAddress.TA_WRAP
        _set(tex,"address_x",address)
        _set(tex,"address_y",address)
        if is_normal:
            # Blender's tangent-space maps use +Y; Unreal expects -Y.
            _set(tex,"flip_green_channel",True)
        if hasattr(tex,"virtual_texture_streaming"):
            _set(tex,"virtual_texture_streaming",False)
        _save(u,tex)
        _checked(bool(_get(tex,"srgb"))==srgb,"sRGB did not persist")
        _checked(_get(tex,"address_x")==address and _get(tex,"address_y")==address,"Texture addressing did not persist")
        _checked(_get(tex,"compression_settings") == (u.TextureCompressionSettings.TC_NORMALMAP if is_normal else u.TextureCompressionSettings.TC_DEFAULT),"Texture compression readback failed")
        if is_normal:
            _checked(bool(_get(tex,"flip_green_channel")),"Normal green-channel convention was not preserved")
        cache[key]=tex
    return cache[key]

def _verify_surface_profile(u, mat, profile):
    mode=profile["blend_mode"]
    blend=getattr(u.BlendMode,"BLEND_"+mode.upper())
    _checked(_get(mat,"blend_mode")==blend,"Explicit surface blend mode did not persist")
    _checked(bool(_get(mat,"two_sided"))==profile["two_sided"],"Explicit two-sided policy did not persist")
    if mode=="masked":
        import math
        _checked(math.isclose(float(_get(mat,"opacity_mask_clip_value")),profile["opacity_mask_clip"],rel_tol=0,abs_tol=1e-6),"Opacity mask cutoff did not persist")


def _build_material(u,tools,out,record,files,texture_cache,skeletal=False):
    profile=contract.validate_surface_profile(record)
    mel = u.MaterialEditingLibrary
    name = _asset_name("M_",record["name"])
    mat = tools.create_asset(name,out+"/Materials",u.Material,u.MaterialFactoryNew())
    _checked(mat is not None,"Failed to create material: "+name)
    def new(cls,col,row):
        e=mel.create_material_expression(mat, cls, col*225, row*200)
        _checked(e is not None,"Failed to create material expression: " + str(cls))
        return e
    def literal(value,row):
        if isinstance(value,(tuple,list)):
            e=new(u.MaterialExpressionConstant3Vector,-4,row)
            _set(e,"constant",u.LinearColor(*[float(x) for x in value[:3]],1.0))
        else:
            e=new(u.MaterialExpressionConstant,-4,row)
            _set(e,"r",float(value))
        return e
    def multiply(a,port,b,row):
        mul=new(u.MaterialExpressionMultiply,-2,row)
        _checked(mel.connect_material_expressions(a,port,mul,"A") and mel.connect_material_expressions(b,"",mul,"B"),"Failed to connect texture factor")
        return mul,""
    t=record["textures"]
    opacity=record["opacity"]
    mode=profile["blend_mode"] if profile else ("translucent" if "opacity" in t or opacity < 1.0 else "opaque")
    if profile:
        _set(mat,"blend_mode",getattr(u.BlendMode,"BLEND_"+mode.upper()))
        _set(mat,"two_sided",profile["two_sided"])
        if mode=="masked":
            _set(mat,"opacity_mask_clip_value",float(profile["opacity_mask_clip"]))
        _verify_surface_profile(u,mat,profile)
    if mode=="translucent":
        _set(mat,"blend_mode",u.BlendMode.BLEND_TRANSLUCENT)
        _set(mat,"translucency_lighting_mode",u.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
        _checked(_get(mat,"blend_mode")==u.BlendMode.BLEND_TRANSLUCENT,"Opacity blend mode did not persist")
        _checked(_get(mat,"translucency_lighting_mode")==u.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING,"Translucency lighting mode did not persist")
    specs=[
      ("base_color", "MP_BASE_COLOR", record["base_color"][:3]),
      ("metallic", "MP_METALLIC", record["metallic"]),
      ("roughness","MP_ROUGHNESS", record["roughness"]),
      ("emissive","MP_EMISSIVE_COLOR",[v*record["emissive_strength"] for v in record["emissive_color"]]),
    ]
    if "dielectric_specular" in record:
        specs.append(("dielectric_specular","MP_SPECULAR",contract.dielectric_specular_to_ue(record["dielectric_specular"])))
    if mode=="translucent": specs.append(("opacity","MP_OPACITY",opacity))
    elif mode=="masked": specs.append(("opacity","MP_OPACITY_MASK",opacity))
    if "normal" in t: specs.append(("normal","MP_NORMAL",None))
    for row,(role,property_name,factor) in enumerate(specs):
        if role in t:
            desc=t[role]
            tex=_texture(u,tools,out,files,role,desc,texture_cache)
            expr=new(u.MaterialExpressionTextureSample,-5,row)
            _set(expr,"texture",tex)
            sampler = "SAMPLERTYPE_NORMAL" if role=="normal" else ("SAMPLERTYPE_COLOR" if desc["color_space"]=="sRGB" else "SAMPLERTYPE_LINEAR_COLOR")
            _set(expr,"sampler_type",getattr(u.MaterialSamplerType,sampler))
            port=desc["channel"].upper()
            neutral = factor is None or (all(float(x)==1. for x in factor) if isinstance(factor,list) else float(factor)==1.)
            if not neutral:
                expr,port=multiply(expr,port,literal(factor,row),row)
        else:
            expr,port=literal(factor,row),""
        prop=getattr(u.MaterialProperty,property_name)
        _checked(mel.connect_material_property(expr,port,prop),"Could not wire "+record["name"]+"."+role)
        if hasattr(mel,"get_material_property_input_node"):
            bound=mel.get_material_property_input_node(mat,prop)
            _checked(bound and _object_path(bound)==_object_path(expr),"Material input readback failed: "+role)
        if port and hasattr(mel,"get_material_property_input_node_output_name"):
            actual=str(mel.get_material_property_input_node_output_name(mat,prop))
            _checked(actual.upper()==port.upper(),"Material channel readback failed: "+role+" expected "+port+" got "+actual)
    if skeletal:
        usage.enable_skeletal_usage(u,mat)
    # UE5.9 exposes an array of compilation errors; older releases may return None.
    compile_errors=mel.recompile_material(mat)
    _checked(not compile_errors,"Material compilation failed for "+record["name"]+": "+str(compile_errors))
    _save(u,mat)
    if profile:
        _verify_surface_profile(u,mat,profile)
    return mat

def _slot_data(u,mesh):
    key="static_materials" if isinstance(mesh,u.StaticMesh) else "materials"
    rows=list(_get(mesh,key))
    names=[]
    for row in rows:
        try: original = str(_get(row,"imported_material_slot_name"))
        except Exception: original = ""
        names.append((original,str(_get(row,"material_slot_name"))))
    return key,rows,names

def _verify_repeat(u,receipt,workspace,digest,expected_names,expected_mesh_type,expected_character=None,expected_scene=None,expected_profiles=None):
    _checked(receipt.get("state")=="imported" and receipt.get("digest")==digest and receipt.get("asset_root")==workspace,
             "Destination exists without matching completed receipt; not overwriting it")
    _checked(receipt.get("mesh_type")==expected_mesh_type and expected_mesh_type in ("static","skeletal"),"Receipt mesh classification does not match manifest")
    expected_class=u.SkeletalMesh if expected_mesh_type=="skeletal" else u.StaticMesh
    mats=receipt.get("materials",{})
    _checked(set(mats)==set(expected_names),"Receipt does not describe all source materials")
    paths=receipt.get("assets",[])
    _checked(paths and all(isinstance(p,str) and p.startswith(workspace+"/") and u.EditorAssetLibrary.does_asset_exist(p) for p in paths),"An imported asset is missing; not overwriting")
    _checked(receipt.get("mesh_slots"),"Receipt contains no mesh slots")
    mesh_objects=[]
    for mesh_path, names in receipt["mesh_slots"].items():
        _checked(mesh_path in paths,"Unexpected mesh path in receipt")
        mesh=u.EditorAssetLibrary.load_asset(mesh_path)
        mesh_objects.append(mesh)
        _checked(isinstance(mesh,expected_class),"Mesh no longer present or changed type")
        if expected_mesh_type=="skeletal":
            _checked(_get(mesh,"skeleton") is not None,"Assigned skeleton is missing")
        key,rows,indices=_slot_data(u,mesh)
        _checked(contract.match_slots(mats,indices)==names,"Mesh slots changed; leave user's edits untouched")
        for row, name in zip(rows,names):
            bound=_get(row,"material_interface")
            _checked(bound and mats[name] in paths and _object_path(bound)==mats[name],"Material assignment changed; leave user's edits untouched")
            if receipt.get("skeletal_material_usage"):
                _checked(usage.has_skeletal_usage(u,bound),"Skeletal material usage changed; leave user's edits untouched")
    for name,profile in (expected_profiles or {}).items():
        bound=u.EditorAssetLibrary.load_asset(mats[name])
        _checked(bound is not None,"Explicit surface profile material is missing")
        _verify_surface_profile(u,bound,profile)
        if profile["blend_mode"]=="masked" and hasattr(u.MaterialEditingLibrary,"get_material_property_input_node"):
            _checked(u.MaterialEditingLibrary.get_material_property_input_node(bound,u.MaterialProperty.MP_OPACITY_MASK),"Opacity mask input is missing")
    if expected_character is not None:
        _checked(receipt.get("character",{}).get("source")==expected_character,"Character receipt missing source metadata")
        geometry=[u.EditorAssetLibrary.load_asset(p) for p in paths if p.startswith(workspace+"/Geometry/")]
        _checked(character.read_character(u,mesh_objects,geometry,expected_character)==receipt["character"],
                 "Character readback changed; leave user's edits untouched")
    if expected_scene is not None:
        _checked(receipt.get("scene_source")==expected_scene,"Source scene metadata changed in receipt")
    return dict(receipt,state="already_imported")

def import_bundle(manifest_path, destination="/Game/BlenderUEBridge", material_backend="graph"):
    """Import a trusted, locally prepared bundle. Return receipt, or raise without deleting any assets."""
    import unreal as u
    _checked(material_backend in ("graph","native_gltf"),"Unsupported material backend")
    bundle=contract.prepare_bundle(manifest_path)
    m=bundle["manifest"]
    out=contract.destination_path(destination,bundle["digest"])
    digest=bundle["digest"]
    lib=u.EditorAssetLibrary
    wanted=[row["name"] for row in m["materials"]]
    saved=Path(u.Paths.convert_relative_path_to_full(u.Paths.project_saved_dir())) / "BlenderUEBridge"
    receipt_key=hashlib.sha256(out.encode("utf8")).hexdigest()[:12]+"_"+digest
    rp=saved/(receipt_key+".json")
    if lib.does_directory_exist(out):
        _checked(rp.is_file(),"Destination already exists without a completion receipt: "+out+"; no existing asset was overwritten")
        old=json.loads(rp.read_text(encoding="utf8"))
        result=_verify_repeat(u,old,out,digest,wanted,m["mesh_type"],m.get("character"),m.get("scene"),{r["name"]:r["surface_profile"] for r in m["materials"] if "surface_profile" in r})
        u.log("Blender UE Bridge: existing asset bindings verified: "+out)
        return result
    _checked(not rp.exists(),"Receipt exists but content directory is missing; choose a new destination")
    # All fallback decisions occur before reserving any content directory. Once
    # mutation starts, errors remain fail-closed in that isolated namespace.
    backend="graph"
    backend_note="Verified graph material path requested"
    native_plan=None
    native_setup=None
    companion_dir=saved/"NativeSources"/receipt_key
    if material_backend=="native_gltf":
        try:
            native_plan=native.plan_companion(bundle)
            native_setup=native.setup_interchange(u,native_plan,skeletal=m["mesh_type"]=="skeletal")
            backend="native_gltf"
            backend_note="Normalized glTF companion using stock native material instances"
        except (native.UnsupportedCompanion,AttributeError,TypeError,RuntimeError) as exc:
            backend_note="Native glTF preflight unsupported; graph path selected before mutation: "+str(exc)
            u.log_warning("Blender UE Bridge: "+backend_note)
        if backend=="native_gltf":
            _checked(not companion_dir.exists(),"Companion source directory already exists; choose a new destination")
    _checked(lib.make_directory(out),"Could not reserve fresh destination "+out)
    saved.mkdir(parents=True,exist_ok=True)
    try:
        tools=u.AssetToolsHelpers.get_asset_tools()
        opt=u.FbxImportUI()
        # Native UE5 Interchange conversion reads MeshTypeToImport, not the old autodetect flag.
        # Its default is StaticMesh, which would silently drop a rig. Preserve Blender-declared type.
        skeletal=m["mesh_type"]=="skeletal"
        kind=u.FBXImportType.FBXIT_SKELETAL_MESH if skeletal else u.FBXImportType.FBXIT_STATIC_MESH
        for k,v in {"automated_import_should_detect_type":False,"import_mesh":True,"import_as_skeletal":skeletal,"mesh_type_to_import":kind,"import_materials":False,"import_textures":False,"import_animations":False}.items():
            _set(opt,k,v)
        character.configure_fbx(u,opt,m["mesh_type"],m.get("character"))
        outputs=_native_import(u,tools,bundle["files"][m["fbx"]],out+"/Geometry",opt)
        # Some importers only report a subset as top-level results; also find native dependencies.
        geo_paths=list(lib.list_assets(out+"/Geometry",recursive=True,include_folder=False))
        geo={_object_path(obj):obj for obj in outputs}
        for p in geo_paths:
            obj=lib.load_asset(str(p))
            if obj is not None: geo[_object_path(obj)]=obj
        meshes=[x for x in geo.values() if isinstance(x,(u.SkeletalMesh,u.StaticMesh))]
        _checked(meshes,"FBX import produced no static or skeletal mesh; no external meshes were modified")
        expected_class=u.SkeletalMesh if skeletal else u.StaticMesh
        _checked(all(isinstance(mesh,expected_class) for mesh in meshes),"FBX import changed declared "+m["mesh_type"]+" mesh type; refusing to bind materials")
        if skeletal:
            _checked(all(_get(mesh,"skeleton") is not None for mesh in meshes),"Native skeletal import produced a mesh without a skeleton")
        char_readback=character.read_character(u,meshes,list(geo.values()),m["character"]) if "character" in m else None
        slots={}
        all_names=set()
        for mesh in meshes:
            key,rows,names=_slot_data(u,mesh)
            ids=contract.match_slots(wanted,names)
            slots[_object_path(mesh)]=ids
            all_names.update(ids)
        _checked(all_names==set(wanted),"Some source material names were absent from imported FBX slots: "+str(sorted(set(wanted)-all_names)))
        native_source=None
        if backend=="native_gltf":
            native_source=native.write_companion(native_plan,companion_dir)
            mats,textures=native.import_companion(u,native_plan,native_setup,native_source,out+"/Materials",skeletal=skeletal)
        else:
            cache={}
            mats={rec["name"]:_build_material(u,tools,out,rec,bundle["files"],cache,skeletal=skeletal) for rec in m["materials"]}
            textures=list(cache.values())
        for mesh in meshes:
            key,rows,names=_slot_data(u,mesh)
            ids=slots[_object_path(mesh)]
            for row, name in zip(rows,ids):
                _set(row,"material_interface",mats[name])
            _set(mesh,key,rows)
            reread=list(_get(mesh,key))
            _checked(len(reread)==len(ids) and all(_object_path(_get(row,"material_interface"))==_object_path(mats[name]) for row,name in zip(reread,ids)),"Material slot assignment readback failed")
        for obj in geo.values(): _save(u,obj)
        assets=sorted(str(p) for p in lib.list_assets(out,recursive=True,include_folder=False))
        _checked(assets and all(lib.does_asset_exist(p) for p in assets),"Imported asset verification failed")
        result={"schema_version":1,"state":"imported","digest":digest,"asset_root":out,"assets":assets,
                "mesh_type":m["mesh_type"],"materials":{name:_object_path(v) for name,v in mats.items()},"mesh_slots":slots,
                "textures":[_object_path(tex) for tex in textures],"warnings":list(m["warnings"]),"receipt":str(rp),
                "material_backend_requested":material_backend,"material_backend":backend,"material_backend_note":backend_note,
                "skeletal_material_usage":skeletal}
        if char_readback is not None:
            result["character"]=char_readback
        if "scene" in m:
            # Informational source transforms only. No actors, levels or scene
            # reconstruction are implied by this metadata.
            result["scene_source"]=m["scene"]
        if native_source is not None:
            result["native_source"]=str(native_source)
        # Exclusive completion marker. Failed operations deliberately leave their private folder for inspection.
        with rp.open("x",encoding="utf8") as f: json.dump(result,f,ensure_ascii=False,indent=2)
        for w in m["warnings"]: u.log_warning("Blender UE Bridge: " + w)
        u.log("Blender UE Bridge: imported and verified mesh slots. Receipt: "+str(rp))
        return result
    except Exception:
        u.log_error("Blender UE Bridge stopped. Partial assets may remain ONLY in "+out+"; no automatic deletion or overwrite.")
        raise
