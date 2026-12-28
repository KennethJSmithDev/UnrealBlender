# Agent workflow (local source-only preview)

Use the same Blender importer/exporter and Unreal native import as the artist-facing tool. The optional source package at `agent_tools/` is a bounded synchronous Python entry point, **not** a server, background service, MCP registration or new execution runtime. It does not ship in the frozen Blender or Unreal install ZIPs.

## 1. Confirm scope in the host

The trusted operator or existing authorized tool provider adds the reviewed repository to its Python module path. In Blender, the existing add-on and its inspector must already be available. In Unreal, the existing plugin must already be loaded. Configure specific **local** approved working directories and an approved Unreal content subtree in the host adapter. These are host-managed constants, never request fields.

The host must present an already open Blender scene and exact current selection. The request names the saved .blend path (explicit null if unsaved), exact active scene, and selected object names. The wrapper does not open files, alter selection, save sources, execute source scripts, or send data remotely. Dirty exports require explicit allow_dirty. For headless execution, launch trusted host code with Blender's `--background --factory-startup --disable-autoexec`; do not execute untrusted request text as Python.

Agent mode conservatively rejects linked libraries, remote/redirected paths (including symlinks/reparse points in approved descendants), and external image dependencies outside the host allowlist before ordinary inspector/exporter reads. Exact packed source images do not require external file access. Missing local in-scope images may be diagnosed by the actual inspector. Hydrate/copy only the needed authorized original files into an ordinary local working directory first. The direct artist UI keeps its existing policy.

## 2. Inspect and export in Blender

Host code (not arbitrary user-supplied scripts):

```python
from agent_tools.blender_host import run
APPROVED_LOCAL_ROOTS = [r"C:\Work\BridgeHandoff"]  # host-managed

request = {
    "protocol_version": 1,
    "request_id": "inspect-01",
    "operation": "inspect_selected",
    "blend_path": r"C:\Work\BridgeHandoff\Character.blend",
    "scene_name": "Scene",
    "selected_objects": ["Body", "Rig"]
}
inspection = run(request, allowed_roots=APPROVED_LOCAL_ROOTS)

export_request = {
    **request, "request_id": "export-01", "operation": "export_selected",
    "output_directory": r"C:\Work\BridgeHandoff\Character.uebridge",
    "options": {"export_animation": False, "export_morphs": False}
}
# Execute only when the actual inspector admits the scope and the caller authorizes export.
handoff = run(export_request, allowed_roots=APPROVED_LOCAL_ROOTS)
```

The export is strict. A bounded bake requires explicit options `bake_procedural: true` and optional supported resolution. Advanced character or surface options pass through the existing exporter contract; the wrapper never invents support. Source-only scene inspection can be explicitly requested if the experimental source planner is present, but agent scene export/import is not implemented. Inspection returns actual admission counts and up to 100 path-redacted rows/blockers, including total counts so truncation is explicit. A successful export reports both exact `manifest_sha256` and existing canonical `bundle_digest` over manifest semantics and referenced payload bytes.

## 3. Inspect and import in Unreal

```python
from agent_tools.unreal_host import run
APPROVED_LOCAL_ROOTS = [r"C:\Work\BridgeHandoff"]
APPROVED_CONTENT_ROOT = "/Game/BridgeAgent"

identity_request = {
    "protocol_version": 1,
    "request_id": "bundle-check-01",
    "operation": "inspect_bundle",
    "manifest_path": r"C:\Work\BridgeHandoff\Character.uebridge\manifest.json"
}
checked = run(identity_request, allowed_roots=APPROVED_LOCAL_ROOTS,
              allowed_game_root=APPROVED_CONTENT_ROOT)
# Compare checked identities with the approved Blender handoff; do not
# silently accept a changed bundle.
import_request = {
    **identity_request, "request_id": "import-01", "operation": "import_bundle",
    "expected_manifest_sha256": handoff["manifest_sha256"],
    "expected_bundle_digest": handoff["bundle_digest"],
    "destination": "/Game/BridgeAgent/Character01",
    "material_backend": "graph"
}
receipt = run(import_request, allowed_roots=APPROVED_LOCAL_ROOTS,
              allowed_game_root=APPROVED_CONTENT_ROOT)
```

The request must give both exact hashes. The wrapper checks approved paths, v1 payload-member metadata, existing native contract identity and fresh destination before import. The native importer independently reads the same bundle and returns its receipt; the wrapper checks its identity and observes the source again after import. This is a quiescent local handoff, **not** an operating-system lock against hostile concurrent writers. The host must ensure exclusive, immutable bundle access during import. A failure may leave the native importer's isolated partial target; do not automatically delete, retry, overwrite or repurpose it. The optional native glTF preview can use the existing importer's reported graph fallback; the receipt reports actual backend, not just requested backend.

Results are structured and path-free by default: state, request ID, stage, blocker/action, counts and hashes. Host-native logs/receipts remain local and may include paths. A successful Blender export is not an Unreal import pass; a native import receipt is not scene reconstruction, visual parity or clean-stock qualification.

## Provider integration

The request schema is `agent_tools/request.schema.json`. A reviewed provider can expose only `inspect_selected`, `export_selected`, `inspect_bundle` and `import_bundle`, forwarding a validated JSON object to the appropriate trusted host function. Keep the root and content allowlists in provider configuration, and obtain normal host-level user authorization for mutation. Existing Unreal editor ToolsetRegistry/MCP and authorized Blender-native/MCP Python tool providers are candidate bindings for these functions; the project does not install or register a new live MCP tool or expose a generic execute-code operation. Meridian/Assembly can route by the semantic operation and return its correlated request/receipt; native hosts retain execution ownership.

Offline mocking checks dispatch, identity mismatches, no-overwrite, dependency scope and result redaction. Use the native synthetic fixture for actual Blender source-side qualification. Unreal host wrapper is not separately native-qualified by these tests.
