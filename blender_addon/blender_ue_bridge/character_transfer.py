"""Bounded opt-in native FBX character payload and source-space metadata.

The FBX exporter, not this sidecar, owns skin, keyframes, geometry and shape
key deltas. The metadata declares source identities for native import checks.
"""

import math
import re


_NAME = re.compile(r"^[A-Za-z0-9_]+$")
_POSE_PATH = re.compile(r'^pose\.bones\["([^"\\]+)"\]\.(location|rotation_euler|rotation_quaternion|rotation_axis_angle|scale)$')
MAX_ANIMATION_FRAMES = 10000
MAX_EVALUATED_FRAMES = 601
MAX_EVALUATED_BONES = 256
MAX_EVALUATED_VERTICES = 250000
_CONSTRAINT_TYPES = {"COPY_LOCATION", "COPY_ROTATION", "COPY_TRANSFORMS", "IK"}


def _names(values, what, *, allow_empty=False, native=False):
    names = list(values)
    if (not names and not allow_empty) or any(not isinstance(name, str) or not name or len(name) > 255 or any(ord(c) < 32 for c in name) for name in names):
        raise ValueError("Invalid or empty " + what + " names")
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("Ambiguous case-insensitive " + what + " names")
    if native and any(not _NAME.fullmatch(name) for name in names):
        raise ValueError(what + " names must use FBX-safe letters, digits or underscore for exact readback")
    return names


def scene_fps(scene):
    base = float(scene.render.fps_base)
    if not math.isfinite(base) or base <= 0:
        raise ValueError("Source FPS base must be positive and finite")
    fps = float(scene.render.fps) / base
    if not math.isfinite(fps) or not 1 <= fps <= 240:
        raise ValueError("Source frame rate must be finite and between 1 and 240 FPS")
    return fps


def scene_record(scene, objects):
    """Metadata only: original Blender units and row-major world transforms."""
    units = scene.unit_settings
    unit_system = units.system
    scale = float(units.scale_length)
    if unit_system not in ("NONE", "METRIC", "IMPERIAL") or not math.isfinite(scale) or scale <= 0:
        raise ValueError("Invalid source scene units")
    chosen = sorted((obj for obj in objects if obj.type in ("MESH", "ARMATURE")), key=lambda obj: obj.name)
    _names([obj.name for obj in chosen], "scene object")
    entries = []
    for obj in chosen:
        rows = [list(row) for row in obj.matrix_world]
        if len(rows) != 4 or any(len(row) != 4 for row in rows):
            raise ValueError("Source world transform is not a 4x4 matrix")
        matrix = [float(x) for row in rows for x in row]
        if not all(math.isfinite(x) for x in matrix):
            raise ValueError("Source world transform contains nonfinite values")
        parent = getattr(obj, "parent", None)
        entries.append({"name": obj.name, "type": obj.type,
                        "parent": parent.name if parent is not None else None,
                        "matrix_world": matrix})
    return {"unit_system": unit_system, "scale_length": scale, "fps": scene_fps(scene), "objects": entries}


def _animation_present(data):
    return data is not None and (
        getattr(data, "action", None) is not None or bool(getattr(data, "drivers", ()))
        or any(bool(getattr(track, "strips", ())) for track in getattr(data, "nla_tracks", ())))


def _curves(action, anim):
    # Blender 4.2 legacy action API, and Blender 4.4+/5.x layered slot API.
    if getattr(action, "is_action_layered", False):
        layers = list(action.layers)
        slots = list(action.slots)
        if len(layers) != 1 or len(layers[0].strips) != 1 or len(slots) != 1:
            raise ValueError("Animation transfer requires one action slot, layer and strip")
        slot = getattr(anim, "action_slot", None)
        strip = layers[0].strips[0]
        if slot is None or slot != slots[0] or getattr(strip, "type", "KEYFRAME") != "KEYFRAME":
            raise ValueError("Action slot/strip is not the armature's active keyframe slot")
        bag = strip.channelbag(slot)
        if bag is None:
            raise ValueError("Active action slot has no channelbag")
        return list(bag.fcurves)
    return list(getattr(action, "fcurves", ()))


def _constraint_dependencies(armature):
    """Only deterministic, internal bone-to-bone pose constraints.

    Keep every original control and deform bone. FBX samples evaluated bone
    transforms; the control logic itself is not exported or claimed reusable.
    The conservative dependency graph rejects cycles, including IK chain
    dependencies, rather than trusting order-dependent evaluation.
    """
    pose = {b.name: b for b in armature.pose.bones}
    if not pose or len(pose) > MAX_EVALUATED_BONES:
        raise ValueError("Evaluated constraint transfer exceeds bounded bone count")
    deps = {name: {b.parent.name} if b.parent else set() for name, b in pose.items()}
    active = False
    for name, bone in pose.items():
        for con in bone.constraints:
            active = True
            influence = float(getattr(con, "influence", 1.0))
            if (con.type not in _CONSTRAINT_TYPES or getattr(con, "mute", False)
                    or not getattr(con, "is_valid", True)
                    or not math.isfinite(influence) or not 0.0 < influence <= 1.0
                    or getattr(con, "space_object", None) is not None
                    or getattr(con, "owner_space", "") == "CUSTOM"
                    or getattr(con, "target_space", "") == "CUSTOM"):
                raise ValueError("Unsupported or invalid evaluated pose constraint: " + con.type)
            target = getattr(con, "target", None)
            subtarget = getattr(con, "subtarget", "")
            if target != armature or subtarget not in pose:
                raise ValueError("Evaluated constraints require an explicit same-armature target bone")
            dependencies = {subtarget}
            affected = [name]
            if con.type == "IK":
                # A finite explicit chain and a same-rig optional pole are
                # sufficient for this bounded native-FBX sampling path.
                chain = int(getattr(con, "chain_count", 0))
                if not 1 <= chain <= MAX_EVALUATED_BONES:
                    raise ValueError("Evaluated IK requires an explicit bounded chain")
                p = bone.parent
                for _ in range(chain - 1):
                    if p is None:
                        raise ValueError("IK chain exceeds source bone hierarchy")
                    affected.append(p.name)
                    p = p.parent
                pole = getattr(con, "pole_target", None)
                if pole is not None:
                    pole_bone = getattr(con, "pole_subtarget", "")
                    if pole != armature or pole_bone not in pose:
                        raise ValueError("Evaluated IK pole must target a same-armature bone")
                    dependencies.add(pole_bone)
            for owner in affected:
                deps[owner].update(dependencies)
    temporary, finished = set(), set()
    def visit(name):
        if name in temporary:
            raise ValueError("Cyclic evaluated pose dependency")
        if name in finished:
            return
        if name not in deps:
            raise ValueError("Unknown evaluated pose dependency")
        temporary.add(name)
        for dep in deps[name]:
            visit(dep)
        temporary.remove(name)
        finished.add(name)
    for name in deps:
        visit(name)
    if not active:
        raise ValueError("Evaluated constraint path requires an active supported constraint")


def _evaluated_mesh_domain(mesh, armature):
    """Preserve ordinary linear-blend skinning without stripping controllers."""
    if (getattr(armature.data, "pose_position", "POSE") != "POSE"
            or _animation_present(getattr(armature.data, "animation_data", None))
            or _animation_present(getattr(mesh.data, "animation_data", None))
            or getattr(mesh, "parent", None) not in (None, armature)):
        raise ValueError("Evaluated skin requires an unanimated mesh and normal pose-space armature")
    mods = [m for m in mesh.modifiers if m.show_viewport or m.show_render]
    if (len(mods) != 1 or mods[0].type != "ARMATURE" or mods[0].object != armature
            or not mods[0].show_viewport or not mods[0].show_render
            or not mods[0].use_vertex_groups or mods[0].use_bone_envelopes
            or mods[0].use_deform_preserve_volume or getattr(mods[0], "use_multi_modifier", False)
            or getattr(mods[0], "vertex_group", "")):
        raise ValueError("Evaluated skin requires one ordinary linear-blend armature modifier")
    deform = {b.name for b in armature.data.bones if b.use_deform}
    if not deform or any(b.bbone_segments != 1 for b in armature.data.bones if b.use_deform):
        raise ValueError("Segmented B-Bone deformation is not transferred")
    groups = {g.index for g in mesh.vertex_groups if g.name in deform}
    if not 1 <= len(mesh.data.vertices) <= MAX_EVALUATED_VERTICES:
        raise ValueError("Evaluated skin exceeds bounded source vertex count")
    for vertex in mesh.data.vertices:
        source_weights = [float(g.weight) for g in vertex.groups if g.group in groups]
        weights = [w for w in source_weights if w > 0]
        if (not all(math.isfinite(w) and 0.0 <= w <= 1.0 for w in source_weights)
                or not 1 <= len(weights) <= 8
                or abs(sum(weights) - 1.0) > 1e-4):
            raise ValueError("Evaluated skin requires normalized 1..8 deform-bone weights per vertex")
    keys = getattr(mesh.data, "shape_keys", None)
    if keys is not None and any(abs(float(k.value)) > 1e-6 or not math.isfinite(float(k.value))
                                for k in list(keys.key_blocks)[1:]):
        raise ValueError("Evaluated bone animation requires neutral morph weights")


def _sample_evaluated_motion(scene, mesh, armature, start, end):
    """Check every integer native FBX sampling point for representable local TRS.

    Return only moving native bone identities, not an invented clip, and restore
    source time in all cases. FBX remains responsible for actual sampling.
    """
    import bpy
    from mathutils import Matrix
    if end - start + 1 > MAX_EVALUATED_FRAMES:
        raise ValueError("Evaluated constraint clip exceeds 601-frame bound")
    original = (scene.frame_current, scene.frame_subframe)
    def components(matrix):
        flat = tuple(float(v) for row in matrix for v in row)
        if len(flat) != 16 or not all(math.isfinite(v) for v in flat):
            raise ValueError("Nonfinite evaluated transform")
        loc, rot, scale = matrix.decompose()
        if min(scale) <= 1e-6 or matrix.to_3x3().determinant() <= 1e-9:
            raise ValueError("Degenerate or reflected evaluated transform")
        restored = tuple(float(v) for row in Matrix.LocRotScale(loc, rot, scale) for v in row)
        linear_indices = (0,1,2,4,5,6,8,9,10)
        scale_bound = max(1.0, max(abs(flat[i]) for i in linear_indices))
        if max(abs(flat[i]-restored[i]) for i in linear_indices) > 2e-5 * scale_bound:
            raise ValueError("Sheared evaluated transforms are not safely representable in FBX TRS")
        return flat
    baseline, roots, moving = {}, None, set()
    try:
        for frame in range(start, end+1):
            scene.frame_set(frame)
            dg = bpy.context.evaluated_depsgraph_get()
            rig_eval = armature.evaluated_get(dg)
            mesh_eval = mesh.evaluated_get(dg)
            current_roots = (components(rig_eval.matrix_world), components(mesh_eval.matrix_world))
            if roots is None:
                roots = current_roots
            elif any(max(abs(a-b) for a,b in zip(before, now)) > 1e-5
                     for before, now in zip(roots, current_roots)):
                raise ValueError("Evaluated bone transfer does not include object/root-transform motion")
            for bone in rig_eval.pose.bones:
                if any(not con.is_valid for con in bone.constraints):
                    raise ValueError("Invalid constraint at evaluated sample")
                local = bone.parent.matrix.inverted() @ bone.matrix if bone.parent else bone.matrix
                current = components(local)
                if bone.name not in baseline:
                    baseline[bone.name] = current
                elif max(abs(a-b) for a,b in zip(baseline[bone.name], current)) > 1e-5:
                    moving.add(bone.name)
    finally:
        scene.frame_set(original[0], subframe=original[1])
    if not moving:
        raise ValueError("Evaluated clip has no sampled changing bone transforms")
    return sorted(moving)


def character_record(scene, meshes, armatures, export_animation, export_morphs, *, sample_constraints=True):
    """Validate explicit source capabilities before exporting any payload."""
    if len(meshes) != 1 or len(armatures) != 1:
        raise ValueError("Opt-in character transfer currently requires one skeletal mesh and one armature")
    mesh, armature = meshes[0], armatures[0]
    if mesh.find_armature() != armature:
        raise ValueError("Character mesh must use the selected armature")
    _names([mesh.name, armature.name], "character object")
    all_bones = list(armature.data.bones)
    bones = _names([bone.name for bone in all_bones], "bone", native=True)
    record = {"armature": armature.name, "mesh": mesh.name, "bones": bones,
              "morph_targets": [], "animation": None}
    keys = getattr(mesh.data, "shape_keys", None)
    if export_morphs:
        blocks = list(keys.key_blocks) if keys is not None else []
        if len(blocks) < 2 or not getattr(keys, "use_relative", False):
            raise ValueError("Morph transfer requires Basis-relative shape keys")
        if _animation_present(getattr(keys, "animation_data", None)):
            raise ValueError("Animated or driven morph targets are not supported")
        basis = blocks[0]
        for block in blocks[1:]:
            value = float(block.value)
            if (getattr(block, "relative_key", None) != basis or getattr(block, "mute", False)
                    or not math.isfinite(value) or abs(value) > 1e-6
                    or getattr(block, "vertex_group", "")
                    or len(block.data) != len(basis.data)):
                raise ValueError("Morphs must be unmuted, unmasked, neutral Basis-relative deltas")
        record["morph_targets"] = _names([block.name for block in blocks[1:]], "morph target", native=True)
    if export_animation:
        if _animation_present(getattr(mesh, "animation_data", None)) or (
                keys is not None and _animation_present(getattr(keys, "animation_data", None))):
            raise ValueError("Object or morph animation is outside the bone-only clip transfer")
        anim = getattr(armature, "animation_data", None)
        if anim is None or getattr(anim, "action", None) is None:
            raise ValueError("Select an armature with one active Action")
        action = anim.action
        influence = float(getattr(anim, "action_influence", 1.0))
        if (getattr(anim, "drivers", ()) or any(getattr(track, "strips", ()) for track in getattr(anim, "nla_tracks", ()))
                or getattr(anim, "use_tweak_mode", False)
                or getattr(anim, "action_blend_type", "REPLACE") != "REPLACE"
                or not math.isfinite(influence) or abs(influence - 1.0) > 1e-6):
            raise ValueError("NLA, drivers, tweak mode and action blending are not transferred")
        has_constraints = any(getattr(bone, "constraints", ()) for bone in getattr(getattr(armature, "pose", None), "bones", ()))
        if getattr(armature, "constraints", ()):
            raise ValueError("Object constraints are not transferred")
        if getattr(armature, "parent", None) is not None or getattr(mesh, "constraints", ()):
            raise ValueError("Parent-dependent armature or constrained mesh motion is not transferred")
        curves = _curves(action, anim)
        if not curves:
            raise ValueError("Active action has no transferable pose-bone animation curves")
        for curve in curves:
            match = _POSE_PATH.fullmatch(curve.data_path)
            if (not match or match.group(1) not in bones or getattr(curve, "mute", False)
                    or getattr(curve, "modifiers", ())
                    or not getattr(curve, "keyframe_points", ())):
                raise ValueError("Animation requires explicit, non-muted pose-bone transform keyframes")
        start, end = map(float, action.frame_range)
        fps = scene_fps(scene)
        if (not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start
                or not start.is_integer() or not end.is_integer()
                or end - start + 1 > MAX_ANIMATION_FRAMES
                or abs(fps - round(fps)) > 1e-6):
            raise ValueError("Animation requires a bounded integral frame range and integral source FPS")
        _names([action.name], "action")
        record["animation"] = {"source_action": action.name, "frame_start": int(start), "frame_end": int(end),
                               "fps": float(round(fps)), "expected_duration_seconds": (end - start) / round(fps)}
        if has_constraints:
            if len(bones) > MAX_EVALUATED_BONES or end-start+1 > MAX_EVALUATED_FRAMES:
                raise ValueError("Evaluated constraint clip exceeds bounded bones or frames")
            _constraint_dependencies(armature)
            _evaluated_mesh_domain(mesh, armature)
            if not sample_constraints:
                raise ValueError("Constraint sampling required; separate opt-in qualification")
            changing = _sample_evaluated_motion(scene, mesh, armature, int(start), int(end))
            record["animation"]["evaluation"] = {"mode": "sampled_same_armature_constraints",
                                                   "changing_bones": changing}
    return record
