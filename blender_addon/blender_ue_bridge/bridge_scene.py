"""Source-only static scene component plans and explicit provider routing.

A plan grants no execution authority. Native scene hierarchy, deduplication,
coordinates, actor creation and material readback require separate qualification.
"""
import hashlib
import json
import math
import re

PLAN_VERSION = 1
FINGERPRINT_SCOPE = "source-static-core-v1"


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def _hex(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))


def _label(value):
    return isinstance(value, str) and bool(value) and len(value) <= 255 and not any(ord(c) < 32 for c in value)


def _matrix(value):
    return isinstance(value, list) and len(value) == 16 and all(
        type(x) in (float, int) and math.isfinite(x) for x in value
    )


def plan_scene(manifest, geometry_fingerprints=None, payload_sha256=None):
    """Plan an existing successful experimental static scene export.

    The monolithic FBX remains the payload. Fingerprints observe a bounded
    source subset, not target equality. Distinct source mesh data identities
    never collapse merely because bytes match.
    """
    _need(manifest.get("kind") == "scene_bundle" and manifest.get("schema_version") == 1,
          "Expected experimental source static scene manifest")
    scene = manifest.get("scene", {})
    rows = scene.get("objects")
    _need(isinstance(rows, list) and 1 <= len(rows) <= 512, "Invalid scene object set")
    materials = manifest.get("materials")
    _need(isinstance(materials, list) and materials, "Expected admitted source material rows")
    mats, mat_folded = {}, set()
    for mat in materials:
        name = mat.get("name")
        _need(_label(name) and name.casefold() not in mat_folded, "Duplicate/invalid scene material")
        mat_folded.add(name.casefold())
        mats[name] = _digest(mat)
    geometry_fingerprints = geometry_fingerprints or {}
    _need(isinstance(geometry_fingerprints, dict), "Invalid geometry fingerprint table")
    _need(payload_sha256 is None or _hex(payload_sha256), "Invalid FBX payload identity")
    objects, folded, groups, geometry_names = {}, set(), {}, {}
    for row in rows:
        _need(isinstance(row, dict) and set(row) == {"name", "type", "parent", "data_name",
                                                     "material_slots", "matrix_world", "matrix_local"},
              "Invalid source object record")
        name, kind = row["name"], row["type"]
        _need(_label(name) and name.casefold() not in folded, "Invalid or colliding source object")
        folded.add(name.casefold())
        _need(kind in ("EMPTY", "MESH") and _matrix(row["matrix_local"]) and _matrix(row["matrix_world"]),
              "Invalid static source object or transform")
        slots = row["material_slots"]
        _need(isinstance(slots, list) and all(isinstance(s, str) and s in mats for s in slots),
              "Unknown source material binding")
        key = None
        if kind == "MESH":
            key = row["data_name"]
            _need(_label(key) and slots, "Invalid geometry identity/slots")
            _need(geometry_names.setdefault(key.casefold(), key) == key, "Colliding source geometry names")
            group = groups.setdefault(key, {"source_data": key, "material_slots": slots, "members": []})
            _need(group["material_slots"] == slots, "Conflicting shared geometry slots")
            group["members"].append(name)
        else:
            _need(row["data_name"] is None and not slots, "Plain EMPTY cannot own geometry")
        parent = row["parent"]
        _need(parent is None or _label(parent), "Invalid parent identity")
        objects[name] = {"source_name": name, "type": kind, "parent": parent, "geometry": key,
                         "matrix_local_sha256": _digest(row["matrix_local"]), "matrix_world_sha256": _digest(row["matrix_world"])}
    _need(groups and not set(geometry_fingerprints) - set(groups), "Fingerprint keys conflict with source geometry")
    for key, group in groups.items():
        fp = geometry_fingerprints.get(key)
        if fp is not None:
            _need(isinstance(fp, dict) and fp.get("scope") == FINGERPRINT_SCOPE and _hex(fp.get("sha256"))
                  and isinstance(fp.get("untracked"), list) and all(isinstance(x, str) for x in fp["untracked"]),
                  "Invalid bounded source geometry fingerprint")
        group["fingerprint"] = fp
        group["members"].sort()
    ordered, visited, pending = [], set(), set(objects)
    while pending:
        ready = sorted(name for name in pending if objects[name]["parent"] is None or objects[name]["parent"] in visited)
        _need(ready, "Cyclic or incomplete source parent hierarchy")
        for name in ready:
            ordered.append(objects[name])
            visited.add(name)
            pending.remove(name)
    units = {k: scene.get(k) for k in ("unit_system", "scale_length", "fps")}
    _need(units["unit_system"] in ("NONE", "METRIC", "IMPERIAL") and
          type(units["scale_length"]) in (int, float) and math.isfinite(units["scale_length"]) and units["scale_length"] > 0
          and type(units["fps"]) in (int, float) and math.isfinite(units["fps"]) and units["fps"] >= 1,
          "Invalid source units or frame rate")
    plan = {"plan_version": PLAN_VERSION, "scope": "source_static_scene_only", "authority": "none",
            "source_units": units, "source_basis": "Authoritative Blender row-major matrices remain in manifest.scene.objects by source_name; plan stores transform digests only",
            "native_gate": "Require target basis/unit conversion and geometry/actor/material readback before applying",
            "fbx_sha256": payload_sha256, "materials": mats,
            "geometry": [groups[k] for k in sorted(groups)], "actors": ordered}
    plan["plan_sha256"] = _digest(plan)
    return plan


def _verified_plan(plan):
    _need(isinstance(plan, dict) and plan.get("plan_version") == PLAN_VERSION
          and plan.get("scope") == "source_static_scene_only" and plan.get("authority") == "none",
          "Expected source-only plan")
    unsigned = {k: v for k, v in plan.items() if k != "plan_sha256"}
    _need(plan.get("plan_sha256") == _digest(unsigned), "Source plan digest mismatch")
    return plan


def compare_scene(previous, current):
    """Conservative source-component delta. Never mutate/delete target state.

    Even matching bounded geometry digests do not prove native equivalence.
    Changed or absent payload hashes require actual readback before reuse.
    """
    old, new = _verified_plan(previous), _verified_plan(current)
    def indexed(items, key):
        return {row[key]: row for row in items}
    def diff(a, b):
        return {"added": sorted(set(b)-set(a)),
                "removed_retain_pending_review": sorted(set(a)-set(b)),
                "changed": sorted(k for k in set(a)&set(b) if a[k] != b[k]),
                "unchanged": sorted(k for k in set(a)&set(b) if a[k] == b[k])}
    actor_old, actor_new = indexed(old["actors"], "source_name"), indexed(new["actors"], "source_name")
    ge_old, ge_new = indexed(old["geometry"], "source_data"), indexed(new["geometry"], "source_data")
    actors = diff(actor_old, actor_new)
    actors["transform_changed"] = sorted(k for k in set(actor_old)&set(actor_new)
                                         if any(actor_old[k][m] != actor_new[k][m] for m in ("matrix_local_sha256", "matrix_world_sha256")))
    actors["hierarchy_changed"] = sorted(k for k in set(actor_old)&set(actor_new)
                                         if actor_old[k]["parent"] != actor_new[k]["parent"])
    actors["geometry_binding_changed"] = sorted(k for k in set(actor_old)&set(actor_new)
                                                if actor_old[k]["geometry"] != actor_new[k]["geometry"])
    geom = diff(ge_old, ge_new)
    existing = set(ge_old)&set(ge_new)
    geom["observed_geometry_changed"] = sorted(k for k in existing
        if ge_old[k]["fingerprint"] and ge_new[k]["fingerprint"]
        and ge_old[k]["fingerprint"]["sha256"] != ge_new[k]["fingerprint"]["sha256"])
    geom["unproven_geometry_identity"] = sorted(k for k in existing
        if not ge_old[k]["fingerprint"] or not ge_new[k]["fingerprint"]
        or ge_old[k]["fingerprint"]["untracked"] or ge_new[k]["fingerprint"]["untracked"])
    geom["slot_binding_changed"] = sorted(k for k in existing
                                           if ge_old[k]["material_slots"] != ge_new[k]["material_slots"])
    exact_payload_same = bool(old["fbx_sha256"] and old["fbx_sha256"] == new["fbx_sha256"])
    return {"scope": "source_delta_proposal_only", "authority": "none",
            "from_plan": old["plan_sha256"], "to_plan": new["plan_sha256"],
            "actors": actors, "geometry": geom, "materials": diff(old["materials"], new["materials"]),
            "units_changed": old["source_units"] != new["source_units"],
            "fbx_payload_exactly_unchanged": exact_payload_same,
            "source_payload_revalidation_required": not exact_payload_same or old["plan_sha256"] != new["plan_sha256"],
            "native_readback_required": True,
            "target_policy": "Do not overwrite, rename, reparent or delete target assets. Removed rows require explicit review."}


# These are execution descriptions, NOT an independent admission classifier.
ROUTES = {
    "static_mesh": {"route": "FBX asset bridge", "qualification": "bounded_installed_UE5_9_asset_scope"},
    "skeletal_mesh": {"route": "FBX asset bridge", "qualification": "bounded_installed_UE5_9_asset_scope"},
    "character_animation": {"route": "FBX active Action bridge", "qualification": "bounded_native_clip_scope"},
    "character_morphs": {"route": "FBX neutral relative morph bridge", "qualification": "bounded_native_morph_scope"},
    "materials": {"route": "native UE graph; glTF/MaterialX companion only when existing planner admits",
                  "qualification": "bounded_native_material_contract"},
    "static_scene": {"route": "experimental source FBX plan; native Interchange ImportScene",
                     "qualification": "source_only_target_scene_unqualified"},
    "usd_scene": {"route": "native USD StageActor / USD Stage Importer (GetGeneratedComponent/GetGeneratedAssets readback)",
                  "qualification": "provider_api_identified_not_bridge_qualified"},
    "groom": {"route": "native Alembic/Groom importer for appropriate strands/cache",
              "qualification": "provider_api_identified_not_bridge_qualified"},
    "web": {"route": "native scene qualification first; WebForge owns browser execution",
            "qualification": "UE6_browser_scene_execution_unqualified"}
}


_INSPECTION_DOMAINS = {
    "static_mesh": "selection", "skeletal_mesh": "selection",
    "character_animation": "animation", "character_morphs": "morph", "materials": "material",
    "static_scene": "scene", "usd_scene": "selection", "groom": "groom", "web": "selection",
}
_INSPECTION_STATUSES = {"direct", "bake", "unsupported", "separate", "missing"}


def route_from_admission(domain, admission):
    """Carry the matching inspector row, never auto-fallback or reclassify.

    Even a direct/bake source decision does not qualify a native target. A
    separate/missing/unsupported row remains exactly that; descriptions below
    cannot authorize using another format to bypass admission.
    """
    _need(domain in ROUTES and isinstance(admission, dict)
          and admission.get("domain") == _INSPECTION_DOMAINS[domain]
          and admission.get("status") in _INSPECTION_STATUSES
          and all(isinstance(admission.get(k), str) for k in ("name", "reason", "recommendation")),
          "Expected existing matching inspection decision")
    if domain in ("static_mesh", "skeletal_mesh") and admission["status"] in ("direct", "bake"):
        expected = "static" if domain == "static_mesh" else "skeletal"
        _need(admission.get("details", {}).get("mesh_type") == expected,
              "Inspector mesh type does not match requested route")
    return {"domain": domain, "inspection_decision": json.loads(json.dumps(admission, allow_nan=False)),
            "source_status": admission["status"], **ROUTES[domain], "authority": "none",
            "qualification_scope": "route description only; no automatic target action or alternate fallback"}
