"""Provider-neutral discovery/call seam. No transport, process launch or host config changes."""
import json
from pathlib import Path

from .protocol import Blocked, blocked, require, validate_request

_HOSTS = {"blender": ("inspect_selected", "export_selected"),
          "unreal": ("inspect_bundle", "import_bundle")}
_HELP = {
    "inspect_selected": "Inspect the exact already-selected objects in the open Blender scene.",
    "export_selected": "Strictly export the approved selection to a new local bundle.",
    "inspect_bundle": "Validate a local bundle and report its manifest and payload identities.",
    "import_bundle": "Import identity-bound content into a fresh approved Unreal content destination.",
}


class LocalTools:
    """Bind inside an existing authorized host, not from request-controlled config.

    Read-only by default. Bind a writable instance only during an authorized
    transfer, on its native host thread, with a quiescent source/destination.
    External transports remain responsible for authentication and approvals.
    """
    def __init__(self, host, *, allowed_roots, allowed_game_root=None, allow_write=False):
        if host not in _HOSTS or type(allow_write) is not bool:
            raise ValueError("Configure a supported host and explicit write policy")
        if not isinstance(allowed_roots, (tuple, list)) or not allowed_roots:
            raise ValueError("Configure specific local host roots")
        self._host = host
        self._roots = tuple(allowed_roots)
        self._game_root = allowed_game_root
        self._ops = _HOSTS[host] if allow_write else _HOSTS[host][:1]

    def list_tools(self):
        """Return fresh definitions using the exact published wire schema."""
        schema = json.loads(Path(__file__).with_name('request.schema.json').read_text(encoding='utf-8'))
        return [{"name": op, "description": _HELP[op], "inputSchema": shape}
                for shape in schema['oneOf'] for op in (shape['properties']['operation']['const'],)
                if op in self._ops]

    def call_tool(self, name, arguments):
        """Typed, bounded dispatch; no string-to-code conversion or generic execution."""
        try:
            require(isinstance(name, str) and name in self._ops, 'tool_not_enabled',
                    'Select a tool exposed by this authorized host')
            req = validate_request(arguments)
            require(req['operation'] == name, 'tool_operation_mismatch',
                    'The requested operation must match the advertised tool name')
        except Blocked as exc:
            return blocked(arguments, exc, 'provider_dispatch')
        if self._host == 'blender':
            from .blender_host import run
            return run(req, allowed_roots=self._roots)
        from .unreal_host import run
        return run(req, allowed_roots=self._roots, allowed_game_root=self._game_root)
