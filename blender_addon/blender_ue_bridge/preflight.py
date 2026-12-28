"""Read-only artist preflight for the selected UnrealBlender export scope.

Reports the current exporter admission decisions, never a rendering, FBX or
Unreal qualification. Inspection invokes the shared validators with callbacks
which open/read source bytes and validate bake requests, but never write a
payload, run Cycles, change selection, evaluate animation or edit the scene.
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from textwrap import wrap
from types import SimpleNamespace

from .pbr_export import UnsupportedGraph, analyse_material
from .character_transfer import character_record

STATUSES = ("direct", "bake", "unsupported", "separate", "missing")
DOMAINS = ("selection", "geometry", "rig", "animation", "morph", "material",
           "texture", "groom", "other", "scene")
_ERRORS = (ValueError, OSError, RuntimeError, AttributeError, TypeError)


def _key(value):
    return value.as_pointer() if hasattr(value, "as_pointer") else id(value)


def _name(value):
    return str(getattr(value, "name", "<unnamed>"))


def _status_error(exc):
    # The shared image/selection checks have public-facing diagnostics. IOError
    # details can include paths and are reported without the machine-specific path.
    if isinstance(exc, OSError):
        return "missing", "Source data could not be read"
    message = str(exc)
    missing = ("missing source", "source not found", "no saved or packed source", "empty material slot",
               "no material assigned", "also select the armature", "select at least one mesh")
    return ("missing" if any(token in message.lower() for token in missing) else "unsupported", message)


def _row(domain, name, status, reason, recommendation="", **details):
    if status not in STATUSES:
        raise ValueError("Invalid preflight status")
    row = {"domain": domain, "name": name, "status": status, "reason": reason,
           "recommendation": recommendation}
    if details:
        row["details"] = details
    return row


def _counts(rows):
    counter = Counter(r["status"] for r in rows)
    total = len(rows)
    return {"inspected": total, **{status: counter[status] for status in STATUSES},
            "direct_percent": round(100 * counter["direct"] / total, 1) if total else None,
            "bake_percent": round(100 * counter["bake"] / total, 1) if total else None}


def _has_animation(data):
    if not data:
        return False
    return bool(getattr(data, "action", None) or list(getattr(data, "drivers", ()))
                or any(list(getattr(t, "strips", ())) for t in getattr(data, "nla_tracks", ())))


def _rig_details(rig):
    bones = list(rig.data.bones)
    animation = getattr(rig, "animation_data", None)
    return dict(bones=len(bones), deform_bones=sum(bool(b.use_deform) for b in bones),
                constraints=len(getattr(rig, "constraints", ())) + sum(
                    len(getattr(bone, "constraints", ())) for bone in getattr(getattr(rig, "pose", None), "bones", ())),
                drivers=len(getattr(animation, "drivers", ())),
                nla_strips=sum(len(getattr(t, "strips", ())) for t in getattr(animation, "nla_tracks", ())))


def _image_refs(material):
    """Inventory referenced image nodes, including inactive branches by design."""
    visited = set()
    stack = [getattr(material, "node_tree", None)]
    while stack:
        tree = stack.pop()
        if tree is None or _key(tree) in visited:
            continue
        visited.add(_key(tree))
        for node in tree.nodes:
            image = getattr(node, "image", None)
            if image is not None or node.type == "TEX_IMAGE":
                yield node, image
            if node.type == "GROUP":
                stack.append(node.node_tree)


def _redact(report, values):
    """Omit machine-specific raw/resolved path values, even in diagnostics."""
    replacements = sorted(((v, "<source path omitted>") for v in values if v),
                          key=lambda pair: -len(pair[0]))
    # Paths occasionally occur in artist datablock names or other diagnostics.
    absolute = re.compile(r"(?i)(?:[a-z]:[\\/]|\\\\)[^\r\n]+")

    def clean(value):
        if isinstance(value, str):
            for original, substitute in replacements:
                value = value.replace(original, substitute)
            return absolute.sub("<source path omitted>", value)
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        return value
    return clean(report)


def inspect_selection(context, *, include_source_paths=False, surface_profiles=None,
                      inspect_static_scene=False, bpy_module=None):
    """Return JSON-compatible observations; no output files or data edits."""
    # These functions are the exact validation paths used by export_bundle.
    from . import (_selection_contract, _material_owners, _image_source, _apply_surface_profile,
                   _image_header, _prove_grayscale)
    from .bake_channels import MAX_CHANNELS, validate_bake_request, validate_source
    if bpy_module is None:
        import bpy as bpy_module
    rows = []

    def add(*args, **kwargs):
        rows.append(_row(*args, **kwargs))

    objects = sorted(list(context.selected_objects), key=_name)
    meshes = [o for o in objects if o.type == "MESH"]
    arms = [o for o in objects if o.type == "ARMATURE"]
    actual_rigs = { _key(r): r for r in arms }
    bound = defaultdict(list)
    for mesh in meshes:
        rig = mesh.find_armature()
        if rig is not None:
            actual_rigs[_key(rig)] = rig
            bound[_key(rig)].append(mesh)
    try:
        _, _, _, mesh_type = _selection_contract(context)
        selection_ok = True
        add("selection", "Current selection", "direct", f"Shared {mesh_type} selection rules admit this scope",
            "Inspect component blockers below before export", mesh_type=mesh_type)
    except _ERRORS as exc:
        selection_ok = False
        state, reason = _status_error(exc)
        add("selection", "Current selection", state, reason,
            "Select only static meshes, or meshes and their one controlling armature, in Object Mode")

    # Inspect individual source geometry via the same selection contract. This
    # is hypothetical scope only: no select_set or evaluated modifier geometry.
    for mesh in meshes:
        rig = mesh.find_armature()
        selected_rig = rig is not None and any(rig == arm for arm in arms)
        mods = [m.type for m in getattr(mesh, "modifiers", ()) if m.type != "ARMATURE"
                and (getattr(m, "show_viewport", True) or getattr(m, "show_render", True))]
        details = dict(vertices=len(mesh.data.vertices), polygons=len(mesh.data.polygons),
                       armature=_name(rig) if rig is not None else None,
                       selected_modifier_types=mods, uv_layers=len(mesh.data.uv_layers),
                       material_slots=len(mesh.material_slots))
        try:
            _, _, _, kind = _selection_contract(SimpleNamespace(mode=context.mode,
                selected_objects=[mesh] + ([rig] if selected_rig else [])))
            details["mesh_type"] = kind
            if not details["vertices"] or not details["polygons"]:
                add("geometry", _name(mesh), "missing", "No polygonal mesh geometry", "Provide a mesh with faces", **details)
            elif mods:
                add("geometry", _name(mesh), "separate", "Base mesh scope only; active non-armature modifiers are not evaluated by the bridge",
                    "Qualify evaluated modifier output separately; preserve the authored source", **details)
            elif not selection_ok:
                add("geometry", _name(mesh), "separate", "Individual mesh selection admits; current combined selection does not",
                    "Export an explicit compatible selection separately", **details)
            else:
                add("geometry", _name(mesh), "direct", "Mesh selection passes; base geometry only",
                    "Native FBX/import still requires qualification", **details)
        except _ERRORS as exc:
            state, reason = _status_error(exc)
            add("geometry", _name(mesh), state, reason, "Resolve the mesh/armature selection", **details)

    for rig_key, rig in sorted(actual_rigs.items(), key=lambda x: _name(x[1])):
        rig_meshes = bound.get(rig_key, [])
        detail = _rig_details(rig)
        detail["bound_meshes_in_scope"] = len(rig_meshes)
        if not any(rig == arm for arm in arms):
            add("rig", _name(rig), "missing", "Controlling armature is not selected", "Select the armature with its mesh", **detail)
        elif not rig_meshes:
            add("rig", _name(rig), "separate", "No selected mesh is controlled by this armature", "Exclude or choose the matching mesh", **detail)
        elif not selection_ok or detail["constraints"] or detail["drivers"]:
            add("rig", _name(rig), "separate", "Rig ownership inspected; combined scope or rig controls require separate qualification",
                "Use one compatible rig scope; do not infer transferred control or driver behavior", **detail)
        else:
            add("rig", _name(rig), "direct", "Shared skeletal selection admits; raw skeleton/skin candidate only",
                "Verify bones and skinning in Unreal independently", **detail)

        anim = getattr(rig, "animation_data", None)
        if _has_animation(anim):
            action = getattr(anim, "action", None)
            detail = dict(active_action=_name(action) if action else None,
                          active_clips=1 if action else 0,
                          nla_strips=detail["nla_strips"], drivers=detail["drivers"])
            try:
                record = character_record(context.scene, meshes, arms, True, False, sample_constraints=False)
                if not selection_ok or arms[0] != rig:
                    add("animation", _name(rig), "separate", "Another scope must be selected for this observed clip",
                        "Choose one intended mesh/armature and run preflight again", **detail)
                else:
                    add("animation", _name(rig), "direct", "Shared character animation admission passes for the active clip only",
                        "Enable Export active bone animation; qualify native clip readback", clip=record["animation"], **detail)
            except _ERRORS as exc:
                state, reason = _status_error(exc)
                if (not selection_ok or len(meshes) != 1 or len(arms) != 1
                        or "separate opt-in qualification" in reason.lower()):
                    state = "separate"
                add("animation", _name(rig), state, reason, "Qualify a directly active, explicit supported bone animation clip", **detail)

    for mesh in meshes:
        if _has_animation(getattr(mesh, "animation_data", None)):
            add("animation", _name(mesh), "separate", "Mesh-object animation is not the supported active armature clip",
                "Qualify this animation path separately")
        keys = getattr(mesh.data, "shape_keys", None)
        blocks = list(keys.key_blocks) if keys is not None else []
        if len(blocks) > 1:
            n = len(blocks) - 1
            try:
                record = character_record(context.scene, meshes, arms, False, True, sample_constraints=False)
                if not selection_ok or meshes[0] != mesh:
                    add("morph", _name(mesh), "separate", "This observed target set requires a compatible selection",
                        "Select one intended skeletal mesh and its rig", targets=n)
                else:
                    add("morph", _name(mesh), "direct", "Shared Basis-relative morph admission passes",
                        "Enable morph export; independently verify native names/deformation", targets=len(record["morph_targets"]))
            except _ERRORS as exc:
                state, reason = _status_error(exc)
                if not selection_ok or len(meshes) != 1 or len(arms) != 1:
                    state = "separate"
                add("morph", _name(mesh), state, reason, "Provide neutral, supported relative targets; qualify driven controls separately", targets=n)
        for system in getattr(mesh, "particle_systems", ()):
            if getattr(getattr(system, "settings", None), "type", None) == "HAIR":
                add("groom", _name(mesh) + " / " + _name(system), "separate", "Particle hair is not mesh material transfer",
                    "Use the qualified host-specific groom export/import path")
    for obj in objects:
        if obj.type == "CURVES":
            add("groom", _name(obj), "separate", "Curves/hair object detected; no groom payload is produced",
                "Inspect and qualify the groom path independently")
        elif obj.type not in ("MESH", "ARMATURE"):
            add("other", _name(obj), "separate", f"{obj.type} is outside this mesh/armature payload",
                "Use the relevant native scene or curve workflow")

    # Shared material-owner validation. On failure, inventory the exact valid
    # mesh subset without silently dropping invalid owners from the report.
    all_materials = {}
    owner_ids = defaultdict(set)
    for mesh in meshes:
        for slot in mesh.material_slots:
            material = slot.material
            if material is not None:
                all_materials[_key(material)] = material
                owner_ids[_key(material)].add(_key(mesh))
    valid_meshes = meshes
    try:
        mats, owners, owner_meshes = _material_owners(meshes)
    except _ERRORS as exc:
        state, reason = _status_error(exc)
        add("selection", "Material binding scope", state, reason, "Repair missing or ambiguous material assignments")
        valid_meshes = []
        for mesh in meshes:
            try:
                _material_owners([mesh])
                valid_meshes.append(mesh)
            except _ERRORS as part_exc:
                state, reason = _status_error(part_exc)
                add("material", _name(mesh) + " / material slots", state, reason,
                    "Repair the source slot assignments", material_slots=len(mesh.material_slots))
        try:
            mats, owners, owner_meshes = _material_owners(valid_meshes)
        except _ERRORS:
            # Cross-mesh duplicate names remain invalid; do not guess identity.
            mats, owners, owner_meshes = {}, {}, {}

    surface_profiles = {} if surface_profiles is None else surface_profiles
    if not isinstance(surface_profiles, dict) or not set(surface_profiles) <= {m.name for m in mats.values()}:
        add("selection", "Explicit surface profiles", "unsupported",
            "Surface profiles must reference exact selected material names", "Specify exact material target policies")
        surface_profiles = {}

    def target_profile(record):
        if record["name"] in surface_profiles:
            _apply_surface_profile(record, surface_profiles[record["name"]])
            return {"target_surface_profile": record["surface_profile"],
                    "target_policy_note": "Explicit target policy; source renderer equivalence is not asserted"}
        return {}

    images, refs, paths, cached = {}, defaultdict(set), set(), {}
    for material in sorted(all_materials.values(), key=_name):
        for node, image in _image_refs(material):
            if image is None:
                add("texture", _name(material) + " / " + _name(node), "missing", "Image Texture node has no assigned image",
                    "Assign the intended original image; this node may be an inactive branch")
                continue
            k = _key(image)
            images[k] = image
            refs[k].add((_key(material), _key(node)))
            raw = getattr(image, "filepath", "")
            if raw:
                paths.add(raw)
                try:
                    paths.add(str(bpy_module.path.abspath(raw, library=getattr(image, "library", None))))
                except _ERRORS:
                    pass

    def check_source(image):
        key = _key(image)
        if key not in cached:
            try:
                with _image_source(image, bpy_module) as source:
                    ext, _ = _image_header(source, image)
                cached[key] = (True, ext, "")
            except _ERRORS as exc:
                state, reason = _status_error(exc)
                cached[key] = (False, state, reason)
        ok, kind, reason = cached[key]
        if not ok:
            raise UnsupportedGraph(reason)
        return "preflight-only/image-" + str(key) + kind

    gray_cache = {}
    def gray_proof(image):
        key = _key(image)
        if key not in gray_cache:
            check_source(image)
            encoded = None if getattr(image, "packed_file", None) else Path(bpy_module.path.abspath(
                image.filepath, library=getattr(image, "library", None)))
            gray_cache[key] = _prove_grayscale(image, encoded)
        return gray_cache[key]

    analyzed = set()
    total_bake = 0
    for key, mat in sorted(mats.items()):
        mid = _key(mat)
        analyzed.add(mid)
        complete = {_key(m) for m in owner_meshes[key]} == owner_ids[mid]
        if not complete:
            add("material", _name(mat), "separate", "Some material owners have invalid slot bindings; full UV ownership cannot be checked",
                "Repair owner assignments before inspecting this material")
            continue
        try:
            result, warnings = analyse_material(mat, owners[key], check_source, strict=True, grayscale_proof=gray_proof)
            profile = target_profile(result)
            add("material", _name(mat), "direct", "Shared strict material admission passes using read-only source checks",
                "Export and qualify actual native material/texture assignment", direct_texture_roles=sorted(result["textures"]), warnings=warnings, **profile)
            continue
        except _ERRORS as exc:
            direct_state, direct_reason = _status_error(exc)
        pending = []
        def dry_bake(material, socket, role, uv_layers):
            if total_bake + len(pending) >= MAX_CHANNELS:
                raise UnsupportedGraph("bundle exceeds the 16-channel bake budget")
            # Exact shared request validator, no ChannelBaker or Cycles work.
            repeat = validate_bake_request(socket, role, uv_layers, owner_meshes[key])
            # The real baker also checks existence/readability before Cycles.
            # Reuse exact read-only source opening (do not demand PNG/JPEG on
            # the native bake path, which can decode other authored formats).
            for image in validate_source(socket, uv_layers):
                with _image_source(image, bpy_module) as source:
                    if not source.read(1):
                        raise UnsupportedGraph("missing source image bytes: " + _name(image))
                if not image.size[0] or not image.size[1]:
                    raise UnsupportedGraph("unreadable source image: " + _name(image))
            pending.append(role)
            color = role in ("base_color", "emissive")
            return {"path": "preflight-only/bake-" + role + ".png", "channel": "rgb" if color else "r",
                    "color_space": "sRGB" if color else "Linear", "addressing": "wrap" if repeat else "clamp"}
        dry_bake.resolution = 64
        try:
            result, warnings = analyse_material(mat, owners[key], check_source, strict=True,
                                                 grayscale_proof=gray_proof, bake_texture=dry_bake)
            if not pending:
                raise UnsupportedGraph("No validated bounded channel requests follow the strict rejection")
            profile = target_profile(result)
            total_bake += len(pending)
            add("material", _name(mat), "bake", "Shared bounded bake request validation passes; no pixels baked or validated",
                "Opt in to a bounded UV0 bake and qualify resulting textures", bake_texture_roles=pending,
                direct_rejection=direct_reason, warnings=warnings, **profile)
        except _ERRORS as exc:
            bake_state, bake_reason = _status_error(exc)
            final = "missing" if "missing" in (direct_state, bake_state) else "unsupported"
            add("material", _name(mat), final, direct_reason, "Resolve the guarded graph/source boundary before export; no silent fallback",
                bounded_bake_rejection=bake_reason)
    for key, mat in sorted(all_materials.items(), key=lambda x: _name(x[1])):
        if key not in analyzed:
            add("material", _name(mat), "separate", "Material-owner binding did not admit its complete source scope",
                "Resolve material slot/identity errors and rerun")

    # Source inventory is separate from material admission; disconnected image
    # nodes still count as referenced, not as validated material inputs.
    for key, img in sorted(images.items(), key=lambda x: _name(x[1])):
        details = dict(reference_nodes=len(refs[key]), packed=bool(getattr(img, "packed_file", None)),
                       source_kind=getattr(img, "source", None))
        if include_source_paths:
            details["source_path"] = getattr(img, "filepath", "")
        if getattr(img, "source", None) != "FILE":
            add("texture", _name(img), "separate", "Non-file image source requires separate representation",
                "Qualify the image source or explicitly convert it", **details)
            continue
        try:
            check_source(img)
            add("texture", _name(img), "direct", "Shared source read and encoded PNG/JPEG signature check passes; not decoder or shader proof",
                "Verify actual native texture decoding and material use", **details)
        except _ERRORS:
            _, state, reason = cached[key]
            add("texture", _name(img), state, reason, "Recover exact original source or perform an explicit supported conversion", **details)

    if inspect_static_scene:
        # This is a *different* source-only optional route: use its actual
        # hierarchy validator and material-owner result, not ordinary mesh
        # selection logic. It is absent from the default install ZIP until
        # native scene reconstruction is qualified.
        try:
            from importlib import import_module
            scene_preflight = import_module(".scene_export", __package__).scene_preflight
        except ImportError:
            add("scene", "Selected static scene", "separate", "Source-only scene exporter is not installed",
                "Use the currently available ordinary asset path")
        else:
            try:
                if context.mode != "OBJECT":
                    raise ValueError("Scene preflight requires Object Mode")
                plan = scene_preflight(context.scene, objects)
                scene_materials = plan["materials"]
                material_errors = []
                for key, mat in sorted(scene_materials.items()):
                    try:
                        analyse_material(mat, plan["uv_owners"][key], check_source, strict=True, grayscale_proof=gray_proof)
                    except _ERRORS as exc:
                        state, reason = _status_error(exc)
                        material_errors.append({"name": _name(mat), "status": state, "reason": reason})
                if material_errors:
                    add("scene", "Selected static scene", "unsupported", "Shared hierarchy gate passes but strict scene material admission does not",
                        "Resolve source scene material blockers; scene path has no bake fallback", scene_materials=len(scene_materials),
                        material_blockers=material_errors)
                else:
                    add("scene", "Selected static scene", "direct", "Shared scene hierarchy and strict material source gates pass",
                        "Source-only scene plan; native actor reconstruction must be qualified separately", scene_materials=len(scene_materials),
                        scene_objects=len(plan["scene"]["objects"]), qualification="source_only")
            except _ERRORS as exc:
                state, reason = _status_error(exc)
                add("scene", "Selected static scene", state, reason, "Resolve source hierarchy selection before a separate scene export")

    # Required default mesh-export blockers are selection, material binding
    # and material admission failures, plus absence of polygonal geometry.
    # Inactive texture references, independent groom/scene data and optional
    # animation/morphs do NOT automatically block the ordinary mesh payload.
    required_blockers = [r for r in rows if (r["domain"] in ("selection", "material") and r["status"] != "direct")
                         or (r["domain"] == "geometry" and r["status"] in ("missing", "unsupported"))]
    hard_blockers = [r for r in required_blockers if r["status"] != "bake"]
    admission = ("blocked" if hard_blockers else "direct_with_bake_opt_in" if required_blockers else "strict_direct")
    report = {"schema_version": 1, "scope": "selected objects in active scene; not hidden/unselected content",
              "selection": len(objects), "mesh_count": len(meshes), "mesh_materials": len(all_materials),
              "unique_referenced_images": len(images), "reference_nodes": sum(len(r) for r in refs.values()),
              "bounded_bake_requests": total_bake, "mesh_export_admission": admission,
              "export_blocked": bool(required_blockers), "bounded_bake_opt_in_blocked": bool(hard_blockers),
              "required_blockers": [{"domain": r["domain"], "name": r["name"], "status": r["status"], "reason": r["reason"]}
                                    for r in required_blockers],
              "counts": {domain: _counts([r for r in rows if r["domain"] == domain]) for domain in DOMAINS},
              "rows": rows, "limitations": ["Per-domain denominators count observed components; no aggregate compatibility percentage.",
                  "Texture inventory includes inactive branches. Material admission uses actual linked inputs through the exporter analyzer.",
                  "Direct or bake is an admission/preflight outcome, not a completed export, decoded payload, Unreal import, or visual fidelity test.",
                  "Required blockers are for the ordinary strict mesh/material payload. Modifier, rig-control, groom, clip and morph issues require separate review; absent/disconnected textures alone are not active material blockers.",
                  "Nothing is baked, exported, changed or saved by inspection. Image checks may read source bytes/decoded cache.",
                  "Curve/particle hair is separately inventoried; mesh hair cards are not automatically identified."]}
    return report if include_source_paths else _redact(report, paths)


_last_report = None
_last_scope = None
_last_view = None
_classes = ()


def _scope(context):
    """UI cache key, never serialized. Editing an object still needs a re-inspection."""
    return (_key(context.scene), context.mode, frozenset(_key(obj) for obj in context.selected_objects))


def _summary(report):
    """Presentation only: never infer support or admission independently of the exporter."""
    required = {(r["domain"], r["name"], r["status"], r["reason"]) for r in report["required_blockers"]}
    hard, baking, advisory = [], [], []
    for row in report["rows"]:
        if row["status"] != "direct":
            key = (row["domain"], row["name"], row["status"], row["reason"])
            (advisory if key not in required else baking if row["status"] == "bake" else hard).append(row)
    return dict(hard=hard, baking=baking, advisory=advisory)


def _remember(context, report):
    global _last_report, _last_scope, _last_view
    _last_report, _last_scope, _last_view = (
        (report, _scope(context), _summary(report)) if report is not None else (None, None, None))


def _draw_panel(layout, context):
    layout.operator_context = "INVOKE_DEFAULT"
    layout.operator("object.ue_bridge_preflight", text="Inspect selection", icon="VIEWZOOM")
    if _last_report is None or _last_scope != _scope(context):
        msg = "Select assets, then inspect." if _last_report is None else "Selection changed. Inspect again."
        layout.label(text=msg, icon="INFO")
        return

    from textwrap import shorten
    width = max(20, min(72, int(context.region.width / (8 * max(0.5, context.preferences.system.ui_scale))) - 5))
    report, view = _last_report, _last_view
    state = report["mesh_export_admission"]
    box = layout.box()
    box.label(text={"blocked": "Mesh export blocked", "direct_with_bake_opt_in": "UV0 bake needed",
                    "strict_direct": "Ready for strict mesh export"}[state],
              icon="ERROR" if state == "blocked" else "INFO" if state == "direct_with_bake_opt_in" else "CHECKMARK")
    box.label(text=f"{report['mesh_count']} meshes  |  {report['mesh_materials']} materials")
    if state == "blocked":
        first = view["hard"][0]
        box.label(text=shorten(first["name"], width=width, placeholder="…"))
        for line in wrap(first["reason"], width=width)[:3]:
            box.label(text=line)
        box.label(text=f"{len(view['hard'])} required fixes; see details.")
    else:
        baking = state == "direct_with_bake_opt_in"
        if baking:
            box.label(text=f"{report['bounded_bake_requests']} channel bake requests")
        # The bake-enabled button is a distinct, explicit opt-in. In either
        # case, use the native file dialog and the exporter's real validators.
        op = box.operator("export_scene.ue_material_bundle", icon="EXPORT",
                          text="Export with UV0 baking…" if baking else "Export selection…")
        op.strict, op.bake_procedural = True, baking
        op.export_animation, op.export_morphs, op.scene_metadata = False, False, False
        if report["counts"]["rig"]["inspected"]:
            box.label(text="Clips and morphs: opt in during export.")
    layout.label(text="Last inspection only. Recheck after edits.")
    layout.operator("export_scene.ue_bridge_preflight_json", text="Save inspection report…", icon="FILE_TEXT")

    # Details stay closed by default. Nothing re-runs or touches the source on redraw.
    groups = [(label, rows) for label, rows in
              (("Required fixes", view["hard"]), ("Requires baking", view["baking"]),
               ("Other findings (not mesh blockers)", view["advisory"])) if rows]
    if groups:
        head, body = layout.panel("ue_bridge_inspection_findings", default_closed=True)
        head.label(text=f"Findings ({sum(len(rows) for _, rows in groups)})")
        if body:
            for title, rows in groups:
                body.label(text=f"{title}: {len(rows)}")
                for item in rows[:2]:
                    for string in (f"{item['domain'].title()} · {item['name']}", item["reason"], item["recommendation"]):
                        for line in wrap(string, width=width):
                            body.label(text=line)
                if len(rows) > 2:
                    body.label(text=f"{len(rows)-2} more in the JSON report.")
    head, body = layout.panel("ue_bridge_inspection_coverage", default_closed=True)
    head.label(text="Coverage by domain")
    if body:
        body.label(text="Direct / inspected (not import proof)")
        for category, count in report["counts"].items():
            if count["inspected"]:
                row = body.row(align=True)
                row.label(text=category.title())
                row.label(text=f"{count['direct']} / {count['inspected']}")


def _build_classes():
    import bpy
    from bpy.props import BoolProperty, StringProperty
    from bpy_extras.io_utils import ExportHelper

    class OBJECT_OT_ue_bridge_preflight(bpy.types.Operator):
        bl_idname = "object.ue_bridge_preflight"
        bl_label = "Inspect Unreal Bridge Selection"
        bl_description = "Read-only exporter preflight. Does not export, bake or alter the scene"

        def execute(self, context):
            try:
                _remember(context, inspect_selection(context))
            except _ERRORS as exc:
                self.report({"ERROR"}, "Preflight could not complete: " + type(exc).__name__)
                _remember(context, None)
                return {"CANCELLED"}
            self.report({"INFO"}, f"Inspected {_last_report['selection']} selected objects; see Unreal Bridge sidebar")
            return {"FINISHED"}

    class EXPORT_SCENE_OT_ue_bridge_preflight_json(bpy.types.Operator, ExportHelper):
        bl_idname = "export_scene.ue_bridge_preflight_json"
        bl_label = "Save Unreal Bridge Preflight JSON"
        filename_ext = ".json"
        filter_glob: StringProperty(default="*.json", options={"HIDDEN"})
        include_source_paths: BoolProperty(name="Include original source paths", default=False,
                                          description="Off by default to avoid exposing machine-specific paths")

        def execute(self, context):
            try:
                report = inspect_selection(context, include_source_paths=self.include_source_paths)
                # JSON-only explicit user export; never overwrite existing work.
                with Path(self.filepath).open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
                _remember(context, inspect_selection(context) if self.include_source_paths else report)
            except FileExistsError:
                self.report({"ERROR"}, "Report already exists. Choose a new filename; nothing was overwritten.")
                return {"CANCELLED"}
            except _ERRORS as exc:
                self.report({"ERROR"}, "Report not saved: " + type(exc).__name__)
                return {"CANCELLED"}
            self.report({"INFO"}, "Saved a preflight report; no asset payload was exported")
            return {"FINISHED"}

    class VIEW3D_PT_ue_bridge_preflight(bpy.types.Panel):
        bl_idname = "VIEW3D_PT_ue_bridge_preflight"
        bl_label = "Unreal Bridge Preflight"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Unreal Bridge"

        def draw(self, context):
            _draw_panel(self.layout, context)

    return OBJECT_OT_ue_bridge_preflight, EXPORT_SCENE_OT_ue_bridge_preflight_json, VIEW3D_PT_ue_bridge_preflight


def register():
    import bpy
    global _classes
    if _classes:
        return
    _classes = _build_classes()
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    import bpy
    global _classes
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    _classes = ()
    _remember(None, None)
