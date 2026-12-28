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

def choose_and_import(material_backend="graph"):
    import unreal
    if os.name != "nt":
        unreal.log_warning("Use Python: import blender_ue_bridge as b; b.import_bundle('/absolute/path/manifest.json')")
        return
    path=_pick_windows_manifest()
    if path:
        from blender_ue_bridge import import_bundle
        try:
            r=import_bundle(Path(path),material_backend=material_backend)
            unreal.log("Blender UE Bridge: " + r["state"] + " " + r["asset_root"])
        except Exception as exc:
            unreal.log_error("Blender UE Bridge: "+str(exc))
            raise

def register():
    import unreal
    menus=unreal.ToolMenus.get()
    menu=menus.extend_menu("LevelEditor.MainMenu.Tools")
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
