"""Opt-in native static scene FBX export, isolated from the asset bundle API.

The scene manifest records source identity, hierarchy and matrices. Native
Interchange must establish actor/geometry creation and coordinate conversion.
This module does not claim scene reconstruction or change export_bundle.
"""

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from . import _write_image, _prove_grayscale
from .character_transfer import _animation_present, _names, scene_fps
from .pbr_export import analyse_material
from .bridge_scene import FINGERPRINT_SCOPE, plan_scene


MAX_OBJECTS = 512


def _id(obj):
    return obj.as_pointer() if hasattr(obj, "as_pointer") else id(obj)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _matrix(value, label):
    rows = [list(row) for row in value]
    if len(rows) != 4 or any(len(row) != 4 for row in rows):
        raise ValueError("Expected 4x4 " + label + " transform")
    rows = [[float(x) for x in row] for row in rows]
    if any(not math.isfinite(x) for row in rows for x in row):
        raise ValueError("Nonfinite " + label + " transform")
    if any(abs(x - expected) > 1.e-6 for x, expected in zip(rows[3], (0., 0., 0., 1.))):
        raise ValueError("Non-affine " + label + " transform")
    columns = [[rows[i][j] for i in range(3)] for j in range(3)]
    magnitudes = [math.sqrt(_dot(col, col)) for col in columns]
    if any(x <= 1.e-8 for x in magnitudes):
        raise ValueError("Singular " + label + " transform")
    a, b, c = [[x / n for x in col] for n, col in zip(magnitudes, columns)]
    if max(abs(_dot(a,b)), abs(_dot(a,c)), abs(_dot(b,c))) > 1.e-5:
        raise ValueError("Sheared " + label + " transform requires separate qualification")
    determinant = _dot(a, (b[1]*c[2]-b[2]*c[1], b[2]*c[0]-b[0]*c[2], b[0]*c[1]-b[1]*c[0]))
    if determinant < 0.9999:
        raise ValueError("Reflected or non-orthogonal " + label + " transform is outside static scene scope")
    return [x for row in rows for x in row]


def _multiply(a, b):
    return [sum(a[i*4+k] * b[k*4+j] for k in range(4))
            for i in range(4) for j in range(4)]


def scene_preflight(scene, selected_objects):
    """Inspect explicit selected static hierarchy without Blender writes.

    Returns {scene, materials, uv_owners} for the existing material analyzer.
    Instance identity is shared mesh datablock + ordered material slots; this
    does not assert that a target importer deduplicates geometry.
    """
    objects = sorted(selected_objects, key=lambda obj: obj.name)
    if not 1 <= len(objects) <= MAX_OBJECTS:
        raise ValueError("Select 1..512 explicit scene objects")
    if not any(obj.type == "MESH" for obj in objects):
        raise ValueError("Select at least one static scene mesh")
    _names([obj.name for obj in objects], "scene object", native=True)
    ids = {_id(obj): obj for obj in objects}
    units = scene.unit_settings
    scale = float(units.scale_length)
    if units.system not in ("NONE", "METRIC", "IMPERIAL") or not math.isfinite(scale) or scale <= 0:
        raise ValueError("Invalid source scene units")

    records, materials, uv_owners = [], {}, {}
    mesh_owners = {}
    material_aliases = {}
    for obj in objects:
        if obj.type not in ("MESH", "EMPTY"):
            raise ValueError("Static scene selection permits only MESH and plain EMPTY objects: " + obj.name)
        if (getattr(obj, "instance_type", "NONE") != "NONE" or getattr(obj, "constraints", ())
                or _animation_present(getattr(obj, "animation_data", None))
                or getattr(obj, "hide_viewport", False) or getattr(obj, "hide_render", False)):
            raise ValueError("Instanced collections, constraints, animation and hidden scene nodes are not transferred: " + obj.name)
        parent = getattr(obj, "parent", None)
        if parent is not None and getattr(obj, "parent_type", "OBJECT") != "OBJECT":
            raise ValueError("Unsupported non-object parent binding: " + obj.name)
        visited = {_id(obj)}
        ancestor = parent
        while ancestor is not None:
            key = _id(ancestor)
            if key not in ids:
                raise ValueError("Select the complete parent hierarchy: " + ancestor.name)
            if key in visited:
                raise ValueError("Cyclic source parent hierarchy")
            visited.add(key)
            ancestor = getattr(ancestor, "parent", None)
        local = _matrix(obj.matrix_local, obj.name + " local")
        world = _matrix(obj.matrix_world, obj.name + " world")
        record = {"name": obj.name, "type": obj.type, "parent": parent.name if parent is not None else None,
                  "data_name": None, "material_slots": [], "matrix_world": world, "matrix_local": local}

        if obj.type == "EMPTY":
            if getattr(obj, "data", None) is not None or getattr(obj, "empty_display_type", "") == "IMAGE":
                raise ValueError("Only plain transform empties are supported: " + obj.name)
        else:
            data = obj.data
            if (obj.find_armature() is not None or getattr(obj, "modifiers", ())
                    or _animation_present(getattr(data, "animation_data", None))):
                raise ValueError("Scene geometry gate requires static unmodified meshes: " + obj.name)
            keys = getattr(data, "shape_keys", None)
            if keys is not None and (len(keys.key_blocks) > 1 or _animation_present(getattr(keys, "animation_data", None))):
                raise ValueError("Morph-bearing scene geometry requires separate qualification: " + obj.name)
            if not len(data.vertices) or not len(data.polygons):
                raise ValueError("Mesh has no geometry: " + obj.name)
            _names([data.name], "mesh data", native=True)
            if not len(obj.material_slots):
                raise ValueError("Every mesh needs at least one material: " + obj.name)
            uvs = data.uv_layers
            first = uvs[0].name if len(uvs) else None
            rendered = next((uv.name for uv in uvs if uv.active_render), None)
            names = []
            for slot in obj.material_slots:
                mat = slot.material
                if mat is None:
                    raise ValueError("Empty material slot on " + obj.name)
                _names([mat.name], "material")
                folded = mat.name.casefold()
                alias = mat.name.replace(" ", "_").casefold()
                if ((folded in materials and _id(materials[folded]) != _id(mat))
                        or (alias in material_aliases and material_aliases[alias] != mat.name)):
                    raise ValueError("Ambiguous source material name/slot alias: " + mat.name)
                material_aliases[alias] = mat.name
                materials[folded] = mat
                names.append(mat.name)
                uv_owners.setdefault(folded, []).append((first, rendered))
            folded_data = data.name.casefold()
            owner = (_id(data), tuple(names))
            if folded_data in mesh_owners and mesh_owners[folded_data] != owner:
                raise ValueError("Shared mesh identity has material override or ambiguous data name: " + data.name)
            mesh_owners[folded_data] = owner
            record["data_name"], record["material_slots"] = data.name, names
        records.append(record)
    indexed = {record["name"]: record for record in records}
    for record in records:
        local, world = record["matrix_local"], record["matrix_world"]
        expected = _multiply(indexed[record["parent"]]["matrix_world"], local) if record["parent"] else local
        if any(not math.isclose(a, b, rel_tol=1.e-5, abs_tol=1.e-5) for a,b in zip(expected, world)):
            raise ValueError("Local/world transform does not match selected parent hierarchy: " + record["name"])
    return {"scene": {"unit_system": units.system, "scale_length": scale, "fps": scene_fps(scene),
                      "objects": records}, "materials": materials, "uv_owners": uv_owners}


# A bounded source fingerprint is not a full native FBX identity or target readback.
MAX_FINGERPRINT_ELEMENTS = 2_000_000


def _file_sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def mesh_fingerprint(data):
    """Stream the explicit static source geometry fields without editing Blender.

    Geometry is hashed once per source mesh data block. Non-fingerprinted
    attributes are flagged rather than silently claiming complete equivalence.
    """
    h = hashlib.sha256()
    def put(value):
        h.update(json.dumps(value, ensure_ascii=False, allow_nan=False,
                            separators=(",", ":")).encode("utf-8"))
        h.update(b"\n")
    def floats(value):
        row = [float(x) for x in value]
        if any(not math.isfinite(x) for x in row):
            raise ValueError("Nonfinite mesh field in source fingerprint")
        return row
    uvs = data.uv_layers
    total = len(data.vertices) + len(data.edges) + len(data.loops) + len(data.polygons)
    total += sum(len(uv.data) for uv in uvs)
    normals = getattr(data, "corner_normals", ())
    total += len(normals)
    if total > MAX_FINGERPRINT_ELEMENTS:
        raise ValueError("Source geometry fingerprint exceeds bounded observation budget")
    put([FINGERPRINT_SCOPE, len(data.vertices), len(data.edges), len(data.loops), len(data.polygons)])
    for v in data.vertices:
        put(floats(v.co))
    for e in data.edges:
        put([*[int(i) for i in e.vertices], bool(getattr(e, "use_edge_sharp", False)),
             bool(getattr(e, "use_seam", False))])
    for loop in data.loops:
        put([int(loop.vertex_index), int(loop.edge_index)])
    for poly in data.polygons:
        put([int(poly.loop_start), int(poly.loop_total),
             int(poly.material_index), bool(poly.use_smooth)])
    put(["corner_normals", len(normals)])
    untracked = set()
    if len(normals) != len(data.loops):
        untracked.add("corner_normals_unavailable")
    for n in normals:
        put(floats(n.vector))
    put(["uv_layers", len(uvs)])
    for uv in uvs:
        put([uv.name, bool(uv.active_render), len(uv.data)])
        for row in uv.data:
            put(floats(row.uv))
    # Named attributes not represented above are deliberately not evidence of
    # equality. This includes color/crease/bevel/custom attributes. Selection
    # attributes also conservatively block an unchanged-geometry inference.
    covered = {"position", "material_index", "sharp_face", "sharp_edge",
               ".edge_verts", ".corner_vert", ".corner_edge"} | {uv.name for uv in uvs}
    for attr in getattr(data, "attributes", ()):
        if attr.name not in covered:
            untracked.add("attribute:" + attr.name)
    put(sorted(untracked))
    return {"scope": FINGERPRINT_SCOPE, "sha256": h.hexdigest(), "untracked": sorted(untracked),
            "vertices": len(data.vertices), "edges": len(data.edges), "loops": len(data.loops),
            "polygons": len(data.polygons), "uv_layers": len(uvs)}


def scene_geometry_fingerprints(selected_objects):
    """One fingerprint per already-preflighted shared source mesh data block."""
    observed, owners = {}, {}
    budget = 0
    for obj in selected_objects:
        if obj.type != "MESH":
            continue
        name = obj.data.name
        if name in owners:
            if owners[name] != _id(obj.data):
                raise ValueError("Ambiguous source geometry name")
            continue
        owners[name] = _id(obj.data)
        data = obj.data
        budget += (len(data.vertices) + len(data.edges) + len(data.loops) + len(data.polygons)
                   + sum(len(uv.data) for uv in data.uv_layers)
                   + len(getattr(data, "corner_normals", ())))
        if budget > MAX_FINGERPRINT_ELEMENTS:
            raise ValueError("Source scene fingerprint exceeds aggregate observation budget")
        observed[name] = mesh_fingerprint(data)
    return observed


def export_scene_bundle(context, output_dir, *, include_source_plan=False):
    """Write a fresh static scene bundle; all source objects/settings unchanged.

    Native FBX scene transfer, not target actor reconstruction. This first gate
    accepts explicit plain static meshes/empties and direct supported material
    graphs; use the existing per-asset exporter for rigging/animation/morphs.
    """
    import bpy

    if bpy.app.version[:2] < (4, 2) or context.mode != "OBJECT":
        raise ValueError("Blender 4.2+ Object Mode is required")
    output = Path(output_dir).expanduser().absolute()
    if os.path.lexists(output) or not output.parent.is_dir():
        raise ValueError("Choose a new scene bundle directory under an existing parent")
    planned = scene_preflight(context.scene, context.selected_objects)
    fingerprints = scene_geometry_fingerprints(context.selected_objects) if include_source_plan else None
    with tempfile.TemporaryDirectory(prefix=".blender-ue-scene-", dir=output.parent) as scratch:
        staging = Path(scratch) / "bundle"
        staging.mkdir()
        files, grayscale = {}, {}

        def save_image(image):
            key = _id(image)
            if key not in files:
                files[key] = _write_image(image, staging, bpy)
            return files[key]

        def grayscale_proof(image):
            key = _id(image)
            if key not in grayscale:
                grayscale[key] = _prove_grayscale(image, staging / save_image(image))
            return grayscale[key]

        materials, warnings = [], []
        for key, mat in sorted(planned["materials"].items()):
            record, notes = analyse_material(mat, planned["uv_owners"][key], save_image, strict=True,
                                             grayscale_proof=grayscale_proof)
            materials.append(record)
            warnings.extend(notes)
        # As with the existing asset bundle, retain only admitted payloads.
        used = {desc["path"] for mat in materials for desc in mat["textures"].values()}
        root = staging / "textures"
        if root.is_dir():
            for path in root.iterdir():
                if path.is_file() and path.relative_to(staging).as_posix() not in used:
                    path.unlink()
        fbx = staging / "scene.fbx"
        result = bpy.ops.export_scene.fbx(
            filepath=str(fbx), use_selection=True, object_types={"MESH", "EMPTY"},
            use_mesh_modifiers=False, add_leaf_bones=False, bake_anim=False,
            mesh_smooth_type="FACE", axis_forward="-Z", axis_up="Y", path_mode="STRIP",
            embed_textures=False, use_custom_props=False)
        if "FINISHED" not in result or not fbx.is_file() or fbx.stat().st_size <= 0:
            raise RuntimeError("Native Blender FBX scene export did not create a file")
        manifest = {"kind": "scene_bundle", "schema_version": 1, "fbx": fbx.name,
                    "materials": materials, "warnings": warnings, "scene": planned["scene"]}
        if include_source_plan:
            manifest["source_plan"] = plan_scene(
                manifest, fingerprints, _file_sha256(fbx))
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        if os.path.lexists(output):
            raise FileExistsError("Destination appeared during export; no existing files overwritten")
        staging.rename(output)
    return manifest
