"""Optional native glTF material-only backend for normalized v1 PBR bundles.

This composes the installed Interchange material-instance path demonstrated in UE 5.9;
FBX still owns geometry and exact original material-slot identity. No attempt is made
to approximate unsupported channel packing, color spaces, or custom shader graphs.
"""
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import bridge_usage as usage

class UnsupportedCompanion(ValueError):
    """No equivalent direct glTF material representation was established."""

def _need(ok, message):
    if not ok:
        raise UnsupportedCompanion(message)

def _address(desc):
    return desc.get("addressing","wrap")

def _same(a,b):
    return a["path"]==b["path"] and _address(a)==_address(b)

def _identity(prefix, value):
    stem=re.sub(r"[^A-Za-z0-9_]","_",value).strip("_")[:25] or "Asset"
    return prefix+stem+"_"+hashlib.sha256(value.encode("utf8")).hexdigest()[:16]

def _image_alpha(path):
    """Conservative metadata only: True if alpha may be present, no pixel decoding."""
    suffix=path.suffix.lower()
    with path.open("rb") as f:
        if suffix in (".jpg",".jpeg"):
            _need(f.read(2)==b"\xff\xd8","JPEG signature mismatch: "+path.name)
            return False
        _need(suffix==".png" and f.read(8)==b"\x89PNG\r\n\x1a\n",
              "Direct glTF supports normalized PNG/JPEG only: "+path.name)
        data=f.read(25)
        _need(len(data)==25 and data[:8]==b"\0\0\0\rIHDR","Invalid PNG header: "+path.name)
        width,height,depth,kind,compression,filter_method,interlace=struct.unpack(">IIBBBBB",data[8:21])
        _need(width>0 and height>0 and depth==8 and kind in (2,6)
              and compression==0 and filter_method==0 and interlace in (0,1),
              "Direct glTF requires 8-bit RGB/RGBA PNG: "+path.name)
        has_alpha=kind==6
        # RGB PNGs can also carry a transparent-color tRNS chunk.
        limit=path.stat().st_size
        for _ in range(4096):
            chunk=f.read(8)
            _need(len(chunk)==8,"PNG lacks image data: "+path.name)
            length,tag=struct.unpack(">I4s",chunk)
            _need(f.tell()+length+4<=limit,"Invalid PNG chunk size: "+path.name)
            if tag==b"IDAT":
                return has_alpha
            if tag==b"tRNS":
                has_alpha=True
            f.seek(length+4,1)
        raise UnsupportedCompanion("Excess PNG metadata: "+path.name)

def plan_companion(bundle):
    """Pure planning over an already contract-validated bundle; no file writes.
    Returns exact glTF and semantic readback plan, or UnsupportedCompanion.
    """
    doc={"asset":{"version":"2.0","generator":"Blender UE Bridge native material companion"},
         "materials":[]}
    images={}
    materials={}
    metadata={}
    keys={}
    samplers={}
    has_strength=False
    def image_alpha(desc):
        rel=desc["path"]
        if rel not in metadata:
            try:
                metadata[rel]=_image_alpha(Path(bundle["files"][rel]))
            except (OSError,struct.error) as exc:
                raise UnsupportedCompanion("Image metadata unavailable: "+rel) from exc
        return metadata[rel]
    def attach(desc, *, normal=False,srgb=False):
        image_alpha(desc)
        address=_address(desc)
        _need(address in ("wrap","clamp"),"Unsupported texture addressing: "+address)
        key=(desc["path"],normal,srgb,address)
        if key in keys:
            return keys[key]
        if address not in samplers:
            samplers[address]=len(doc.setdefault("samplers",[]))
            wrap=33071 if address=="clamp" else 10497
            doc["samplers"].append({"wrapS":wrap,"wrapT":wrap})
        path=Path(bundle["files"][desc["path"]])
        label=_identity("T_",repr(key))+path.suffix.lower()
        uri="textures/"+label
        _need(uri not in images,"Texture identity collision")
        index=len(doc.setdefault("textures",[]))
        image_index=len(doc.setdefault("images",[]))
        doc["images"].append({"uri":uri})
        doc["textures"].append({"source":image_index,"sampler":samplers[address]})
        images[uri]={"source":path,"normal":normal,"srgb":srgb,"addressing":address}
        keys[key]=(index,uri)
        return keys[key]
    for row in bundle["manifest"]["materials"]:
        original=row["name"]
        _need("surface_profile" not in row, original+": explicit surface profile requires verified graph path; native glTF profile semantics unqualified")
        _need("dielectric_specular" not in row,
              original+": explicit dielectric specular requires verified graph path; native glTF extension semantics unqualified")
        wire=_identity("M_",original)
        _need(wire not in materials,"Material identity collision")
        t=row["textures"]
        pbr={"baseColorFactor":[*row["base_color"][:3],row["opacity"]],
             "metallicFactor":row["metallic"],"roughnessFactor":row["roughness"]}
        mode="BLEND" if ("opacity" in t or row["opacity"]<1) else "OPAQUE"
        out={"name":wire,"pbrMetallicRoughness":pbr,
             "emissiveFactor":row["emissive_color"],"alphaMode":mode}
        bound={}
        if "base_color" in t:
            base=t["base_color"]
            _need(base["channel"]=="rgb" and base["color_space"]=="sRGB",
                  original+": base color requires sRGB RGB")
            if "opacity" in t:
                a=t["opacity"]
                _need(a["channel"]=="a" and _same(a,base) and image_alpha(base),
                      original+": opacity requires the same base texture alpha and addressing")
                # Alpha is linear even for an sRGB texture; the RGB sampler's color-space
                # conversion does not change its alpha channel.
            elif mode=="BLEND":
                _need(not image_alpha(base),
                      original+": constant opacity with potentially nonopaque base alpha requires repacking")
            idx,uri=attach(base,srgb=True)
            pbr["baseColorTexture"]={"index":idx}
            bound["BaseColorTexture"]=uri
        else:
            _need("opacity" not in t,original+": separate opacity needs packing with base RGB")
        if "metallic" in t or "roughness" in t:
            _need("metallic" in t and "roughness" in t,
                  original+": one scalar texture and one constant need packed G/B normalization")
            metal,rough=t["metallic"],t["roughness"]
            _need(metal["channel"]=="b" and rough["channel"]=="g"
                  and metal["color_space"]==rough["color_space"]=="Linear" and _same(metal,rough),
                  original+": metallic B and roughness G must share a linear image and addressing")
            idx,uri=attach(metal)
            pbr["metallicRoughnessTexture"]={"index":idx}
            bound["MetallicRoughnessTexture"]=uri
        if "normal" in t:
            desc=t["normal"]
            _need(desc["channel"]=="rgb" and desc["color_space"]=="Linear",
                  original+": normal requires linear RGB")
            idx,uri=attach(desc,normal=True)
            out["normalTexture"]={"index":idx,"scale":1.0}
            bound["NormalTexture"]=uri
        _need(all(0<=v<=1 for v in row["emissive_color"]),
              original+": emission factor must be normalized to [0,1] for direct glTF")
        if "emissive" in t:
            desc=t["emissive"]
            _need(desc["channel"]=="rgb" and desc["color_space"]=="sRGB",
                  original+": emission requires sRGB RGB")
            idx,uri=attach(desc,srgb=True)
            out["emissiveTexture"]={"index":idx}
            bound["EmissiveTexture"]=uri
        if row["emissive_strength"]!=1:
            has_strength=True
            out["extensions"]={"KHR_materials_emissive_strength":{"emissiveStrength":row["emissive_strength"]}}
        doc["materials"].append(out)
        materials[wire]={"name":original,"alpha_mode":mode,
            "base_color":pbr["baseColorFactor"],"metallic":row["metallic"],
            "roughness":row["roughness"],"emissive_color":row["emissive_color"],
            "emissive_strength":row["emissive_strength"],"textures":bound}
    if has_strength:
        doc["extensionsUsed"]=["KHR_materials_emissive_strength"]
    return {"document":doc,"images":images,"materials":materials}

def write_companion(plan, directory):
    """Create a new private source folder for durable native asset import provenance."""
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=False)
    for uri,desc in plan["images"].items():
        path=directory/uri
        path.parent.mkdir(parents=True,exist_ok=True)
        # Names generated internally. Exclusive creation avoids replacing user data.
        with desc["source"].open("rb") as src,path.open("xb") as dst:
            shutil.copyfileobj(src,dst)
    target=directory/"materials.gltf"
    with target.open("x",encoding="utf8") as f:
        json.dump(plan["document"],f,indent=2,allow_nan=False)
    return target

def _gp(obj,key): return obj.get_editor_property(key)
def _sp(obj,key,value): obj.set_editor_property(key,value)
def _path(obj): return str(obj.get_path_name())
def _check(ok,msg):
    if not ok: raise RuntimeError(msg)
def _parent(mode):
    name="MI_Default_Blend" if mode=="BLEND" else "MI_Default_Opaque"
    return "/InterchangeAssets/gltf/MaterialInstances/"+name+"."+name

def setup_interchange(u,plan,skeletal=False):
    """Native API and template preflight; no content mutation.
    Runtime exceptions here may trigger graph fallback before reserving destination.
    """
    if skeletal:
        _need(usage.instance_usage_supported(u),"Skeletal material instance usage override is unavailable")
    _need(not u.SystemLibrary.get_console_variable_bool_value("r.Substrate"),
          "Substrate parent path is not qualified for this optional backend")
    for path in sorted({_parent(desc["alpha_mode"]) for desc in plan["materials"].values()}):
        # Engine plugin packages may not yet be indexed by the commandlet asset
        # registry. The native GLTF pipeline likewise loads the soft object path.
        if not u.EditorAssetLibrary.does_asset_exist(path):
            loader=getattr(u,"load_object",None)
            obj=loader(None,path) if loader else u.load_asset(path)
            _need(obj is not None and isinstance(obj,u.MaterialInterface) and _path(obj)==path,
                  "Required stock glTF material parent is unavailable: "+path)
    generic=u.InterchangeGenericAssetsPipeline()
    _sp(generic,"use_source_name_for_asset",False)
    mesh=_gp(generic,"mesh_pipeline")
    for key in ("import_static_meshes","import_skeletal_meshes","import_geometry_caches","import_morph_targets"):
        _sp(mesh,key,False)
    _sp(_gp(generic,"animation_pipeline"),"import_animations",False)
    mat=_gp(generic,"material_pipeline")
    for key,value in (("import_materials",True),("reuse_existing_materials",False),
                      ("create_new_materials",True),("create_material_instance_for_parent",False)):
        _sp(mat,key,value)
    _sp(mat,"material_import",u.InterchangeMaterialImportOption.IMPORT_AS_MATERIAL_INSTANCES)
    _sp(_gp(mat,"texture_pipeline"),"import_textures",True)
    specialized=u.InterchangeGLTFPipeline()
    opts=u.ImportAssetParameters()
    _sp(opts,"is_automated",True)
    _sp(opts,"replace_existing",False)
    _sp(opts,"override_pipelines",[u.SoftObjectPath(_path(generic)),u.SoftObjectPath(_path(specialized))])
    manager=u.InterchangeManager.get_interchange_manager_scripted()
    _need(manager is not None,"Interchange manager unavailable")
    # Keep transient pipeline objects alive for the duration of import.
    return manager,opts,generic,specialized

def _close(a,b): return math.isclose(float(a),float(b),rel_tol=1e-5,abs_tol=1e-5)

def import_companion(u,plan,setup,source_path,out,skeletal=False):
    """Native material-only import. On any failure, leave this isolated partial import.
    Never fall back once destination creation or geometry import has occurred.
    """
    manager,opts,generic,specialized=setup
    lib=u.EditorAssetLibrary
    _check(not lib.does_directory_exist(out),"Companion asset directory already exists")
    source=u.InterchangeManager.create_source_data(str(source_path))
    success=manager.import_asset(out,source,opts)
    if isinstance(success,tuple): success=success[0]
    _check(bool(success),"Native material companion import failed")
    paths=[str(p) for p in lib.list_assets(out,recursive=True,include_folder=False)]
    native={}
    tex_all={}
    for p in paths:
        _check(p.startswith(out+"/"),"Native importer produced asset outside private material root")
        obj=lib.load_asset(p)
        _check(obj is not None,"Native import asset missing: "+p)
        if isinstance(obj,u.MaterialInstanceConstant):
            name=str(obj.get_name())
            _check(name not in native,"Duplicate native material: "+name)
            native[name]=obj
        elif isinstance(obj,u.Texture2D):
            tex_all[_path(obj)]=obj
        else:
            raise RuntimeError("Unexpected companion asset (must contain no geometry): "+p)
    _check(set(native)==set(plan["materials"]),"Native glTF material names changed; refusing slot assignment")
    _check(len(tex_all)==len(plan["images"]),"Unexpected number of imported companion textures")
    mel=u.MaterialEditingLibrary
    def scalar(obj,name,value):
        _check(_close(mel.get_material_instance_scalar_parameter_value(obj,name),value),"Scalar parameter readback failed: "+name)
    def vector(obj,name,values):
        color=mel.get_material_instance_vector_parameter_value(obj,name)
        actual=(color.r,color.g,color.b,color.a)
        _check(all(_close(a,b) for a,b in zip(actual,values)),"Vector parameter readback failed: "+name)
    mats={}
    bound={}
    for wire,desc in plan["materials"].items():
        obj=native[wire]
        _check(_path(_gp(obj,"parent"))==_parent(desc["alpha_mode"]),"Unexpected glTF material parent")
        vector(obj,"BaseColorFactor",desc["base_color"])
        scalar(obj,"MetallicFactor",desc["metallic"])
        scalar(obj,"RoughnessFactor",desc["roughness"])
        vector(obj,"EmissiveFactor",desc["emissive_color"])
        scalar(obj,"EmissiveStrength",desc["emissive_strength"])
        if "NormalTexture" in desc["textures"]: scalar(obj,"NormalScale",1)
        for key in ("BaseColorTexture","MetallicRoughnessTexture","NormalTexture","EmissiveTexture"):
            _check(bool(mel.get_material_instance_static_switch_parameter_value(obj,"bHas"+key))==(key in desc["textures"]),
                   "Native texture switch readback failed: "+key)
        for key,uri in desc["textures"].items():
            image=plan["images"][uri]
            tex=mel.get_material_instance_texture_parameter_value(obj,key)
            _check(isinstance(tex,u.Texture2D),"Texture parameter readback failed: "+key)
            texpath=_path(tex)
            _check(texpath in tex_all and str(tex.get_name())==Path(uri).stem,"Wrong native texture bound for "+key)
            _check(bool(_gp(tex,"srgb"))==image["srgb"],"Native sRGB mismatch")
            _check(bool(_gp(tex,"flip_green_channel"))==image["normal"],"Native normal convention mismatch")
            compression=u.TextureCompressionSettings.TC_NORMALMAP if image["normal"] else u.TextureCompressionSettings.TC_DEFAULT
            _check(_gp(tex,"compression_settings")==compression,"Native texture compression mismatch")
            address=u.TextureAddress.TA_CLAMP if image["addressing"]=="clamp" else u.TextureAddress.TA_WRAP
            _check(_gp(tex,"address_x")==address and _gp(tex,"address_y")==address,"Native texture addressing mismatch")
            tile=1 if image["addressing"]=="clamp" else 0
            vector(obj,key+"_TilingMethod",[tile,tile])
            if uri in bound:
                _check(_path(bound[uri])==texpath,"Texture identity mismatch")
            bound[uri]=tex
        if skeletal:
            # Enable usage only on the newly generated MI, never its stock parent.
            usage.enable_skeletal_usage(u,obj)
        mats[desc["name"]]=obj
    _check(set(bound)==set(plan["images"]) and len({_path(x) for x in bound.values()})==len(tex_all),
           "Native texture identity/usage mismatch")
    for p in paths:
        _check(lib.save_asset(p,only_if_is_dirty=False),"Save failed: "+p)
    return mats,list(bound.values())
