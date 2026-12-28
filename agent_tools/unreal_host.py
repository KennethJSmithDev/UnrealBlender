"""Run a request inside an already authorized Unreal Editor Python host."""
from .protocol import (Blocked, blocked, failed, local_path, manifest_identity, match_identity,
                       require, result, safe_text, validate_request)


def run(request, *, allowed_roots, allowed_game_root, unreal_module=None, bridge_module=None,
        contract_module=None):
    """Inspect or import a caller-named, identity-bound bundle synchronously.

    Native host/provider must enforce exclusive, quiescent source access during
    import. No scene import, overwrite, remote calls, deletion or cleanup.
    """
    stage = "request"
    try:
        req = validate_request(request)
        require(req["operation"] in ("inspect_bundle", "import_bundle"), "wrong_host",
                "Use Unreal host only for bundle inspection or import")
        if bridge_module is None:
            import blender_ue_bridge as bridge_module
        contract = contract_module if contract_module is not None else bridge_module.contract
        stage = "bundle_identity"
        path = local_path(req["manifest_path"], allowed_roots, "manifest")
        exact, digest, bundle = manifest_identity(path, contract.prepare_bundle)
        match_identity(req, exact, digest)
        m = bundle["manifest"]
        summary = {"manifest_sha256": exact, "bundle_digest": digest, "mesh_type": m["mesh_type"],
                   "materials": len(m["materials"]), "payload_files": len(bundle["files"]),
                   "warnings": [safe_text(w) for w in m["warnings"]]}
        if req["operation"] == "inspect_bundle":
            return result(req, "bundle_validated", **summary, scope="bundle structure and bytes only; no native assets imported")
        stage = "destination"
        if unreal_module is None:
            import unreal as unreal_module
        root = allowed_game_root
        # Host mount scope is deliberately narrow; cannot be the whole /Game.
        require(isinstance(root, str) and root.startswith("/Game/") and not root.endswith("/")
                and req["destination"].startswith(root + "/"), "destination_outside_host_scope",
                "Choose a new child of the host-approved game content folder")
        out = contract.destination_path(req["destination"], digest)
        library = unreal_module.EditorAssetLibrary
        require(not library.does_directory_exist(req["destination"]) and not library.does_directory_exist(out),
                "destination_exists", "Choose a fresh destination; this agent entry point never overwrites or repeats")
        # The existing importer independently recomputes the full payload digest.
        # Bind raw bytes again immediately before that native call; the host must
        # ensure exclusive/quiescent input. This is not a hostile writer lock.
        stage = "preimport_identity"
        import hashlib
        require(hashlib.sha256(path.read_bytes()).hexdigest() == exact,
                "bundle_changed", "Stop concurrent writes; inspect the original approved bundle")
        stage = "native_import"
        rec = bridge_module.import_bundle(path, destination=req["destination"],
                                          material_backend=req.get("material_backend", "graph"))
        require(rec.get("digest") == digest and rec.get("asset_root") == out and rec.get("mesh_type") == m["mesh_type"]
                and rec.get("state") == "imported",
                "native_receipt_identity_mismatch", "Review the isolated target; do not delete or reuse it automatically")
        stage = "postimport_identity"
        exact3, digest3, _ = manifest_identity(path, contract.prepare_bundle)
        require(exact3 == exact and digest3 == digest, "bundle_changed_during_import",
                "Review isolated target before reuse; source identity changed during import")
        return result(req, rec["state"], **summary,
                      native_assets=len(rec.get("assets", [])), native_materials=len(rec.get("materials", {})),
                      native_textures=len(rec.get("textures", [])),
                      material_backend_requested=safe_text(rec.get("material_backend_requested")),
                      material_backend=safe_text(rec.get("material_backend")),
                      scope="existing native importer receipt; no scene reconstruction or visual equivalence claim")
    except Blocked as exc:
        return blocked(request, exc, stage)
    except Exception as exc:
        return failed(request, stage, exc)
