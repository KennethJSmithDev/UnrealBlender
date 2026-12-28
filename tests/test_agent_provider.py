"""The callable seam advertises exactly what the selected host and grant allow."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_tools.provider import LocalTools


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.inspect = dict(protocol_version=1, request_id='demo', operation='inspect_selected',
                            selected_objects=['Hero'], scene_name='Scene', blend_path=None)
        self.export = dict(self.inspect, operation='export_selected', output_directory=str(self.root/'New.uebridge'))

    def test_definitions_are_exact_independent_wire_schema_variants(self):
        schema = Path(__file__).resolve().parents[1]/'agent_tools'/'request.schema.json'
        variants = {v['properties']['operation']['const']:v for v in json.loads(schema.read_text())['oneOf']}
        for host, names in [('blender', ['inspect_selected','export_selected']), ('unreal', ['inspect_bundle','import_bundle'])]:
            for writable in [True,False]:
                with self.subTest(host=host,writable=writable):
                    provider = LocalTools(host, allowed_roots=[self.root], allow_write=writable)
                    advertised = provider.list_tools(); expected = names if writable else names[:1]
                    self.assertEqual([d['name'] for d in advertised], expected)
                    for d in advertised:
                        self.assertEqual(d['inputSchema'], variants[d['name']]); d['inputSchema'].clear()
                    self.assertIn('properties', provider.list_tools()[0]['inputSchema'])

    def test_no_call_when_write_or_operation_not_granted(self):
        provider = LocalTools('blender', allowed_roots=[self.root])
        with patch('agent_tools.blender_host.run') as native:
            for op, args, code in [('export_selected',self.export,'tool_not_enabled'),
                                   ('inspect_bundle',self.inspect,'tool_not_enabled'),
                                   ('inspect_selected',self.export,'tool_operation_mismatch'),
                                   ('inspect_selected',dict(self.inspect,allowed_roots=[]),'invalid_request_fields')]:
                with self.subTest(op=op,code=code):
                    got = provider.call_tool(op,args)
                    self.assertEqual((got['state'],got['blocker']['code'],got['request_id']),('blocked',code,'demo'))
            native.assert_not_called()

    def test_malformed_arguments_fail_closed_without_host_dispatch(self):
        provider = LocalTools('blender', allowed_roots=[self.root], allow_write=True)
        with patch('agent_tools.blender_host.run') as native:
            for args in (None, [], 'not a JSON object', {}, dict(self.inspect, selected_objects=[])):
                got = provider.call_tool('inspect_selected', args)
                self.assertEqual(got['state'],'blocked')
                self.assertEqual(got['stage'],'provider_dispatch')
            native.assert_not_called()

    def test_provider_forwards_only_to_bound_host_with_private_grants(self):
        roots = [self.root]; local = LocalTools('blender', allowed_roots=roots, allow_write=True)
        roots.clear()
        with patch('agent_tools.blender_host.run',return_value={'state':'exported'}) as native:
            self.assertEqual(local.call_tool('export_selected',self.export), {'state':'exported'})
            native.assert_called_once_with(self.export, allowed_roots=(self.root,))
        ue = LocalTools('unreal',allowed_roots=[self.root],allowed_game_root='/Game/Demo')
        ins = dict(protocol_version=1, request_id='r1', operation='inspect_bundle', manifest_path='bundle/manifest.json')
        with patch('agent_tools.unreal_host.run',return_value={'state':'blocked'}) as native:
            self.assertEqual(ue.call_tool('inspect_bundle',ins),{'state':'blocked'})
            native.assert_called_once_with(ins,allowed_roots=(self.root,),allowed_game_root='/Game/Demo')

    def test_bad_host_configuration_is_not_enabled(self):
        for host, roots, write in [('unknown',[self.root],True),('unreal',[],False),('blender',[self.root],'yes')]:
            with self.assertRaises(ValueError): LocalTools(host,allowed_roots=roots,allow_write=write)
