"""Unreal runs Content/Python/init_unreal.py on Python startup."""
import unreal
try:
    cmdline = unreal.SystemLibrary.get_command_line().lower()
    if "-run=" not in cmdline and "-unattended" not in cmdline:
        import bridge_menu
        bridge_menu.register()
except Exception as exc:
    unreal.log_warning("Blender UE Bridge menu unavailable; Python import_bundle is still available: " + str(exc))
