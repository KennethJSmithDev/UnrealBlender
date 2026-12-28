"""Allowlisted request validation and path-free result helpers (stdlib only)."""
import hashlib
import json
from pathlib import Path
import math
import os
import re
import stat

VERSION = 1
MAX_MANIFEST = 4 * 1024 * 1024
OPS = {"inspect_selected", "export_selected", "inspect_bundle", "import_bundle"}
BAKE_SIZES = {32, 64, 128, 256}


class Blocked(ValueError):
    def __init__(self, code, action):
        self.code, self.action = code, action
        super().__init__(code)


def require(ok, code, action):
    if not ok:
        raise Blocked(code, action)


def _sha256(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[a-f0-9]{64}", value))


def _name(value):
    return isinstance(value, str) and 0 < len(value) <= 255 and not any(ord(c) < 32 for c in value)


def _path_string(value):
    return isinstance(value, str) and 0 < len(value) < 4096 and not any(ord(c) < 32 for c in value)


def _keys(obj, required, optional=()):
    require(isinstance(obj, dict) and set(required) <= set(obj) <= set(required) | set(optional),
            "invalid_request_fields", "Use only the documented fields for the selected operation")


def _profiles(profiles):
    require(isinstance(profiles, dict) and len(profiles) <= 1024, "invalid_profiles", "Specify explicit profiles by exact material name")
    for name, row in profiles.items():
        require(_name(name) and isinstance(row, dict), "invalid_profiles", "Use named profile objects")
        mode = row.get("blend_mode")
        keys = {"blend_mode", "two_sided"} | ({"opacity_mask_clip"} if mode == "masked" else set())
        require(set(row) == keys and mode in ("opaque", "masked", "translucent") and type(row["two_sided"]) is bool,
                "invalid_profiles", "Use explicit supported blend mode and boolean two_sided")
        if mode == "masked":
            v = row["opacity_mask_clip"]
            require(type(v) in (float, int) and math.isfinite(v) and 0 < v < 1,
                    "invalid_profiles", "Provide finite mask cutoff strictly between zero and one")


def validate_request(request):
    """Validate wire shape only; actual compatibility uses host admission."""
    common = {"protocol_version", "request_id", "operation"}
    require(isinstance(request, dict) and type(request.get("protocol_version")) is int and request["protocol_version"] == VERSION,
            "invalid_protocol", "Set protocol_version to 1")
    rid, op = request.get("request_id"), request.get("operation")
    require(isinstance(rid, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", rid)),
            "invalid_request_id", "Use a short opaque request ID")
    require(isinstance(op, str) and op in OPS, "unsupported_operation", "Select one documented bridge operation")
    if op in ("inspect_selected", "export_selected"):
        required = common | {"scene_name", "selected_objects", "blend_path"}
        if op == "export_selected":
            required |= {"output_directory"}
        _keys(request, required, {"options", "allow_dirty"})
        require(_name(request["scene_name"]), "invalid_scene", "Specify the exact active scene name")
        selected = request["selected_objects"]
        require(isinstance(selected, list) and 1 <= len(selected) <= 512 and all(_name(s) for s in selected)
                and len(set(selected)) == len(selected), "invalid_selection", "Name each selected source object exactly once")
        require(request["blend_path"] is None or _path_string(request["blend_path"]),
                "invalid_source_path", "Name the active saved .blend or explicitly use null for an unsaved scene")
        if op == "export_selected":
            require(_path_string(request["output_directory"]), "invalid_output", "Name a fresh output .uebridge directory")
        require(type(request.get("allow_dirty", False)) is bool, "invalid_dirty_policy", "Use explicit allow_dirty boolean")
        opts = request.get("options", {})
        optional = {"surface_profiles", "inspect_static_scene"} if op == "inspect_selected" else {
            "surface_profiles", "bake_procedural", "bake_resolution", "export_animation", "export_morphs", "scene_metadata"}
        _keys(opts, set(), optional)
        for field in set(opts) - {"surface_profiles", "bake_resolution"}:
            require(type(opts[field]) is bool, "invalid_option", "Use explicit boolean options")
        if "bake_resolution" in opts:
            require(type(opts["bake_resolution"]) is int and opts["bake_resolution"] in BAKE_SIZES and opts.get("bake_procedural") is True,
                    "invalid_bake_size", "Choose 32, 64, 128 or 256 only with explicit bounded baking")
        if "surface_profiles" in opts:
            _profiles(opts["surface_profiles"])
    else:
        required = common | {"manifest_path"}
        optional = {"expected_manifest_sha256", "expected_bundle_digest"}
        if op == "import_bundle":
            required |= optional | {"destination"}
            optional = {"material_backend"}
        _keys(request, required, optional)
        require(_path_string(request["manifest_path"]), "invalid_manifest_path", "Specify the authorized local manifest.json")
        hashes = ("expected_manifest_sha256", "expected_bundle_digest")
        if any(k in request for k in hashes):
            require(all(_sha256(request.get(k)) for k in hashes), "invalid_identity", "Supply both exact SHA256 identities")
        if op == "import_bundle":
            dest = request["destination"]
            require(isinstance(dest, str) and len(dest) < 120 and bool(re.fullmatch(r"/Game(?:/[A-Za-z0-9_]+)+", dest)),
                    "invalid_destination", "Name a fresh /Game subdirectory with plain identifiers")
            require(request.get("material_backend", "graph") in ("graph", "native_gltf"),
                    "invalid_backend", "Select graph or native_gltf preview")
    return json.loads(json.dumps(request, allow_nan=False))


def _remote_path(path):
    raw = str(path)
    if raw.startswith(("\\", "//")):
        return True
    if os.name == "nt" and path.drive:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 4
    return False


def _walk_local(path, roots):
    """Check metadata only, rejecting reparse/redirect paths before file reads.

    Missing descendants are allowed so the ordinary inspector can report them.
    Trusted host roots have already been resolved and approved as local.
    """
    root = next((r for r in roots if r in path.parents), None)
    require(root is not None and not _remote_path(path), "outside_host_scope",
            "Select a local path within the approved working directory")
    cursor = root
    for component in path.relative_to(root).parts:
        cursor = cursor / component
        try:
            info = os.lstat(cursor)
        except FileNotFoundError:
            break
        require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
                "redirected_path_unapproved", "Hydrate or copy exact input to a nonredirected authorized local folder")
    return path


def dependency_path(raw, allowed_roots):
    """Metadata-only validation of an already resolved Blender source path."""
    require(_path_string(raw), "invalid_dependency_path", "Use a named local texture file")
    p = Path(raw)
    require(p.is_absolute() and ".." not in p.parts and not _remote_path(p),
            "dependency_path_unapproved", "Use explicitly authorized local texture paths, not network or traversal paths")
    return _walk_local(p, _roots(allowed_roots))


def _roots(allowed_roots):
    # Supplied by trusted host code, never from an agent request.
    require(isinstance(allowed_roots, (list, tuple)) and bool(allowed_roots),
            "host_scope_missing", "Configure approved local directories in the host adapter")
    roots = []
    for raw in allowed_roots:
        p = Path(raw)
        require(p.is_absolute() and p.is_dir(), "host_scope_missing", "Configure existing absolute approved directories")
        p = p.resolve(strict=True)
        require(not _remote_path(p), "host_scope_remote", "Configure a local approved working directory")
        require(p.parent != p, "host_scope_too_broad", "Use a specific approved working directory, not a drive root")
        roots.append(p)
    return roots


def local_path(raw, allowed_roots, kind):
    """Resolve only caller-named paths against host-owned allowlist.

    Existing manifest/Blend files and a new output parent must be in scope.
    Do not pass raw paths to host operations.
    """
    require(_path_string(raw), "invalid_local_path", "Name a local authorized path")
    p = Path(raw)
    require(p.is_absolute() and ".." not in p.parts, "invalid_local_path", "Use an explicit absolute path without traversal")
    roots = _roots(allowed_roots)
    _walk_local(p, roots)
    if kind == "new_bundle":
        require(p.suffix.casefold() == ".uebridge" and bool(re.fullmatch(r"[A-Za-z0-9_.-]+\.uebridge", p.name, re.I)),
                "invalid_output", "Use a plain fresh .uebridge directory name")
        require(p.parent.is_dir(), "output_parent_missing", "Select an existing authorized output parent")
        p = p.parent.resolve(strict=True) / p.name
        require(any(root in p.parents for root in roots),
                "outside_host_scope", "Select a path within an approved working directory")
        require(not os.path.lexists(p), "output_exists", "Choose a new output directory; no overwrite")
    else:
        require(kind in ("blend", "manifest"), "invalid_path_kind", "Use the documented local path operation")
        require(p.is_file(), "input_missing", "Provide the named existing input file")
        p = p.resolve(strict=True)
        require(any(root in p.parents for root in roots),
                "outside_host_scope", "Select a path within an approved working directory")
        require((kind == "blend" and p.suffix.casefold() == ".blend")
                or (kind == "manifest" and p.name == "manifest.json" and p.parent.suffix.casefold() == ".uebridge"),
                "unexpected_input_type", "Provide a saved .blend or manifest.json inside a .uebridge directory")
    return p


def _bundle_path_metadata(path, raw):
    """Check the current v1 contract's payload path fields before payload reads.

    The authoritative contract still performs schema, slot, image, limits and
    content-digest validation. No parsing of unknown future payload conventions.
    """
    data = json.loads(raw.decode("utf-8-sig"))
    required = {"schema_version", "fbx", "mesh_type", "materials", "warnings"}
    require(isinstance(data, dict) and required <= set(data)
            and set(data) <= required | {"character", "scene"},
            "unsupported_agent_bundle_shape", "Use the currently supported asset-only v1 bundle")
    mats = data["materials"]
    require(isinstance(mats, list), "invalid_manifest", "Inspect the original asset bundle")
    refs = [data["fbx"]]
    for mat in mats:
        require(isinstance(mat, dict) and isinstance(mat.get("textures"), dict),
                "invalid_manifest", "Inspect the original asset bundle")
        for row in mat["textures"].values():
            require(isinstance(row, dict) and "path" in row, "invalid_manifest", "Inspect the original asset bundle")
            refs.append(row["path"])
    for rel in refs:
        require(isinstance(rel, str) and 0 < len(rel) < 1024 and
                all(bit not in ("", ".", "..") for bit in rel.split("/"))
                and not any(ch in rel for ch in '\\:*?"<>|') and not any(ord(ch) < 32 for ch in rel),
                "invalid_payload_path", "Use original bundle-relative payload names")
        _walk_local(path.parent.joinpath(*rel.split("/")), [path.parent])
    return set(refs)


def manifest_identity(path, prepare_bundle):
    """Bind exact manifest bytes AND the existing canonical payload digest."""
    require(0 < path.stat().st_size <= MAX_MANIFEST, "invalid_manifest_size", "Provide a complete bounded manifest")
    raw = path.read_bytes()
    require(0 < len(raw) <= MAX_MANIFEST, "invalid_manifest_size", "Provide a complete bounded manifest")
    exact = hashlib.sha256(raw).hexdigest()
    refs = _bundle_path_metadata(path, raw)
    bundle = prepare_bundle(path)
    require(set(bundle["files"]) == refs,
            "unexpected_payload_set", "Use a matching v1 host contract and re-inspect the original bundle")
    require(path.read_bytes() == raw and _sha256(bundle.get("digest")),
            "bundle_changed", "Stop concurrent writes, re-export or re-inspect the exact bundle")
    return exact, bundle["digest"], bundle


def match_identity(request, manifest_sha, digest):
    if "expected_manifest_sha256" in request:
        require(manifest_sha == request["expected_manifest_sha256"] and digest == request["expected_bundle_digest"],
                "bundle_identity_mismatch", "Re-inspect the authorized bundle; do not import changed content")


def safe_text(value):
    # Aggressive output boundary: no filesystem or engine package paths, even
    # if embedded inside a user-controlled name or exception/recommendation.
    if not isinstance(value, str):
        return value
    if "/" in value or "\\" in value or re.search(r"(?:^|\s)[A-Za-z]:|file:", value, re.I):
        return "<path-bearing text omitted>"
    return value[:500]


def report_summary(report):
    def clean_row(row):
        return {k: safe_text(row.get(k, "")) for k in ("domain", "name", "status", "reason", "recommendation")}
    blockers, rows = report["required_blockers"], report["rows"]
    return {"admission": report["mesh_export_admission"], "counts": report["counts"],
            "required_blockers": [clean_row(r) for r in blockers[:100]], "required_blockers_total": len(blockers),
            "observations": [clean_row(r) for r in rows[:100]], "observations_total": len(rows),
            "scope": "source selection inspection; not target import or visual proof"}


def result(request, state, **fields):
    rid = request.get("request_id") if isinstance(request, dict) else None
    rid = rid if isinstance(rid, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", rid) else None
    return {"protocol_version": VERSION, "request_id": rid, "state": state, **fields}


def blocked(request, exc, stage):
    return result(request, "blocked", stage=stage, blocker={"code": exc.code, "action": exc.action})


def failed(request, stage, exc):
    # Exceptions from host SDKs often embed local paths. Return only type and
    # actionable stage; the host's ordinary local log remains authoritative.
    return result(request, "failed", stage=stage, blocker={
        "code": "host_operation_failed", "error_type": type(exc).__name__,
        "action": "Review local host diagnostics; do not retry or delete partial outputs automatically"})
