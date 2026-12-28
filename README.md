<p align="center">
  <img src="docs/assets/unrealblender-banner.svg" alt="UnrealBlender — an artist-facing, agent-operable interoperability tool" width="960">
</p>

<p align="center">
  <a href="LICENSE"><img src="docs/assets/badge-license.svg" alt="Apache 2.0"></a>
  <a href="docs/QUALIFICATION.md"><img src="docs/assets/badge-preview.svg" alt="Dev preview"></a>
  <a href="docs/QUICKSTART.md"><img src="docs/assets/badge-blender.svg" alt="Blender FBX"></a>
  <a href="docs/QUICKSTART.md"><img src="docs/assets/badge-unreal.svg" alt="Unreal assets"></a>
</p>

**One bridge, two ways to work.** Artists inspect and transfer assets from Blender to Unreal; agents can use the same admission rules, structured requests and verified handoff identities. Supported content becomes editable native Unreal assets rather than an opaque conversion result.

## 🚀 Quick Install

Download the [source ZIP](https://github.com/KennethJSmithDev/UnrealBlender/archive/refs/heads/main.zip) or clone the repository. Run from the checkout root with a fresh `dist/` folder:

```sh
python package_addons.py
```

Optional: run `python check_setup.py --package-dir dist` to verify package identity. See the [setup guide](docs/SETUP-CHECK.md) for host checks.

| Host | Install |
| --- | --- |
| **Blender** | In Preferences → Add-ons, install and enable `dist/blender_ue_bridge.zip`. |
| **Unreal Editor** | Extract `dist/BlenderUEBridge.zip` into your project's `Plugins/` folder. Enable Blender UE Material Bridge, Python Editor Script Plugin and Editor Scripting Utilities if prompted. |

Select your mesh and its armature in Blender. In the 3D View sidebar, use **Unreal Bridge → Inspect Unreal Bridge Selection** before exporting. Then **File → Export → Unreal Material Bundle**. In Unreal, use **Tools → Import Blender Material Bundle** (Windows), or the Python entry point in the [Quickstart](docs/QUICKSTART.md).

> [!IMPORTANT]
> Development preview: 200 offline tests passed (4 environment skips), and seven native import cases passed in a fresh project using Blender 5.3.1 and the installed UE5.9 editor. Supported material, skeletal animation, evaluated constraints and relative morph fixtures passed native readback. Source scene metadata is informational; complete native scene reconstruction, pristine stock installation, broad character/animation support and production shader visual fidelity remain unqualified. Test in a disposable project before using production assets.

## ✨ One interoperability workflow

- Inspects actual selection and material admission, with per-domain counts, blockers and a JSON report.
- Transfers geometry, rigging and named material slots through native FBX.
- Carries supported PBR parameters and texture channels in a portable, inspectable bundle.
- Builds native Unreal materials and verifies assignments without overwriting unrelated assets.
- Offers an optional native glTF material-instance path and bounded UV channel baking, including supported static Mapping and uniform RGBA Mix graphs.
- Opt-in single-mesh, single-armature animation and neutral relative morph transfer, including bounded evaluated same-armature constraints; records source scene metadata without importing actors or levels.
- Includes an optional USD/MaterialX graph diagnostic and normalization helper; not a general shader translator or visual-equivalence guarantee.
- Refuses unsupported graphs explicitly instead of silently approximating them.

```mermaid
flowchart LR
    A["Artist: Blender inspector"] --> B["Shared admission + export"]
    E["Agent: structured request"] --> B
    B --> C["Verified bundle: FBX, metadata, textures"]
    C --> D["Native Unreal import"]
    D --> F["Editable assets + verified receipts"]
```

**For agents:** See the [agent workflow](docs/AGENT-WORKFLOW.md) for local inspect, export, validate and import operations. The Blender host wrapper has an actual native test; Unreal wrapper dispatch is mock-tested and live MCP binding is not yet qualified. No server or cloud dependency is required.

## 📚 Learn more

| [Setup check](docs/SETUP-CHECK.md) | [Quickstart](docs/QUICKSTART.md) | [Qualification](docs/QUALIFICATION.md) | [Alternatives](docs/ALTERNATIVES.md) | [Release checklist](docs/RELEASE-CHECKLIST.md) |
| --- | --- | --- | --- | --- |
| Offline install diagnostics | Installation and examples | Observed engine tests and limitations | Other native transfer workflows | Remaining compatibility and visual gates |

<details>
<summary>Development and testing</summary>

Run the offline suite with `python -m unittest discover -s tests -v`. These checks do not establish renderer fidelity. The reproduction scripts are in `release_fixture/`. See [AGENTS.md](AGENTS.md) for the engineering contract.

</details>

## License

[Apache-2.0](LICENSE). Blender and Unreal Engine are their respective owners' technologies; this project is independent.
