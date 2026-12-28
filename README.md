<p align="center">
  <img src="docs/assets/unrealblender-banner.svg" alt="UnrealBlender — an artist-facing, agent-operable interoperability tool" width="960">
</p>

<p align="center">
  <a href="LICENSE"><img src="docs/assets/badge-license.svg" alt="Apache 2.0"></a>
  <a href="docs/QUALIFICATION.md"><img src="docs/assets/badge-preview.svg" alt="v0.5.0 preview"></a>
  <a href="docs/QUICKSTART.md"><img src="docs/assets/badge-blender.svg" alt="Blender FBX"></a>
  <a href="docs/QUICKSTART.md"><img src="docs/assets/badge-unreal.svg" alt="Unreal assets"></a>
</p>

**One bridge, two ways to work.** Artists inspect and transfer assets from Blender to Unreal; agents can use the same admission rules, structured requests and verified handoff identities. Supported content becomes editable native Unreal assets rather than an opaque conversion result.

## 🚀 Quick Install

**[Download v0.5.0](https://github.com/KennethJSmithDev/UnrealBlender/releases/tag/v0.5.0)** — no build step required.

| Host | Download | Install |
| --- | --- | --- |
| **Blender** | [blender_ue_bridge.zip](https://github.com/KennethJSmithDev/UnrealBlender/releases/download/v0.5.0/blender_ue_bridge.zip) | Preferences > Add-ons > Install from Disk; enable Blender to Unreal Material Bridge. |
| **Unreal Editor** | [BlenderUEBridge.zip](https://github.com/KennethJSmithDev/UnrealBlender/releases/download/v0.5.0/BlenderUEBridge.zip) | Extract into the project's `Plugins/` directory; enable the bridge and Python Editor Script Plugin and Editor Scripting Utilities if prompted. |

Select your mesh and armature in Blender. Open the **Unreal Bridge** sidebar (N), inspect the selection, resolve blockers, and export. In Unreal, use **Tools > Inspect Blender Material Bundle...** before **Tools > Import Blender Material Bundle...** (Windows).

No custom engine fork or cloud service required. For source packaging, run `python package_addons.py`; optional integrity check: `python check_setup.py --packages-only --package-dir dist`. See the [Quickstart](docs/QUICKSTART.md) and [setup guide](docs/SETUP-CHECK.md).

> [!IMPORTANT]
> **Public preview, not 1.0.** Native tests used Blender 5.3.1 and UE5.9 on Windows. Three real donor import cases passed native asset and material-slot checks, with all 54 saved packages byte-identical on repeat. A complex character had a bind-matrix warning. Full visual/deformation equivalence, independent clean-workstation testing, other host versions, scene reconstruction and live MCP transport are not qualified. Start in a disposable project.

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

**For agents:** See the [agent workflow](docs/AGENT-WORKFLOW.md) for local inspect, export, validate and import operations. All four local operations were exercised across real Blender and Unreal hosts; live MCP binding is not yet qualified. No server or cloud dependency is required.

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
