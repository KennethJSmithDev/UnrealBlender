"""Optional USD MaterialX admission and DAG normalization.

No mandatory pxr dependency, no engine mutation, no shader substitution.
Only stock MaterialX identity nodes wrap overlapping nodegraph output roots.
Source color-space and active-lobe diagnostics are preserved for native review.
"""
import collections
import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil

DOT_DEFS={"float":"ND_dot_float","color3f":"ND_dot_color3",
          "float3":"ND_dot_vector3","vector3f":"ND_dot_vector3"}
IMAGE_EXT={".png",".jpg",".jpeg",".tga",".bmp",".tif",".tiff",".exr",".hdr"}

class UnsupportedMaterialX(ValueError):
    """Graph, dependency or color semantics fall outside this bounded helper."""

def _need(ok,message):
    if not ok:raise UnsupportedMaterialX(message)

def _node(prop):
    return prop.rsplit(".",1)[0]

def _local_node(graph,node):
    return node.startswith(graph+"/") and "/" not in node[len(graph)+1:] and bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",node[len(graph)+1:]))

def plan_output_wrappers(graph_path,outputs,upstream,existing_paths=()):
    """Return a non-mutating plan for overlapping roots in one local DAG.

    outputs maps full graph output property paths to {source,type}.
    upstream maps full local shader prim paths to their upstream shader prims.
    Only a single explicitly connected shader output per root is admitted.
    """
    _need(isinstance(graph_path,str) and graph_path.startswith("/") and "." not in graph_path,"Invalid graph path")
    graph={p:set(deps) for p,deps in upstream.items()}
    _need(all(_local_node(graph_path,p) for p in graph),"Nonlocal shader prim in nodegraph")
    _need(all(dep in graph for deps in graph.values() for dep in deps),"Dangling or nonlocal nodegraph dependency")
    _need(len(graph)<=4096 and len(outputs)<=1024,"Nodegraph exceeds bounded normalization scope")
    cache={}
    visiting=set()
    def closure(node):
        if node in cache:return cache[node]
        _need(node not in visiting,"Cyclic nodegraph; no normalization")
        _need(len(visiting)<512,"Nodegraph nesting exceeds bounded normalization depth")
        visiting.add(node)
        seen={node}
        for dep in graph[node]:seen.update(closure(dep))
        visiting.remove(node)
        cache[node]=seen
        return seen
    # Every dependency must be valid, including currently unused nodes.
    for n in sorted(graph):closure(n)
    roots={}
    for key,desc in outputs.items():
        _need(key.startswith(graph_path+".outputs:") and key.count(".")==1 and len(key)>len(graph_path)+9,
              "Output is not a direct property of this graph")
        _need(isinstance(desc,dict) and set(desc)=={"source","type"},"Invalid nodegraph output record")
        src=desc["source"]
        _need(isinstance(src,str) and ".outputs:" in src and _node(src) in graph,
              "Nodegraph output has no single local shader source")
        roots[key]=_node(src)
    changes=[]
    used=set(existing_paths)|set(graph)
    for key in sorted(roots):
        root=roots[key]
        if not any(root in cache[other] for k,other in roots.items() if k!=key):
            continue
        desc=outputs[key]
        _need(desc["type"] in DOT_DEFS,"Overlapping output type lacks a supported stock identity: "+str(desc["type"]))
        prim=graph_path+"/BridgeIdentity_"+hashlib.sha256(key.encode("utf8")).hexdigest()[:12]
        _need(prim not in used,"Identity node name collision: "+prim)
        used.add(prim)
        changes.append({"graph_output":key,"old_source":desc["source"],"identity_node":prim,
                        "new_source":prim+".outputs:out","node_def":DOT_DEFS[desc["type"]],"type":desc["type"]})
    return changes

def classify_texture_space(value):
    """Only explicit recognized source color spaces, never guess from filename."""
    if value in ("srgb_texture","sRGB","srgb"):return "sRGB"
    if value in ("lin_rec709","raw","none","Linear","linear"):return "Linear"
    return None

def diagnose_openpbr(weights,connections):
    """Report potential native legacy shading limits without changing any lobe."""
    found=[]
    if weights.get("transmission_weight")==0 and "transmission_weight" not in connections and "transmission_color" in connections:
        found.append({"code":"inactive_transmission_color_binding",
                      "message":"Zero transmission weight has a connected color; native opaque template may reject this inactive pin. No automatic input removal."})
    lobes=[]
    for key in ("transmission_weight","subsurface_weight","coat_weight","fuzz_weight","thin_film_weight"):
        if key in connections:
            lobes.append(key)
        elif key in weights and weights[key] is not None and weights[key]!=0:
            lobes.append(key)
    if len(lobes)>1:
        found.append({"code":"multiple_active_or_dynamic_lobes","lobes":lobes,
                      "message":"Native legacy renderer chooses mutually exclusive shading outputs; multilobe fidelity remains unqualified."})
    return found

def plan_texture_spaces(records):
    """Group source texture usages, retain unknowns/conflicts, and infer no normal role."""
    grouped=collections.defaultdict(list)
    for row in records:
        _need(isinstance(row,dict) and isinstance(row.get("asset"),str) and bool(row["asset"]),"Invalid texture declaration")
        grouped[row["asset"]].append(row)
    result={}
    for path,rows in sorted(grouped.items()):
        spaces={classify_texture_space(row.get("declared_space")) for row in rows}
        if any(row.get("explicit_transform") for row in rows):
            status="explicit_color_transform_unqualified"
            expected=None
        elif None in spaces:
            status="unknown_or_mixed_source_space"
            expected=None
        elif len(spaces)!=1:
            status="conflicting_source_space"
            expected=None
        else:
            status="declared"
            expected=next(iter(spaces))
        result[path]={"state":status,"expected_space":expected,"nodes":[r.get("node") for r in rows]}
    return result

def _sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()

def _safe_asset(source_root,relative):
    _need(isinstance(relative,str) and relative!="" and len(relative)<1024 and "\\" not in relative and not PureWindowsPath(relative).drive and not any(c in relative for c in ':<>|?*"'),"Only bounded relative local image assets admitted")
    p=PurePosixPath(relative)
    _need(not p.is_absolute() and all(x not in ("..","") and not x.endswith((" ",".")) for x in p.parts),"Unsafe source image path")
    source=source_root.joinpath(*p.parts).resolve()
    _need(source_root in source.parents and source.is_file() and source.suffix.lower() in IMAGE_EXT,"Missing, external or unsupported source image")
    _need(0<source.stat().st_size<=1024*1024*1024,"Image exceeds bounded size")
    return p,source

def _snapshot(stage,Sdf):
    connections={}
    prims={}
    properties={}
    assets=set()
    for prim in stage.Traverse():
        path=str(prim.GetPath())
        prims[path]=str(prim.GetTypeName())
        for attr in prim.GetAuthoredAttributes():
            p=str(attr.GetPath())
            edges=tuple(str(x) for x in attr.GetConnections())
            if edges:
                _need(all(stage.GetPropertyAtPath(Sdf.Path(x)) for x in edges),"Dangling USD property connection")
                connections[p]=edges
            value=attr.Get()
            # This helper is for static source shader declarations, not animated
            # material attributes whose composition/values need another audit.
            if ".inputs:" in p or ".outputs:" in p:
                _need(not attr.GetTimeSamples(),"Animated shader graph input outside normalization scope")
            meta={k:str(v) for k,v in attr.GetAllAuthoredMetadata().items() if k!="connectionPaths"}
            properties[p]=(str(attr.GetTypeName()),str(value),meta)
            if isinstance(value,Sdf.AssetPath) and value.path:assets.add(value.path)
    return connections,prims,properties,assets

def normalize_usda(source,destination_dir):
    """Optional private derivative only. Requires caller's existing USD Python
    bindings at invocation, not install time. Does not ask Unreal to import.
    """
    try:
        from pxr import Usd,Sdf,UsdShade
    except ImportError as exc:
        raise UnsupportedMaterialX("USD pxr bindings unavailable; use the installed Blender USD Python environment") from exc
    source=Path(source).resolve()
    dest=Path(destination_dir).resolve()
    _need(source.is_file() and source.suffix.lower()==".usda" and 0<source.stat().st_size<=64*1024*1024,"Expected bounded local USDA source")
    _need(not dest.exists(),"Destination must be a fresh isolated directory")
    layer=Sdf.Layer.FindOrOpen(str(source))
    _need(layer is not None and not layer.subLayerPaths,"Only single-layer inline USD material graphs admitted")
    # Composition dependencies can resolve content outside the source folder.
    if hasattr(layer,"GetCompositionAssetDependencies"):
        _need(not layer.GetCompositionAssetDependencies(),"External USD composition is outside this helper")
    stage=Usd.Stage.Open(layer)
    _need(stage is not None,"Could not open source USD")
    for prim in stage.Traverse():
        _need(not prim.HasAuthoredReferences() and not prim.HasAuthoredPayloads(),"Referenced or payload prim outside normalization scope")
    srcsha=_sha(source)
    before,prims,properties,assets=_snapshot(stage,Sdf)
    src_images={}
    total=0
    for rel in sorted(assets):
        p,original=_safe_asset(source.parent,rel)
        key=p.as_posix().casefold()
        _need(key not in src_images,"Ambiguous source image path")
        src_images[key]=(p,original)
        total+=original.stat().st_size
    _need(total<=4*1024*1024*1024,"Aggregate source image size exceeds bounded scope")
    changes=[]
    diagnostics=[]
    texture_records=[]
    for prim in stage.Traverse():
        path=str(prim.GetPath())
        if str(prim.GetTypeName())=="NodeGraph":
            upstream={}
            for child in prim.GetChildren():
                if str(child.GetTypeName())=="Shader":
                    upstream[str(child.GetPath())]=set()
            outputs={}
            for prop,edges in before.items():
                owner=_node(prop)
                if owner in upstream and ".inputs:" in prop:
                    upstream[owner].update(_node(t) for t in edges)
                elif owner==path and ".outputs:" in prop:
                    _need(len(edges)==1,"Multiple nodegraph output sources not supported")
                    attr=stage.GetAttributeAtPath(Sdf.Path(prop))
                    src=stage.GetAttributeAtPath(Sdf.Path(edges[0]))
                    _need(src and src.GetTypeName()==attr.GetTypeName(),"Nodegraph output/source type mismatch")
                    outputs[prop]={"source":edges[0],"type":str(attr.GetTypeName())}
            changes.extend(plan_output_wrappers(path,outputs,upstream,prims))
        elif str(prim.GetTypeName())=="Shader":
            shader=UsdShade.Shader(prim)
            ident=str(shader.GetIdAttr().Get() or "")
            if ident=="ND_open_pbr_surface_surfaceshader":
                vals={}
                connected=set()
                for pin in shader.GetInputs():
                    name=str(pin.GetBaseName())
                    if pin.GetAttr().GetConnections():connected.add(name)
                    if name.endswith("_weight"):vals[name]=pin.Get()
                for result in diagnose_openpbr(vals,connected):
                    diagnostics.append(dict(result,node=path))
            if ident.startswith("ND_normalmap_") and shader.GetInput("normal") and shader.GetInput("normal").GetAttr().GetConnections():
                diagnostics.append({"code":"layered_normal_unqualified","node":path,
                         "message":"Connected underlying normal in normalmap requires native layering qualification; no flattening performed."})
            if ident.startswith("ND_image_"):
                pin=shader.GetInput("file")
                value=pin.Get() if pin else None
                if isinstance(value,Sdf.AssetPath) and value.path:
                    space=pin.GetAttr().GetMetadata("colorSpace")
                    # Detect explicit color conversion reachable downstream. This
                    # is conservative: no automatic hardware decode in such cases.
                    downstream=collections.defaultdict(set)
                    for consumer,edges in before.items():
                        for v in edges:downstream[_node(v)].add(_node(consumer))
                    seen=set();stack=list(downstream[path]);transform=False
                    while stack:
                        node=stack.pop()
                        if node in seen:continue
                        seen.add(node)
                        other=UsdShade.Shader(stage.GetPrimAtPath(node))
                        other_id=str(other.GetIdAttr().Get() or "") if other else ""
                        if other_id.startswith(("ND_srgb_texture_to_lin_rec709","ND_lin_rec709_to_srgb_texture","ND_srgb_displayp3_to_lin_rec709")):
                            transform=True
                        stack.extend(downstream[node])
                    texture_records.append({"node":path,"asset":PurePosixPath(value.path).as_posix(),
                            "declared_space":str(space) if space is not None else None,"explicit_transform":transform})
    for change in changes:
        attr=stage.GetAttributeAtPath(Sdf.Path(change["graph_output"]))
        prior=stage.GetAttributeAtPath(Sdf.Path(change["old_source"]))
        typ=attr.GetTypeName()
        _need(prior and prior.GetTypeName()==typ,"Identity wrapper source type mismatch")
        shader=UsdShade.Shader.Define(stage,Sdf.Path(change["identity_node"]))
        shader.CreateIdAttr(change["node_def"])
        shader.CreateInput("in",typ).GetAttr().SetConnections([Sdf.Path(change["old_source"])])
        new=shader.CreateOutput("out",typ)
        attr.SetConnections([new.GetAttr().GetPath()])
    # Existing source layer never saved or altered on disk, only the derivative.
    dest.mkdir(parents=True,exist_ok=False)
    texture_hashes={}
    for p,original in src_images.values():
        target=dest.joinpath(*p.parts)
        target.parent.mkdir(parents=True,exist_ok=True)
        with original.open("rb") as src,target.open("xb") as dst:shutil.copyfileobj(src,dst)
        texture_hashes[p.as_posix()]=_sha(target)
        _need(texture_hashes[p.as_posix()]==_sha(original),"Copied source image hash mismatch")
    target=dest/"normalized.usda"
    _need(bool(stage.GetRootLayer().Export(str(target))),"USD derivative export failed")
    _need(_sha(source)==srcsha,"Source USD changed during normalization")
    derived=Usd.Stage.Open(str(target))
    after,next_prims,next_properties,new_assets=_snapshot(derived,Sdf)
    _need(set(next_prims)-set(prims)=={c["identity_node"] for c in changes} and all(next_prims.get(k)==v for k,v in prims.items()),"Original prim set/type changed")
    _need(all(next_properties.get(k)==v for k,v in properties.items()) and new_assets==assets,"Original authored values/metadata changed")
    changed={c["graph_output"]:c for c in changes}
    _need(all(after.get(k)==v for k,v in before.items() if k not in changed),"Unrelated connection changed")
    for c in changes:
        _need(after.get(c["graph_output"])==(c["new_source"],) and after.get(c["identity_node"]+".inputs:in")== (c["old_source"],),"Identity connection readback failed")
    _need(set(after)-set(before)=={c["identity_node"]+".inputs:in" for c in changes},"Unexpected derivative connection")
    result={"state":"normalized_usda_private_candidate","source_sha256":srcsha,"derivative_sha256":_sha(target),
            "source_bytes":source.stat().st_size,"derivative_bytes":target.stat().st_size,
            "before_prims":len(prims),"after_prims":len(next_prims),
            "before_connections":len(before),"after_connections":len(after),"changes":changes,
            "textures":texture_hashes,"texture_bytes":total,"texture_space_plan":plan_texture_spaces(texture_records),
            "diagnostics":diagnostics,"native_import":"not_run",
            "limitations":["Source declarations and DAG only; no rendered shader equivalence",
                           "No automatic lobe removal, normal conversion or color-space repair"]}
    with (dest/"normalization-receipt.json").open("x",encoding="utf8") as f:json.dump(result,f,indent=2)
    return result
