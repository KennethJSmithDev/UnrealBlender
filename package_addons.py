"""Build fresh, deterministic, source-only install ZIPs (no host install)."""
import argparse
import ast
import hashlib
import io
import json
import os
import re
from pathlib import Path, PurePosixPath
import zipfile

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dist"
MANIFEST = "BRIDGE-PACKAGE.json"
MANIFEST_FORMAT = 1
MAX_MEMBER_BYTES = 8 * 1024 * 1024
MAX_PACKAGE_BYTES = 32 * 1024 * 1024
PACKAGES = {
    "blender_ue_bridge.zip": (
        ROOT / "blender_addon" / "blender_ue_bridge",
        # scene_export.py remains experimental/source-only.
        ["__init__.py", "pbr_export.py", "bake_channels.py",
         "character_transfer.py", "preflight.py"],
    ),
    "BlenderUEBridge.zip": (
        ROOT / "unreal_plugin" / "BlenderUEBridge",
        [
            "BlenderUEBridge.uplugin",
            "Content/Python/blender_ue_bridge.py",
            "Content/Python/bridge_contract.py",
            "Content/Python/bridge_native.py",
            "Content/Python/bridge_character.py",
            "Content/Python/bridge_usage.py",
            "Content/Python/bridge_materialx.py",
            "Content/Python/bridge_menu.py",
            "Content/Python/init_unreal.py",
        ],
    ),
}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _safe_relative(name):
    # Reject platform-dependent or ambiguous names, even though our own
    # packager uses an explicit source allowlist and never extracts ZIPs.
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
        raise ValueError("Invalid package path")
    p = PurePosixPath(name)
    if (p.is_absolute() or p.as_posix() != name
            or any(part in {".", ".."} or ":" in part
                   or part.endswith((".", " "))
                   or part.split(".")[0].casefold() in
                   {"con", "prn", "aux", "nul",
                    *(f"com{i}" for i in range(1, 10)),
                    *(f"lpt{i}" for i in range(1, 10))}
                   for part in p.parts)):
        raise ValueError("Invalid package path")
    return p


def _source_bytes(path, base):
    """Read only regular in-tree source files, no symlinks or escapes."""
    path = Path(path)
    base = Path(base)
    if path.is_symlink() or path.resolve().parent != path.parent.resolve():
        raise ValueError("Source path is not a regular expected file")
    if not path.resolve().is_relative_to(base.resolve()) or not path.is_file():
        raise FileNotFoundError("Package source is missing or outside its source root")
    if path.stat().st_size > MAX_MEMBER_BYTES:
        raise ValueError("Source exceeds package member size limit")
    data = path.read_bytes()
    if len(data) > MAX_MEMBER_BYTES:
        raise ValueError("Source exceeds package member size limit")
    return data


def _version_tuple(value):
    if (not isinstance(value, (tuple, list)) or len(value) != 3
            or any(type(v) is not int or v < 0 for v in value)):
        raise ValueError("Expected three numeric version components")
    return list(value)


def _addon_info(source):
    # Inspect metadata without importing/executing Blender code.
    module = ast.parse(source, filename="__init__.py")
    for node in module.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "bl_info"
                for t in node.targets):
            data = ast.literal_eval(node.value)
            return {"version": ".".join(map(str, _version_tuple(data["version"]))),
                    "minimum_blender": _version_tuple(data["blender"])}
    raise ValueError("Blender add-on bl_info missing")


def _unreal_info(source):
    data = json.loads(source)
    version = data.get("VersionName")
    if (not isinstance(version, str) or len(version) > 80
            or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?", version)):
        raise ValueError("Unreal plugin VersionName missing")
    deps = []
    for plugin in data.get("Plugins", []):
        if plugin.get("Enabled") is True and not plugin.get("Optional", False):
            name = plugin["Name"]
            if not isinstance(name, str) or not name.isidentifier():
                raise ValueError("Invalid required plugin name")
            deps.append(name)
    return {"version": version, "required_editor_plugins": sorted(set(deps))}


def _metadata(root, payload):
    if root == "blender_ue_bridge":
        return _addon_info(payload["__init__.py"])
    if root == "BlenderUEBridge":
        return _unreal_info(payload["BlenderUEBridge.uplugin"])
    raise ValueError("Unknown bridge package root")


def _make_manifest(root, payload):
    return {
        "format": MANIFEST_FORMAT,
        "package": root,
        **_metadata(root, payload),
        "channel": "development-preview",
        "files": {
            name: {"bytes": len(data), "sha256": _sha(data)}
            for name, data in sorted(payload.items())
        },
    }


def _validate_local_imports(root, payload):
    # Small, explicit runtime-module closure check. Dynamic imports and host
    # modules are outside this static screen; their behavior needs host tests.
    modules = {PurePosixPath(name).stem for name in payload if name.endswith(".py")}
    for name, data in payload.items():
        if not name.endswith(".py"):
            continue
        for node in ast.walk(ast.parse(data, filename=name)):
            targets = []
            if isinstance(node, ast.ImportFrom):
                if root == "blender_ue_bridge" and node.level:
                    if node.level == 1 and node.module:
                        targets.append(node.module.split(".")[0])
                elif root == "BlenderUEBridge" and not node.level and node.module:
                    targets.append(node.module.split(".")[0])
            elif isinstance(node, ast.Import) and root == "BlenderUEBridge":
                targets.extend(alias.name.split(".")[0] for alias in node.names)
            for target in targets:
                if (root == "blender_ue_bridge"
                        or target.startswith("bridge_") or target == "blender_ue_bridge"):
                    if target not in modules:
                        raise ValueError("Package omits a locally imported runtime module")


def _validate_payload(root, manifest, payload):
    expected_roots = set(source.name for source, _ in PACKAGES.values())
    if (not isinstance(manifest, dict) or root not in expected_roots
            or manifest.get("package") != root):
        raise ValueError("Package identity mismatch")
    # Validate listed file identity, type, bytes, and declared host metadata.
    if type(manifest.get("format")) is not int or manifest["format"] != MANIFEST_FORMAT:
        raise ValueError("Unsupported package manifest format")
    if manifest != _make_manifest(root, payload):
        raise ValueError("Package manifest or payload hashes do not match")
    required = next(members for source, members in PACKAGES.values()
                    if source.name == root)
    # Older development packages may have different module sets. Reject a
    # missing current runtime module rather than guessing compatibility.
    if set(payload) != set(required).union({"LICENSE"}):
        raise ValueError("Package runtime file set differs from the allowlist")
    for name, data in payload.items():
        _safe_relative(name)
        if len(data) > MAX_MEMBER_BYTES:
            raise ValueError("Package member too large")
        if name.endswith(".py"):
            compile(data, name, "exec", dont_inherit=True)
    _validate_local_imports(root, payload)


def verify_package(source):
    """Validate a bridge ZIP without extracting or executing its contents."""
    if isinstance(source, (str, os.PathLike)):
        if Path(source).stat().st_size > MAX_PACKAGE_BYTES:
            raise ValueError("Archive exceeds package size limit")
    with zipfile.ZipFile(source) as z:
        infos = z.infolist()
        if (len(infos) > 128 or not infos
                or sum(i.file_size for i in infos) > MAX_PACKAGE_BYTES):
            raise ValueError("Archive exceeds package bounds")
        names = []
        for i in infos:
            _safe_relative(i.filename)
            if (i.is_dir() or i.flag_bits & 1
                    or ((i.external_attr >> 16) & 0o170000) == 0o120000
                    or i.file_size > MAX_MEMBER_BYTES):
                raise ValueError("Unexpected archive member")
            names.append(i.filename)
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("Duplicate archive member")
        roots = {PurePosixPath(n).parts[0] for n in names}
        if len(roots) != 1:
            raise ValueError("Archive must have exactly one bridge root")
        root = roots.pop()
        manifest_name = f"{root}/{MANIFEST}"
        if manifest_name not in names:
            raise ValueError("Missing bridge package manifest")
        # testzip checks CRCs; cryptographic member identity follows.
        if z.testzip() is not None:
            raise ValueError("Archive CRC validation failed")
        manifest = json.loads(z.read(manifest_name))
        payload = {n.removeprefix(root + "/"): z.read(n)
                   for n in names if n != manifest_name}
        _validate_payload(root, manifest, payload)
        return manifest


def verify_installed(root_path):
    """Verify the manifest and expected source files in an installed folder."""
    root_path = Path(root_path)
    manifest = json.loads(
        _source_bytes(root_path / MANIFEST, root_path)
    )
    if not isinstance(manifest, dict):
        raise ValueError("Invalid installed manifest")
    root = manifest.get("package")
    if (root not in {source.name for source, _ in PACKAGES.values()}
            or root_path.name != root):
        raise ValueError("Unknown installed bridge package identity or folder name")
    required = next(members for source, members in PACKAGES.values()
                    if source.name == root)
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(required).union({"LICENSE"}):
        raise ValueError("Installed package file set differs from the allowlist")
    payload = {}
    for name in files:
        rel = _safe_relative(name)
        payload[name] = _source_bytes(root_path.joinpath(*rel.parts), root_path)
    if sum(map(len, payload.values())) > MAX_PACKAGE_BYTES:
        raise ValueError("Installed package exceeds size limit")
    _validate_payload(root, manifest, payload)
    return manifest


def _archive(root, payload):
    manifest = _make_manifest(root, payload)
    _validate_payload(root, manifest, payload)
    data = dict(payload)
    data[MANIFEST] = json.dumps(manifest, indent=2, sort_keys=True).encode() + b"\n"
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as z:
        for name, content in sorted(data.items()):
            # Fixed timestamps/permissions enable byte-for-byte reproducibility
            # within one Python/zlib toolchain, without storing local paths.
            info = zipfile.ZipInfo(f"{root}/{name}", (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    raw = output.getvalue()
    if verify_package(io.BytesIO(raw)) != manifest:
        raise ValueError("Generated package verification failed")
    return raw, manifest


def build_packages(output_dir=OUT):
    """Prepare and validate both ZIPs before creating any destination file."""
    out = Path(output_dir)
    # Check both finals up front. A pre-existing package is never changed.
    for name in PACKAGES:
        if os.path.lexists(out / name):
            raise FileExistsError(f"Choose a clean output folder: {name} already exists")
    generated = []
    license_bytes = _source_bytes(ROOT / "LICENSE", ROOT)
    for name, (source, members) in PACKAGES.items():
        payload = {member: _source_bytes(source / member, source)
                   for member in members}
        payload["LICENSE"] = license_bytes
        raw, manifest = _archive(source.name, payload)
        generated.append((name, raw, manifest))
    versions = {manifest["version"].split("-", 1)[0]
                for _, _, manifest in generated}
    if len(versions) != 1:
        raise ValueError("Blender and Unreal package versions differ")
    out.mkdir(parents=True, exist_ok=True)
    created = []
    try:
        for name, raw, manifest in generated:
            path = out / name
            with path.open("xb") as f:
                # Exclusive creation also protects against a new file between
                # preflight and write. Store the identity for safe rollback.
                st = os.fstat(f.fileno())
                created.append((path, (st.st_dev, st.st_ino)))
                f.write(raw)
            if path.read_bytes() != raw or verify_package(path) != manifest:
                raise ValueError("Written archive verification failed")
    except Exception:
        for path, identity in created:
            try:
                if not path.is_symlink():
                    st = path.stat()
                    if (st.st_dev, st.st_ino) == identity:
                        path.unlink()
            except OSError:
                # Do not attempt broad cleanup of user directories.
                pass
        raise
    return [
        {"name": name, "version": manifest["version"], "bytes": len(raw),
         "sha256": _sha(raw), "members": len(manifest["files"]) + 1}
        for name, raw, manifest in generated
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUT,
                        help="fresh destination directory (default: dist)")
    parser.add_argument("--json", action="store_true", help="compact path-free package receipt")
    args = parser.parse_args(argv)
    try:
        products = build_packages(args.output_dir)
    except (OSError, ValueError, SyntaxError, RuntimeError) as exc:
        if args.json:
            # Machine-readable diagnostics avoid local absolute paths.
            print(json.dumps({"status": "blocked", "reason": type(exc).__name__}))
            return 1
        parser.exit(1, f"Package build stopped: {exc}\n")
    if args.json:
        print(json.dumps({"packages": products}, indent=2))
    else:
        for product in products:
            print(args.output_dir / product["name"],
                  f"({product['version']}; verified SHA-256 {product['sha256']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
