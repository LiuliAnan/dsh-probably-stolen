from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from pawnshop_mcp.knowledge import Knowledge
from pawnshop_mcp.route_knowledge import WATER_EVIDENCE, route_knowledge


class RouteKnowledgeTests(unittest.TestCase):
    def test_missing_sqlite_reports_unavailable_not_live_guidance(self):
        with tempfile.TemporaryDirectory() as temp:
            result=route_knowledge(Knowledge(Path(temp)/'missing.sqlite'),['WATER-01'])
        self.assertEqual(result['status'],'unavailable')
        self.assertFalse(result['excerpts'])

    def test_curated_sections_validate_identifier_and_content_at_read_time(self):
        index=Mock()
        chunk_id,marked=WATER_EVIDENCE['WATER-04'][0]
        index.get.return_value={'id':chunk_id,'body':'sample '+marked,'source':'offline_wiki','sha256':'f'*64}
        ok=route_knowledge(index,['WATER-04'])
        self.assertEqual(ok['status'],'retrieved')
        self.assertEqual(ok['excerpts'][0]['card_id'],'WATER-04')
        index.get.assert_called_once_with(chunk_id)
        valid=index.get.return_value
        for change in ({'body':'unrelated text'}, {'id':'wrong-section'}, {'source':None}, {'sha256':'invalid'}):
            with self.subTest(change=change):
                index.get.return_value=valid | change
                partial=route_knowledge(index,['WATER-04'])
                self.assertEqual(partial['status'],'partial')
                self.assertFalse(partial['excerpts'])
