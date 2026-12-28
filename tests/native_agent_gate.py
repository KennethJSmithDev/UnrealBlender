"""Native UE half of tests/blender_agent_fixture.py; called by a trusted disposable-project harness.

No launches, sockets, writes outside the isolated native importer, or cleanup.
Returns a compact path-free receipt. Failures raise; preserve the isolated case for review.
"""
import hashlib
import json
from pathlib import Path


def qualify(bundle_parent, handoff_path, allowed_game_root):
    """Require the synthetic Blender handoff and a fresh child of a named UE root."""
    import unreal
    import blender_ue_bridge as installed_bridge
    from agent_tools.provider import LocalTools

    root = Path(bundle_parent).resolve(strict=True)
    handoff = Path(handoff_path).resolve(strict=True)
    assert handoff.parent == root and handoff.name == 'source-receipt.json'
    proof = json.loads(handoff.read_text(encoding='utf-8'))
    assert proof['request_ids'] == ['synthetic-check', 'synthetic-export']
    assert proof['export_state'] == 'exported' and proof['inspector_admission'] == 'strict_direct'
    assert proof['selected_unchanged'] and proof['result_path_free']
    assert proof['mesh_type'] == 'static' and proof['materials'] == proof['payload_files'] == 1

    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())).resolve(strict=True)
    assert Path(installed_bridge.__file__).resolve(strict=True).is_relative_to(project/'Plugins'/'BlenderUEBridge')
    # Default dispatch, not a mock or injected native importer.
    host = LocalTools('unreal', allowed_roots=[root], allowed_game_root=allowed_game_root, allow_write=True)
    assert {t['name'] for t in host.list_tools()} == {'inspect_bundle', 'import_bundle'}
    exact, digest = proof['manifest_sha256'], proof['bundle_digest']
    ins = dict(protocol_version=1, request_id='synthetic-ucheck', operation='inspect_bundle',
               manifest_path=str(root/'Fixture.uebridge'/'manifest.json'),
               expected_manifest_sha256=exact, expected_bundle_digest=digest)
    destination = allowed_game_root + '/Fixture01'
    imp = dict(ins, request_id='synthetic-uimport', operation='import_bundle',
               destination=destination, material_backend='graph')
    lib = unreal.EditorAssetLibrary
    disk = project/'Content'/destination.removeprefix('/Game/')
    assert not lib.does_directory_exist(destination) and not disk.exists(), 'Use a fresh isolated destination'
    checked = host.call_tool('inspect_bundle', ins)
    assert checked['state'] == 'bundle_validated', checked
    wrong = ('1' if digest[0] == '0' else '0') + digest[1:]
    stale = host.call_tool('import_bundle', dict(imp, expected_bundle_digest=wrong))
    assert (stale['state'],stale['blocker']['code']) == ('blocked','bundle_identity_mismatch'), stale
    assert not lib.does_directory_exist(destination) and not disk.exists()
    native = host.call_tool('import_bundle', imp)
    assert native['state'] == 'imported', native
    assert native['mesh_type'] == 'static' and native['native_materials'] == 1
    assert native['material_backend'] == native['material_backend_requested'] == 'graph'
    for rec in (checked, native):
        assert rec['manifest_sha256'] == exact and rec['bundle_digest'] == digest
        for val in (str(root), str(project), '/Game/'):
            assert val not in json.dumps(rec)
    paths = sorted(lib.list_assets(destination, recursive=True, include_folder=False))
    assets = [lib.load_asset(p) for p in paths]
    meshes = [a for a in assets if isinstance(a, unreal.StaticMesh)]
    materials = [a for a in assets if isinstance(a, unreal.Material)]
    assert len(meshes) == len(materials) == 1
    slots = meshes[0].get_editor_property('static_materials')
    assert len(slots) == 1 and slots[0].get_editor_property('material_interface') == materials[0]
    assert str(slots[0].get_editor_property('material_slot_name')) == 'FixtureMaterial'
    assert not list(unreal.MaterialEditingLibrary.get_material_error_expressions(materials[0]) or ())

    def package_hashes():
        return {str(p.relative_to(disk)):hashlib.sha256(p.read_bytes()).hexdigest()
                for p in disk.rglob('*') if p.is_file()}

    before = package_hashes()
    assert before and any(k.endswith('.uasset') for k in before)
    repeat = host.call_tool('import_bundle', imp)
    assert (repeat['state'], repeat['blocker']['code']) == ('blocked', 'destination_exists'), repeat
    assert before == package_hashes() and paths == sorted(lib.list_assets(destination, recursive=True, include_folder=False))
    return {'scope':'actual authorized local Python providers; no live MCP or network transport tested',
            'blender':proof['blender'], 'engine':unreal.SystemLibrary.get_engine_version(),
            'operation_states':['inspected','exported',checked['state'],native['state']],
            'request_ids':[*proof['request_ids'],checked['request_id'],native['request_id']],
            'inspector_admission':proof['inspector_admission'], 'source_unchanged':proof['selected_unchanged'],
            'manifest_sha256':exact,'bundle_digest':digest,'source_bytes':proof['temporary_bundle_bytes'],
            'native_assets':len(assets),'native_meshes':len(meshes),'native_materials':len(materials),
            'observed_slot':'FixtureMaterial','bound_to_imported_material':True,'native_backend':'graph',
            'stale_digest':'blocked before creating target', 'repeat':'blocked; package hashes and listing unchanged',
            'unchanged_package_count':len(before),'outputs_path_free':True}
