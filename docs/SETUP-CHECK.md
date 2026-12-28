# Install and check your setup

**Development preview.** No installer wizard, external wheel, Unreal rebuild, cloud account, or live Blender connection is required. You need Blender and Unreal Editor installed. These checks are offline metadata/file checks, not a guarantee of import or shader fidelity.

## 1. Make the two install ZIPs

From the matching source checkout, with Python 3.10 or newer:

```sh
python package_addons.py
python check_setup.py --package-dir dist
```

The first command creates only `dist/blender_ue_bridge.zip` and `dist/BlenderUEBridge.zip`. Each contains the explicit runtime file list, license, package version, and a `BRIDGE-PACKAGE.json` listing source-file SHA-256 checksums. Both ZIPs are checked for CRC and member identities before use. An existing ZIP is never overwritten; use `--output-dir new-folder` for another revision and point the checker there. The package manifests establish content identity, not publisher authentication.

## 2. Install into disposable projects first

For a package-only pass/fail with no implication that either host was tested, run `python check_setup.py --packages-only --package-dir dist`. For downloaded release ZIPs, substitute their containing directory for `dist`. The package checker reads the two ZIPs directly without requiring a source checkout.

- **Blender:** In Preferences → Add-ons, select **Install from Disk** and choose `blender_ue_bridge.zip`. Enable the add-on.
- **Unreal Editor:** Close the editor, extract `BlenderUEBridge.zip` into your project’s `Plugins/` folder, and check that `Plugins/BlenderUEBridge/BlenderUEBridge.uplugin` exists. Open the editor, confirm **Blender UE Material Bridge**, **Python Editor Script Plugin**, and **Editor Scripting Utilities** are enabled, and restart if prompted. Do not extract over an existing installation; keep the old one until the replacement is checked.

No engine or add-on install happens automatically.

## 3. Diagnose version, dependencies and installed file identity

Use your actual paths instead of the examples:

```sh
python check_setup.py --package-dir dist --blender-version 5.3.1 --unreal-engine "C:/UE/UE_5.x" --unreal-project "C:/Game/Test.uproject"
```

The version flag uses the number you supply without starting Blender. Alternatively, pass `--blender-executable "C:/Blender/blender.exe"` to run only `blender --version`. Pass `--blender-addon-dir` pointing at the installed `blender_ue_bridge` directory to verify its source files. The Unreal check reads the Engine build metadata, finds required native plugin descriptors, reads explicit project enablement settings, and verifies the project-local installed source against its manifest. It never writes the project or opens Unreal Editor.

A JSON report is available with `--json` (no personal paths). Exit statuses:

| Status | Code | Meaning |
|---|---:|---|
| checks_passed | 0 | All requested setup checks passed, not a material/import qualification. |
| blocked | 1 | A package, dependency, version, or installed-file check found a blocker. |
| incomplete | 2 | A host or installation was not checked, or explicit enablement remains uncertain. |

The add-on declares Blender 4.2 as its minimum; review the actual tested versions in [Qualification](QUALIFICATION.md). Missing plugin descriptors aren't resolved by downloading replacements. A descriptor on disk does not prove that it loaded; a pristine stock engine install needs its own qualification. The checker cannot confirm that Blender enabled the add-on or that Unreal has loaded its native dependencies.

Use the [Quickstart](QUICKSTART.md) to transfer a simple selected Principled material into a fresh Unreal content root. Keep private models, qualifiers, and old review ZIPs out of the shipped packages.
