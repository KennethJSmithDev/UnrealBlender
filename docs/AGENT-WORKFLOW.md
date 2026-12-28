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
    "manifest_path": r"C:\Work\BridgeHandoff\Character.uebridge\manifest.json",
    "expected_manifest_sha256": handoff["manifest_sha256"],
    "expected_bundle_digest": handoff["bundle_digest"]
}
checked = run(identity_request, allowed_roots=APPROVED_LOCAL_ROOTS,
              allowed_game_root=APPROVED_CONTENT_ROOT)
# Do not continue unless checked["state"] == "bundle_validated".
import_request = {
    **identity_request, "request_id": "import-01", "operation": "import_bundle",
    "destination": "/Game/BridgeAgent/Character01",
    "material_backend": "graph"
}
receipt = run(import_request, allowed_roots=APPROVED_LOCAL_ROOTS,
              allowed_game_root=APPROVED_CONTENT_ROOT)
```

The request must give both exact hashes. The wrapper checks approved paths, v1 payload-member metadata, existing native contract identity and fresh destination before import. The native importer independently reads the same bundle and returns its receipt; the wrapper checks its identity and observes the source again after import. This is a quiescent local handoff, **not** an operating-system lock against hostile concurrent writers. The host must ensure exclusive, immutable bundle access during import. A failure may leave the native importer's isolated partial target; do not automatically delete, retry, overwrite or repurpose it. The optional native glTF preview can use the existing importer's reported graph fallback; the receipt reports actual backend, not just requested backend.

Results are structured and path-free by default: state, request ID, stage, blocker/action, counts and hashes. Host-native logs/receipts remain local and may include paths. A successful Blender export is not an Unreal import pass; a native import receipt is not scene reconstruction, visual parity or clean-stock qualification.

## Provider integration

For an existing authorized agent provider, bind `LocalTools` **inside each host process on its native execution thread**. This is an alternative to the direct calls above, not a second export. Pass Python objects decoded from structured JSON, not strings to execute. Reads are the default. The host owns the local directories, Unreal target subtree and write grant; none is accepted as a request field.

```python
from agent_tools.provider import LocalTools

# Inside the existing Blender process:
tools = LocalTools("blender", allowed_roots=APPROVED_LOCAL_ROOTS)
tools.list_tools()   # inspect_selected only, with the exact request.schema.json variant
inspection = tools.call_tool("inspect_selected", request)

# ONLY after the host authorizes writing the named selection and new destination:
writer = LocalTools("blender", allowed_roots=APPROVED_LOCAL_ROOTS, allow_write=True)
handoff = writer.call_tool("export_selected", export_request)
```

Inside Unreal use `LocalTools("unreal", allowed_roots=APPROVED_LOCAL_ROOTS, allowed_game_root=APPROVED_CONTENT_ROOT)`. It advertises only `inspect_bundle`. Bind a separate writer with `allow_write=True` for an approved `import_bundle`. Copy **both** identities from the successful Blender receipt to the inspection and import request; do not replace them with the hashes of whatever happens to be present at import time. In both hosts `call_tool(name, arguments)` rejects disabled operations, unknown input fields and a mismatch between the advertised name and `arguments["operation"]`. Retain the paired request IDs as well as the digest for correlation. No new process, listener or remote service is needed.

This is a callable integration seam, not a live MCP binding. The local Unreal installation contains Epic's ToolsetRegistry and ModelContextProtocol plugins; they are not shipped here and their presence is not registration or authentication. A separately authorized Meridian/Assembly or other existing provider can expose just the advertised operations; it must handle authentication, scheduling onto the native host thread, and operator approval for each write. Do not advertise a general Python or shell execution tool.

For maintainers wiring an existing Unreal MCP host: the inspected 5.9 headers expose `IModelContextProtocolModule::AddTool` and `IModelContextProtocolTool::GetInputJsonSchema` / `Run` / `RunAsync`. The intended mapping is one registered tool per allowed entry from `list_tools()`, that entry's exact schema, and a call to `call_tool` with a fixed operation name. No Epic source is copied, no registrations are made here, and these interfaces are not a stock-version guarantee.

**Qualification:** offline checks cover read-only discovery, wire/operation matching, payload identity, no overwrite, dependency scope and result redaction. The two-host proof uses `tests/blender_agent_fixture.py` (tiny newly authored static triangle) and `tests/native_agent_gate.py` (isolated editor project). The first half alone proves only Blender inspection/export. The second half requires the installed Unreal project plugin, matching source hashes, native mesh/material-slot readback, stale-identity rejection and a refused repeat with package bytes unchanged. Neither half establishes a live provider transport, complex character coverage or visual equivalence.

**Observed in v0.5.0 candidate qualification:** Blender 5.3.1 and Unreal 5.9.0 (CL 61469031) completed all four calls on the same 15,748-byte bundle. Unreal read back one static mesh and one native graph material; the `FixtureMaterial` slot referenced that imported material. A stale payload digest was rejected before target creation; a second import into the occupied target was refused with both package hashes unchanged. No remote client participated.
