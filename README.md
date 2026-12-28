<p align="center">
  <img src="docs/assets/unrealblender-banner.svg" alt="UnrealBlender — author in Blender, import native materials into Unreal" width="960">
</p>

<p align="center">
  <a href="LICENSE"><img src="docs/assets/badge-license.svg" alt="Apache 2.0"></a>
  <a href="docs/QUALIFICATION.md"><img src="docs/assets/badge-preview.svg" alt="Dev preview"></a>
  <a href="docs/QUICKSTART.md"><img src="docs/assets/badge-blender.svg" alt="Blender FBX"></a>
  <a href="docs/QUICKSTART.md"><img src="docs/assets/badge-unreal.svg" alt="Unreal assets"></a>
</p>

## 🚀 Quick Install

Use the source checkout for the version you intend to test. This document describes the `dev/native-material-pipeline` development preview; the [stable main source ZIP](https://github.com/KennethJSmithDev/UnrealBlender/archive/refs/heads/main.zip) may expose an earlier feature set. Run from the selected checkout's root with a fresh `dist/` folder:

```sh
python package_addons.py
```

| Host | Install |
| --- | --- |
| **Blender** | In Preferences → Add-ons, install and enable `dist/blender_ue_bridge.zip`. |
| **Unreal Editor** | Extract `dist/BlenderUEBridge.zip` into your project's `Plugins/` folder. Enable Blender UE Material Bridge, Python Editor Script Plugin and Editor Scripting Utilities if prompted. |

Select your mesh and its armature in Blender, then **File → Export → Unreal Material Bundle**. In Unreal, use **Tools → Import Blender Material Bundle** (Windows), or the Python entry point in the [Quickstart](docs/QUICKSTART.md).

> [!IMPORTANT]
> Development preview: tested with Blender 5.3.1 and the installed UE5.9 editor. Synthetic native material, skeletal usage, bounded active bone animation and relative morph fixtures passed readback. Source scene metadata is informational; complete native scene reconstruction, pristine stock installation, broad character/animation support and production shader visual fidelity remain unqualified. Test in a disposable project before using production assets.

## ✨ What it does

- Transfers geometry, rigging and named material slots through native FBX.
- Carries supported PBR parameters and texture channels in a portable, inspectable bundle.
- Builds native Unreal materials and verifies assignments without overwriting unrelated assets.
- Offers an optional native glTF material-instance path and bounded procedural channel baking.
- Opt-in single-mesh, single-armature bone animation and neutral relative morph transfer; records source scene metadata without importing actors or levels.
- Includes an optional USD/MaterialX graph diagnostic and normalization helper; not a general shader translator or visual-equivalence guarantee.
- Refuses unsupported graphs explicitly instead of silently approximating them.

```mermaid
flowchart LR
    A["Blender source"] --> B["FBX + material metadata + textures"]
    B --> C["Native Unreal import"]
    C --> D["Editable assets + verified slots"]
```

## 📚 Learn more

| [Quickstart](docs/QUICKSTART.md) | [Qualification](docs/QUALIFICATION.md) | [Alternatives](docs/ALTERNATIVES.md) | [Release checklist](docs/RELEASE-CHECKLIST.md) |
| --- | --- | --- | --- |
| Installation and examples | Observed engine tests and limitations | Other native transfer workflows | Remaining compatibility and visual gates |

<details>
<summary>Development and testing</summary>

Run the offline suite with `python -m unittest discover -s tests -v`. These checks do not establish renderer fidelity. The reproduction scripts are in `release_fixture/`. See [AGENTS.md](AGENTS.md) for the engineering contract.

</details>

## License

[Apache-2.0](LICENSE). Blender and Unreal Engine are their respective owners' technologies; this project is independent.
