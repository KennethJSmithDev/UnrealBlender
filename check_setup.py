"""Read-only, offline package, host and Unreal project setup checks.

These diagnostics inspect metadata and file identity; they do not install,
enable plugins, launch Unreal, or qualify material/animation behavior.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import zipfile

from package_addons import (
    ROOT, OUT, MANIFEST, PACKAGES, verify_package, verify_installed,
    _addon_info, _unreal_info,
)


def _read_object(path):
    # Avoid importing project/engine Python, executing scripts, or printing any
    # private project paths. The checked contract is small JSON metadata only.
    if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Missing or oversized metadata")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


def _version(value):
    if not isinstance(value, str):
        raise ValueError("Version must be text")
    m = re.match(r"^(?:Blender\s+)?(\d+)\.(\d+)(?:\.(\d+))?(?=\s|[-+]|$)",
                 value.strip(), flags=re.IGNORECASE)
    if not m:
        raise ValueError("Expected Blender version MAJOR.MINOR.PATCH")
    return tuple(int(v or 0) for v in m.groups())


def _label(version):
    return ".".join(str(v) for v in version)


def _required_defaults():
    addon = ROOT / "blender_addon" / "blender_ue_bridge" / "__init__.py"
    plugin = ROOT / "unreal_plugin" / "BlenderUEBridge" / "BlenderUEBridge.uplugin"
    return _addon_info(addon.read_bytes()), _unreal_info(plugin.read_bytes())


def _find_engine(path):
    for root in (path, path / "Engine"):
        if (root / "Build" / "Build.version").is_file():
            return root
    raise ValueError("No Unreal Engine Build.version found")


def _locate_dependencies(engine, required):
    # Search only built-in plugin descriptors (not project content/build cache).
    # Direct paths first; bounded directory depth handles engine layouts without
    # assuming one particular Epic release or custom fork.
    found = set()
    plugins = engine / "Plugins"
    if not plugins.is_dir():
        return found
    wanted = {n + ".uplugin": n for n in required}
    stack = [(plugins, 0)]
    skipped = {"binaries", "intermediate", "source", "content", "thirdparty",
               "resources", "saved", "deriveddatacache", "__pycache__"}
    visited = 0
    seen = set()
    while stack and len(found) < len(required):
        current, depth = stack.pop()
        resolved = current.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        visited += 1
        if visited > 20000:
            raise ValueError("Engine plugin inventory exceeded bounded search")
        for p in current.iterdir():
            if p.name in wanted and p.is_file():
                descriptor = _read_object(p)
                if type(descriptor.get("FileVersion")) is int:
                    found.add(wanted[p.name])
            elif (depth < 5 and p.name.casefold() not in skipped
                  and p.is_dir() and not p.is_symlink()
                  and p.resolve().is_relative_to(plugins.resolve())):
                stack.append((p, depth + 1))
    return found


def check_setup(args):
    rows = []

    def add(check, status, detail):
        rows.append({"check": check, "status": status, "detail": detail})

    def bad(name, message):
        # Do not expose private user paths or arbitrary exception payloads.
        add(name, "blocker", message)

    # A private install kit has the packages and checker, not a full checkout.
    # Use verified metadata from the ZIPs without requiring source-tree paths.
    try:
        blender_meta, unreal_meta = ({}, {}) if args.package_dir is not None else _required_defaults()
    except (OSError, ValueError, KeyError, TypeError, SyntaxError):
        bad('metadata', 'No complete source checkout; supply --package-dir install from the extracted review kit')
        return {'status': 'blocked', 'scope': 'Missing package or source metadata; no host checks ran', 'checks': rows}
    package_manifests = {}
    if args.package_dir is not None:
        for name, (source, _) in PACKAGES.items():
            try:
                manifest = verify_package(args.package_dir / name)
                if manifest["package"] != source.name:
                    raise ValueError("Package identity mismatch")
                package_manifests[name] = manifest
                add("package:" + name, "pass",
                    f"{manifest['version']}; CRC, runtime file set and every member hash valid")
                if source.name == "blender_ue_bridge":
                    blender_meta = manifest
                else:
                    unreal_meta = manifest
            except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError, RuntimeError,
                    zipfile.BadZipFile):
                bad("package:" + name, "Missing, damaged or mismatched package; rebuild from the same checkout")
        if len(package_manifests) == 2:
            if blender_meta["version"] != unreal_meta["version"].split("-", 1)[0]:
                bad("package_pair", "Blender and Unreal package versions differ")
            else:
                add("package_pair", "pass", "Bridge versions match")
        if len(package_manifests) != 2 or getattr(args, "packages_only", False):
            return {"status": "blocked" if any(r["status"] == "blocker" for r in rows) else "checks_passed",
                    "scope": "Package-pair identity only; no install, host, import or appearance claim",
                    "checks": rows}
    else:
        add("packages", "not_checked", "Supply --package-dir to verify both install ZIPs")

    if args.blender_executable:
        try:
            exe = args.blender_executable
            if exe.name.casefold() not in {"blender", "blender.exe"} or not exe.is_file():
                raise ValueError("A Blender executable is required")
            proc = subprocess.run([str(exe.resolve()), "--version"], capture_output=True,
                                  text=True, timeout=15, check=False, shell=False)
            if proc.returncode:
                raise ValueError("Blender version command failed")
            reported = next(line for line in proc.stdout.splitlines()
                            if line.strip().startswith("Blender "))
            version = _version(reported)
        except (StopIteration, OSError, ValueError, UnicodeError, subprocess.SubprocessError):
            bad("blender_version", "The supplied Blender executable did not report a usable version")
            version = None
    elif args.blender_version:
        try:
            version = _version(args.blender_version)
        except ValueError:
            bad("blender_version", "Use a Blender version such as 5.3.1")
            version = None
    else:
        version = None
        add("blender_version", "not_checked", "Supply --blender-executable or --blender-version")
    if version is not None:
        minimum = tuple(blender_meta["minimum_blender"])
        origin = "executable reported" if args.blender_executable else "user supplied"
        if version < minimum:
            bad("blender_version", f"{_label(version)} ({origin}); minimum declared is {_label(minimum)}")
        else:
            add("blender_version", "pass",
                f"{_label(version)} ({origin}); meets declared minimum {_label(minimum)}, not behavior qualification")

    if args.blender_addon_dir:
        try:
            installed = verify_installed(args.blender_addon_dir)
            if installed["package"] != "blender_ue_bridge":
                raise ValueError("Incorrect add-on")
            if package_manifests.get("blender_ue_bridge.zip", installed) != installed:
                raise ValueError("Installed addon differs")
            add("blender_install_files", "pass",
                "Installed source files match package manifest; add-on enablement not checked")
        except (OSError, ValueError, KeyError, TypeError, SyntaxError):
            bad("blender_install_files", "Missing/mismatched installed add-on manifest; inspect and reinstall from a matching ZIP")
    else:
        add("blender_install_files", "not_checked", "Supply --blender-addon-dir to check installed files")

    needed = set(unreal_meta["required_editor_plugins"])
    if args.unreal_engine:
        try:
            engine = _find_engine(args.unreal_engine)
            build = _read_object(engine / "Build" / "Build.version")
            version_parts = tuple(build[k] for k in ("MajorVersion", "MinorVersion", "PatchVersion"))
            if any(type(n) is not int or n < 0 for n in version_parts):
                raise ValueError("Invalid engine version")
            add("unreal_version", "pass" if version_parts[0] == 5 else "warning",
                f"{_label(version_parts)} metadata; UE5 is target family, not a stock-host qualification")
            present = _locate_dependencies(engine, needed)
            for dep in sorted(needed):
                if dep in present:
                    add("engine_plugin:" + dep, "pass", "Native editor plugin descriptor present; runtime enablement not checked")
                else:
                    bad("engine_plugin:" + dep, "Required native editor plugin descriptor not found")
        except (OSError, KeyError, TypeError, ValueError):
            bad("unreal_engine", "Unable to inspect the selected Engine metadata/plugin tree")
    else:
        add("unreal_engine", "not_checked", "Supply --unreal-engine to check build metadata and required plugins")

    if args.unreal_project:
        try:
            project = args.unreal_project
            if project.suffix.casefold() != ".uproject":
                raise ValueError("Expected .uproject")
            desc = _read_object(project)
            entries = desc.get("Plugins", [])
            if not isinstance(entries, list):
                raise ValueError("Invalid Plugins list")
            explicit = {}
            for item in entries:
                name = item.get("Name")
                if not isinstance(name, str) or name.casefold() in explicit:
                    raise ValueError("Invalid or duplicate project plugin")
                explicit[name.casefold()] = item.get("Enabled")
            for name in sorted(needed | {"BlenderUEBridge"}):
                state = explicit.get(name.casefold())
                if state is False:
                    bad("project_plugin:" + name, "Explicitly disabled in project; enable manually before opening bridge")
                elif state is True:
                    add("project_plugin:" + name, "pass", "Explicitly enabled in project descriptor")
                else:
                    add("project_plugin:" + name, "warning", "No explicit project entry; confirm enablement in editor")
            try:
                installed = verify_installed(project.parent / "Plugins" / "BlenderUEBridge")
                if installed["package"] != "BlenderUEBridge":
                    raise ValueError("Incorrect Unreal plugin")
                if package_manifests.get("BlenderUEBridge.zip", installed) != installed:
                    raise ValueError("Installed version differs")
                add("unreal_install_files", "pass", "Project-local bridge source matches package manifest")
            except (OSError, ValueError, KeyError, TypeError, SyntaxError):
                bad("unreal_install_files", "Project-local bridge is missing or its file identity differs; install matching ZIP")
        except (OSError, ValueError, TypeError, AttributeError):
            bad("unreal_project", "Unable to inspect the selected .uproject descriptor")
    else:
        add("unreal_project", "not_checked", "Supply --unreal-project to inspect configuration and installed bridge")

    states = {r["status"] for r in rows}
    status = ("blocked" if "blocker" in states else
              "incomplete" if states & {"warning", "not_checked"} else
              "checks_passed")
    return {
        "status": status,
        "scope": "File identity and host/setup metadata only; no install, project mutation, editor launch or import qualification",
        "checks": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path, help="folder containing two install ZIPs")
    parser.add_argument("--packages-only", action="store_true", help="verify the install ZIP pair only, without inferring host readiness")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--blender-version", help="declared version; no host execution")
    group.add_argument("--blender-executable", type=Path,
                       help="run only this Blender executable with --version")
    parser.add_argument("--blender-addon-dir", type=Path, help="installed add-on folder")
    parser.add_argument("--unreal-engine", type=Path, help="Unreal install root or Engine folder")
    parser.add_argument("--unreal-project", type=Path, help="existing .uproject file")
    parser.add_argument("--json", action="store_true", help="machine-readable path-free results")
    args = parser.parse_args(argv)
    if args.packages_only:
        if any((args.blender_version, args.blender_executable, args.blender_addon_dir,
                args.unreal_engine, args.unreal_project)):
            parser.error("--packages-only cannot be combined with host checks")
        if args.package_dir is None:
            args.package_dir = OUT
    if not any((args.package_dir, args.blender_version, args.blender_executable,
                args.blender_addon_dir, args.unreal_engine, args.unreal_project)):
        args.package_dir = OUT
    report = check_setup(args)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(report["status"].upper())
        for row in report["checks"]:
            print(f"{row['status'].upper()} {row['check']}: {row['detail']}")
        print(report["scope"])
    return {"checks_passed": 0, "blocked": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
