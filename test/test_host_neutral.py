import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pawnshop_mcp.settings import Settings
from pawnshop_skill_mcp.rag import runtime_paths

REPO = Path(__file__).resolve().parents[1]


class HostNeutral(unittest.TestCase):
    def test_skill_has_only_public_metadata_and_raw_tool_names(self):
        content = (REPO/'skills'/'pawnshop'/'SKILL.md').read_text(encoding='utf-8')
        front, body = content[4:].split('\n---\n', 1)
        self.assertEqual({line.split(':', 1)[0] for line in front.splitlines()}, {'name', 'description'})
        self.assertNotRegex(body.lower(), r'\bdsh\b|4router|deepseek|mcp__')
        for tool in ('lookup', 'observe', 'act'):
            self.assertIn(f'`{tool}`', body)

    def test_config_resolves_retrieval_locations_from_its_own_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'operator.json'
            path.write_text(json.dumps({'index':'data/wiki.sqlite'}), encoding='utf-8')
            self.assertEqual(runtime_paths(Settings.load(path)),
                             (path.parent/'data/rag/index.sqlite', path.parent/'data/rag-model'))
            path.write_text(json.dumps({'index':'data/wiki.sqlite','rag_index':'other/rag.sqlite',
                                        'rag_model_cache':'other/models'}), encoding='utf-8')
            settings = Settings.load(path)
            self.assertEqual(runtime_paths(settings), (path.parent/'other/rag.sqlite',path.parent/'other/models'))
            self.assertEqual(runtime_paths(settings, path.parent/'override.sqlite')[0], path.parent/'override.sqlite')

    def test_installed_core_import_has_no_legacy_executor_or_host_adapter(self):
        code = '''
import importlib.util, sys
from pawnshop_skill_mcp.skill_mcp import make_server
assert not any(name in sys.modules for name in ('shopkeeper', 'model_actions', 'keeper_route',
    'pawnshop_mcp.water_route', 'pawnshop_mcp.autoplay', 'pawnshop_mcp.server'))
assert importlib.util.find_spec('model_actions') is None
assert importlib.util.find_spec('shopkeeper') is None
'''
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, '-I', '-X', 'utf8', '-c', code], cwd=folder,
                                    capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
