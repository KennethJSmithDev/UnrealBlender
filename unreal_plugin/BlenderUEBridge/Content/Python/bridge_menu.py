"""A user-triggered Windows file picker; a console entry point is available on other hosts."""
import ctypes
import os
from ctypes import wintypes as w
from pathlib import Path

def _pick_windows_manifest():
    # Called only from the user's Tools menu, never on startup or in a commandlet.
    class OPENFILENAMEW(ctypes.Structure):
        _fields_=[
            ("lStructSize",w.DWORD),("hwndOwner",w.HWND),("hInstance",w.HINSTANCE),
            ("lpstrFilter",w.LPCWSTR),("lpstrCustomFilter",w.LPWSTR),("nMaxCustFilter",w.DWORD),
            ("nFilterIndex",w.DWORD),("lpstrFile",w.LPWSTR),("nMaxFile",w.DWORD),
            ("lpstrFileTitle",w.LPWSTR),("nMaxFileTitle",w.DWORD),("lpstrInitialDir",w.LPCWSTR),
            ("lpstrTitle",w.LPCWSTR),("Flags",w.DWORD),("nFileOffset",w.WORD),("nFileExtension",w.WORD),
            ("lpstrDefExt",w.LPCWSTR),("lCustData",ctypes.c_ssize_t),("lpfnHook",ctypes.c_void_p),
            ("lpTemplateName",w.LPCWSTR),("pvReserved",ctypes.c_void_p),("dwReserved",w.DWORD),("FlagsEx",w.DWORD)]
    size=32768
    buf=ctypes.create_unicode_buffer(size)
    spec=OPENFILENAMEW()
    spec.lStructSize=ctypes.sizeof(spec)
    user32=ctypes.WinDLL("user32",use_last_error=True)
    user32.GetActiveWindow.restype=w.HWND
    spec.hwndOwner=user32.GetActiveWindow()
    spec.lpstrTitle="Import Blender material bundle"
    spec.lpstrFilter="Material manifest (*.json)\0*.json\0\0"
    spec.nFilterIndex=1
    spec.lpstrFile=ctypes.cast(buf,w.LPWSTR)
    spec.nMaxFile=size
    # Existing path/file; do not let the dialog change process working directory.
    spec.Flags=0x00001000|0x00000800|0x00000008|0x00080000
    lib=ctypes.WinDLL("comdlg32",use_last_error=True)
    lib.GetOpenFileNameW.argtypes=[ctypes.POINTER(OPENFILENAMEW)]
    lib.GetOpenFileNameW.restype=w.BOOL
    if lib.GetOpenFileNameW(ctypes.byref(spec)):
        return buf.value
    err=lib.CommDlgExtendedError()
    if err: raise RuntimeError("Windows file dialog failed (0x%X)" % err)
    return None

def inspect_bundle_file(path):
    """Shared manifest and payload admission; read-only, no Unreal mutation."""
    from bridge_contract import prepare_bundle
    bundle=prepare_bundle(Path(path))
    m=bundle["manifest"]
    return {"state":"bundle_validated","mesh_type":m["mesh_type"],
            "material_count":len(m["materials"]),"payload_count":len(bundle["files"]),
            "warnings":list(m["warnings"]),"digest":bundle["digest"]}


def _warning_text(warnings, limit=4):
    shown=[str(w)[:200] for w in warnings[:limit]]
    if len(warnings)>limit:
        shown.append(f"{len(warnings)-limit} more; see the Output Log or manifest.")
    return "\n".join(shown)


def _summary_text(info):
    message=(f"Bundle validated: {info['mesh_type']} mesh\n"
             f"Materials: {info['material_count']} | Payload files: {info['payload_count']}\n"
             f"Warnings: {len(info['warnings'])}\n"
             f"Identity: {info['digest'][:16]}\n\n"
             "The bundle was checked without creating assets. Native import, compilation and visual fidelity still need to pass.")
    notes=_warning_text(info["warnings"])
    return message+("\n\n"+notes if notes else "")


def _notify(u,title,message,error=False):
    # Keep the log available even on a host without the optional dialog API.
    (u.log_error if error else u.log)("UnrealBlender: "+str(message))
    try:
        dialog=getattr(u,"EditorDialog",None)
        kind=getattr(u,"AppMsgType",None)
        if dialog is not None and kind is not None:
            dialog.show_message(title,str(message),kind.OK)
    except Exception as exc:
        u.log_warning("UnrealBlender result dialog unavailable: "+str(exc))


def choose_and_inspect():
    import unreal as u
    if os.name!="nt":
        u.log_warning("Use Python: import bridge_menu; bridge_menu.inspect_bundle_file('/absolute/path/manifest.json')")
        return
    path=_pick_windows_manifest()
    if not path:
        return
    try:
        info=inspect_bundle_file(path)
        _notify(u,"UnrealBlender bundle inspection",_summary_text(info))
    except Exception as exc:
        _notify(u,"UnrealBlender inspection blocked",str(exc)+"\n\nNo native assets were created.",error=True)


def choose_and_import(material_backend="graph"):
    import unreal as u
    if os.name!="nt":
        u.log_warning("Use Python: import blender_ue_bridge as b; b.import_bundle('/absolute/path/manifest.json')")
        return
    path=_pick_windows_manifest()
    if not path:
        return
    try:
        info=inspect_bundle_file(path)
    except Exception as exc:
        _notify(u,"UnrealBlender import blocked",str(exc)+"\n\nNo native assets were created.",error=True)
        return
    # The selected artist operation invokes the same fail-closed native importer.
    from blender_ue_bridge import import_bundle
    try:
        receipt=import_bundle(Path(path),material_backend=material_backend)
        warnings=receipt.get("warnings",info["warnings"])
        message=(f"Status: {receipt['state']}\nOutput: {receipt['asset_root']}\n"
                 f"Backend: {receipt.get('material_backend','graph')}\n"
                 f"Assets: {len(receipt.get('assets',[]))} | Warnings: {len(warnings)}")
        notes=_warning_text(warnings)
        _notify(u,"UnrealBlender import result",message+("\n\n"+notes if notes else ""))
    except Exception as exc:
        _notify(u,"UnrealBlender import stopped",
                str(exc)+"\n\nCheck the Output Log and the isolated target folder. Existing assets are not overwritten; do not delete or retry a partial target blindly.",error=True)


def register():
    import unreal
    menus=unreal.ToolMenus.get()
    menu=menus.extend_menu("LevelEditor.MainMenu.Tools")
    inspect_entry=unreal.ToolMenuEntry(name="BlenderUEBridge.InspectBundle",type=unreal.MultiBlockType.MENU_ENTRY)
    inspect_entry.set_label("Inspect Blender Material Bundle...")
    inspect_entry.set_tool_tip("Read-only bundle and payload validation before creating any native assets.")
    inspect_entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON,"","import bridge_menu; bridge_menu.choose_and_inspect()")
    menu.add_menu_entry("BlenderUEBridge",inspect_entry)
    entry=unreal.ToolMenuEntry(name="BlenderUEBridge.ImportBundle",type=unreal.MultiBlockType.MENU_ENTRY)
    entry.set_label("Import Blender Material Bundle...")
    entry.set_tool_tip("Rebuild supported Principled materials and bind them to newly imported FBX mesh slots.")
    entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON,"","import bridge_menu; bridge_menu.choose_and_import()")
    menu.add_menu_entry("BlenderUEBridge",entry)
    native_entry=unreal.ToolMenuEntry(name="BlenderUEBridge.ImportNativeMaterials",type=unreal.MultiBlockType.MENU_ENTRY)
    native_entry.set_label("Import Blender Material Bundle (Native glTF Preview)...")
    native_entry.set_tool_tip("Reuse native material instances for normalized PBR. Unsupported inputs fall back to the graph path only before import starts.")
    native_entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON,"","import bridge_menu; bridge_menu.choose_and_import('native_gltf')")
    menu.add_menu_entry("BlenderUEBridge",native_entry)
    menus.refresh_all_widgets()
