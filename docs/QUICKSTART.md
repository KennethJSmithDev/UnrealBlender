# Bring one Blender material into Unreal

**Development preview.** Start in a disposable Unreal project, not on the only copy of a production character. The bridge does not patch your existing character in place. It sends a native FBX plus a small description of the supported Blender materials into a separate Unreal content folder.

## One-time setup

- Install Blender (add-on declares 4.2 minimum) and Unreal Editor separately. No custom engine fork, cloud account, Python wheel or live Blender↔Unreal connection is required. For versions actually tested, see [what was qualified](QUALIFICATION.md) and the receipts delivered with this build; a target version is not a tested version.
- **Blender:** In *Edit → Preferences → Add-ons*, use *Install from Disk* (or *Install* on older versions), select the inner `blender_ue_bridge.zip` add-on ZIP, then enable it. **Not the outer engineering ZIP.** If you only have the source tree, zip the `blender_addon/blender_ue_bridge` directory so the ZIP starts with `blender_ue_bridge/__init__.py`. [Blender add-on installation](https://docs.blender.org/manual/en/latest/editors/preferences/addons.html)
- **Unreal:** Close the test editor. Copy `unreal_plugin/BlenderUEBridge` into `<YourProject>/Plugins/` so the descriptor is at `Plugins/BlenderUEBridge/BlenderUEBridge.uplugin`. Open the project, enable **Blender UE Material Bridge**, **Python Editor Script Plugin** and **Editor Scripting Utilities** in *Edit → Plugins*, then restart if prompted. Use the editor, not a packaged game. [Epic's Python setup](https://dev.epicgames.com/documentation/en-us/unreal-engine/scripting-the-unreal-editor-using-python)

## First transfer

1. In Blender, select a mesh in Object Mode. Give its material a unique, uncomplicated name such as `JacketYellow`. Connect a **Principled BSDF** directly to **Material Output → Surface**. For a first pass, set Base Color to yellow and Roughness to 0.6. For a textured second pass, connect an ordinary Image Texture to Base Color, using the mesh's first UV map. Select the armature too if exporting a skinned character. Save your original `.blend`.
2. Choose **File → Export → Unreal Material Bundle (.uebridge)**. Keep **Reject unsupported shaders** on and choose a **new** destination such as `Jacket01.uebridge`. This is a folder, not a ZIP or a single asset. For a scripted export, in Blender's Python Console (`Shift+F4`), run:

   ```python
   from pathlib import Path
   from blender_ue_bridge import export_bundle
   bundle = Path.home() / 'BridgeReview' / 'Jacket01.uebridge'
   bundle.parent.mkdir(exist_ok=True)
   export_bundle(bpy.context, str(bundle), strict=True)
   print(bundle / 'manifest.json')
   ```

   Keep the files together. `manifest.json` describes material slots and texture interpretation; the FBX carries geometry and skinning. Inspect/export a fresh bundle rather than manually replacing an old one.
3. In Unreal, choose **Python** in the Output Log command dropdown and run the following, substituting your exported `manifest.json` path if you used the Blender menu. On Windows the plugin also provides **Tools → Import Blender Material Bundle...** as a convenience; choose `manifest.json` in that dialog. The Python entry point does not need the file picker.

   ```python
   import blender_ue_bridge as b
   from pathlib import Path
   print(b.import_bundle(str(Path.home() / 'BridgeReview' / 'Jacket01.uebridge' / 'manifest.json')))
   ```

4. In the Content Browser, open the **new imported mesh** under `/Game/BlenderUEBridge`. Inspect its material slots: `JacketYellow` should select the yellow material. Open the material to check Base Color and Roughness, not just the thumbnail. The importer writes a receipt under your project's `Saved/BlenderUEBridge` folder. Importing the identical bundle again checks the existing binding rather than overwriting it; distinct bundle bytes receive a different destination. Compare the source and imported mesh under neutral light before relying on it in production.

This is a short first transfer once both hosts and plugins are ready. A cold Unreal editor launch, shader compilation, source texture size and rig complexity affect elapsed time; five-minute completion is a workflow target, not a benchmark.

**For an existing character:** Export one rig at a time. Do not mix unrigged meshes with skinned meshes in the same bundle. A Principled setup can be wrapped in nested node groups if the relevant sockets simply pass supported inputs through. Reroutes and supported constants work; a custom grouped shader is not automatically equivalent. The importer checks the native mesh class and skeleton instead of silently accepting a static fallback. It does not import animation clips.

## If it does not match

- **Unsupported node or coordinate setup:** Keep strict mode on. It tells you when the source is outside the supported subset. On a duplicate material, manually bake the relevant channel to a file and wire it directly to Principled BSDF over the first UV set. The bridge is not a general graph translator or automated baker.
- **Color/roughness looks wrong:** Use a PNG or JPEG color image for painted base color, but a non-color image for packed roughness, metalness or a normal map. Select the intended packed channel explicitly; do not encode data maps as sRGB. Use flat, repeating, linearly filtered image sampling. For a normal map use a tangent-space **Normal Map** node at strength 1. Compare bump direction as well as overall color.
- **Hair or skin differs:** Groom transfer, complex skin shading, physics, animation retargeting and scientific anatomy are out of scope. This exporter does not bake animation clips or apply geometry modifiers. Keep the established groom/character pipeline; do not replace it just to transfer material slots.
- **Name, path or destination collision:** Do not delete project assets. Check the receipt/log; give materials distinct FBX-safe names, then export to a fresh bundle. The goal is to fail rather than silently assign a material to the wrong slot. Use separate projects for isolated experiments.

See [existing transfer options](ALTERNATIVES.md) and the [release checklist](RELEASE-CHECKLIST.md).
