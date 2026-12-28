"""Create local install ZIPs from the checked-out UnrealBlender source."""

from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dist"
PACKAGES = {
    "blender_ue_bridge.zip": (
        ROOT / "blender_addon" / "blender_ue_bridge",
        # scene_export.py is experimental source-only until native scene
        # reconstruction is qualified; it is not part of the install ZIP.
        ["__init__.py", "pbr_export.py", "bake_channels.py", "character_transfer.py"],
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


def main():
    OUT.mkdir(exist_ok=True)
    for name, (source, members) in PACKAGES.items():
        destination = OUT / name
        if destination.exists():
            raise FileExistsError(f"Choose a clean output folder: {destination}")
        for member in members:
            if not (source / member).is_file():
                raise FileNotFoundError(source / member)
        with zipfile.ZipFile(destination, "x", zipfile.ZIP_DEFLATED) as archive:
            for member in members:
                archive.write(source / member, f"{source.name}/{member}")
        with zipfile.ZipFile(destination) as archive:
            if archive.testzip() is not None:
                raise RuntimeError(f"Archive verification failed: {destination}")
        print(destination)


if __name__ == "__main__":
    main()
