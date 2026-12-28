"""Pure, stdlib-only v1 bundle preflight and exact mesh-slot matching."""
import hashlib
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

CHANNELS = {"base_color", "metallic", "roughness", "normal", "emissive", "opacity"}
# Bound expensive imports; the limit is a product choice, not a format limitation.
MAX_MANIFEST = 4 * 1024 * 1024
MAX_FILE = 1024 * 1024 * 1024
MAX_TOTAL = 4 * MAX_FILE
IMAGE_EXT = {".png", ".tga", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".exr", ".hdr"}

def _require(condition, message):
    if not condition:
        raise ValueError(message)

def _unique(items):
    d = {}
    for k, v in items:
        _require(k not in d, "Duplicate JSON property: " + k)
        d[k] = v
    return d

def _number(value, upper=None):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value and (upper is None or value <= upper)

def dielectric_specular_to_ue(spec):
    """Map validated white-tint dielectric normal-incidence reflection to UE Specular.

    Only a constant Principled IOR Level at the bounded 1.45/1.5 IOR is admitted;
    this does not assert full Fresnel-curve or rendered shader parity.
    The expression is F0 / .08, where F0=((ior-1)/(ior+1))^2 * 2*level.
    """
    _require(isinstance(spec,dict) and set(spec)=={"ior","level"},
             "Expected constant dielectric_specular ior and level")
    ior,level=spec["ior"],spec["level"]
    _require(_number(ior) and any(math.isclose(ior,x,abs_tol=1e-6,rel_tol=0) for x in (1.45,1.5)),
             "Unsupported dielectric IOR (only 1.45 or 1.5)")
    _require(_number(level,1),"Invalid dielectric specular level")
    # Equivalent algebra avoids floating-point overflow of the exact 1.5/1.0 boundary.
    ue=(((ior-1)/(ior+1))/0.2)**2 * level
    _require(_number(ue,1),"Dielectric specular reflection exceeds UE Specular range")
    return ue

def _inside(root, rel):
    _require(isinstance(rel, str) and rel and len(rel) < 1024, "Invalid bundle path")
    _require(not PureWindowsPath(rel).drive and not PureWindowsPath(rel).root and not PurePosixPath(rel).is_absolute(), "Expected a relative bundle path")
    _require(not any(c in rel for c in '\\:*?"<>|') and all(ord(c) >= 32 for c in rel), "Invalid character in bundle path: " + rel)
    parts = rel.split("/")
    _require(all(s not in ("", ".", "..") and not s.endswith((".", " ")) and not re.match(r"^(?:CON|AUX|NUL|PRN|COM[1-9]|LPT[1-9])(?:\.|$)", s, re.I) for s in parts), "Unsafe path: " + rel)
    path = root.joinpath(*parts).resolve()
    _require(path != root and root in path.parents and path.is_file(), "Missing or external bundle file: " + rel)
    _require(0 < path.stat().st_size <= MAX_FILE, "Empty or oversized file: " + rel)
    return path

def prepare_bundle(manifest_path):
    p = Path(manifest_path).expanduser().resolve()
    _require(p.is_file() and 0 < p.stat().st_size <= MAX_MANIFEST, "Missing, empty or oversized manifest")
    data = json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    _require(isinstance(data, dict) and type(data.get("schema_version")) == int and data["schema_version"] == 1, "Unsupported schema_version")
    _require(data.get("mesh_type") in ("static","skeletal"), "Expected an explicit static or skeletal mesh_type")
    root = p.parent
    fbx = data.get("fbx")
    fp = _inside(root, fbx)
    _require(fp.suffix.lower() == ".fbx", "The geometry file must be FBX")
    files = {fbx: fp}
    mats = data.get("materials")
    _require(isinstance(mats, list) and 0 < len(mats) <= 1024, "Expected 1..1024 materials")
    warnings = data.get("warnings")
    _require(isinstance(warnings, list) and all(isinstance(x, str) for x in warnings), "warnings must be a string array")
    names = set()
    for m in mats:
        _require(isinstance(m, dict), "Invalid material")
        name = m.get("name")
        _require(isinstance(name, str) and 0 < len(name.strip()) <= 255 and all(ord(c) >= 32 for c in name), "Invalid material name")
        _require(name.casefold() not in names, "Duplicate or case-ambiguous material name: " + name)
        names.add(name.casefold())
        for k, n, lim in (("base_color",4,1),("emissive_color",3,None)):
            v = m.get(k)
            _require(isinstance(v,list) and len(v)==n and all(_number(x,lim) for x in v), "Invalid " + k)
        for k, lim in (("metallic",1),("roughness",1),("opacity",1),("emissive_strength",None)):
            _require(_number(m.get(k),lim), "Invalid " + k)
        if "dielectric_specular" in m:
            dielectric_specular_to_ue(m["dielectric_specular"])
        t = m.get("textures")
        _require(isinstance(t,dict) and set(t) <= CHANNELS, "Invalid texture roles")
        for role, d in t.items():
            _require(isinstance(d,dict) and d.get("channel") in ("r","g","b","a","rgb") and d.get("color_space") in ("sRGB","Linear"), "Invalid texture descriptor: " + role)
            _require(d.get("addressing","wrap") in ("wrap","clamp"), "Invalid texture addressing: " + role)
            if role == "normal":
                _require(d["channel"] == "rgb" and d["color_space"] == "Linear", "Normals require linear tangent RGB")
            if role in ("roughness","metallic","opacity"):
                _require(d["channel"] != "rgb", "Scalar maps require an explicit scalar channel")
            rel = d.get("path")
            path = _inside(root, rel)
            _require(path.suffix.lower() in IMAGE_EXT, "Unsupported texture format: " + rel)
            files[rel] = path
    _slot_aliases([m["name"] for m in mats])
    _require(sum(x.stat().st_size for x in files.values()) <= MAX_TOTAL, "Bundle exceeds preflight byte limit")
    h = hashlib.sha256()
    h.update(b"blender-ue-bridge-import-v1.0\0")
    h.update(json.dumps(data,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":")).encode("utf-8"))
    for rel in sorted(files):
        inner = hashlib.sha256()
        with files[rel].open("rb") as f:
            for chunk in iter(lambda:f.read(1024*1024), b""):
                inner.update(chunk)
        h.update(b"\0"+rel.encode("utf-8")+b"\0"+inner.digest())
    return {"manifest":data,"root":root,"files":files,"digest":h.hexdigest()}

def _slot_aliases(material_names):
    """Only the ASCII-space to underscore FBX/UE sanitizer observed in native import.
    A source name that collides with another source's alias is ambiguous even if an
    exact slot is later available. Casefold is for collision rejection only.
    """
    aliases={}
    folded={}
    for name in material_names:
        alias=name.replace(" ","_")
        key=alias.casefold()
        _require(key not in folded or folded[key]==name,
                 "Ambiguous material names after native space sanitizer: %r / %r" % (folded.get(key),name))
        folded[key]=name
        aliases[alias]=name
    return aliases

def match_slots(material_names, slots):
    names=set(material_names)
    aliases=_slot_aliases(names)
    result=[]
    for imported_name,slot_name in slots:
        # Exact names take precedence for each identifier. The only accepted
        # alias is the collision-checked ASCII-space to underscore transformation;
        # no case fold, punctuation stripping, numeric suffix, or order guessing.
        candidates=set()
        for value in (imported_name,slot_name):
            if not value or str(value)=="None":
                continue
            raw=str(value)
            if raw in names:
                candidates.add(raw)
            elif raw in aliases:
                candidates.add(aliases[raw])
        _require(len(candidates)==1,"Unmatched or ambiguous material slot: %r / %r" % (imported_name,slot_name))
        result.append(next(iter(candidates)))
    _require(bool(result),"Mesh has no material slots")
    return result

def destination_path(root,digest):
    _require(isinstance(root,str) and bool(re.fullmatch(r"/Game(?:/[A-Za-z0-9_]+)+",root)) and len(root) < 120, "Destination must be a subfolder of /Game, with plain Unreal identifiers")
    _require(isinstance(digest,str) and bool(re.fullmatch(r"[0-9a-f]{64}",digest)),"Invalid bundle identity")
    return root + "/B_" + digest[:20]
