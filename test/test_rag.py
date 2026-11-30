"""Retrieval and index atomicity tests; real-model acceptance is separate."""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO / 'integrations' / 'dsh' / 'legacy' / 'bridge'))
spec = importlib.util.spec_from_file_location('build_rag', REPO / 'scripts' / 'build-pawnshop-rag.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
from pawnshop_skill_mcp.rag import Rag, DIMENSION


def vec(i):
    return [1.0 if j==i else 0.0 for j in range(DIMENSION)]


def doc(kind, source_id, title, body, aliases=()):
    return kind, source_id, {'id': source_id, 'title': title, 'body': body, 'authority': 'not_live'}, list(aliases)


class MissingRag(unittest.TestCase):
    def test_missing_index_reports_unavailable_without_loading_encoder(self):
        with TemporaryDirectory() as tmp:
            def encode(_):
                self.fail('missing index must not initialize or download model')
            rag=Rag(Path(tmp)/'absent.sqlite',encoder=encode)
            self.assertEqual(rag.section('api:a'),[])
            self.assertEqual(rag.search('试纸',semantic_only=True),([],{'mode':'semantic','lexical':'skipped','vector':'index_missing'}))


@unittest.skipUnless(importlib.util.find_spec('numpy'), 'Install requirements-rag.txt to test vector and hybrid indexing')
class LocalRag(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.path=Path(directory.name)/'index.sqlite'
        self.docs=[doc('api_contract','api:collect_fountain','售水机取款','核对余额和现金',('收款',)),
                   doc('guide_pdf','pdf-v1.2:p45-1','按体积配平','保留档位裕量'),
                   doc('wiki','wiki:power','设备充电','电力费用')]
        builder.build(self.path,self.docs,lambda rows: (vec(i) for i in range(len(rows))))

    def test_vector_finds_paraphrase_without_shared_terms_or_lexical(self):
        rows,stat=Rag(self.path,encoder=lambda _:vec(0)).search('零钱仍搁在机器肚子',semantic_only=True)
        self.assertEqual(stat,{'mode':'semantic','lexical':'skipped','vector':'used'})
        self.assertEqual([(r['id'],r['matched_by']) for r in rows],[('api:collect_fountain',['vector'])])

    def test_hybrid_fuses_matches_and_section_never_embeds(self):
        called=[]
        rag=Rag(self.path,encoder=lambda query:called.append(query) or vec(0))
        rows,status=rag.search('售水机取款')
        self.assertEqual(status['mode'],'hybrid')
        self.assertEqual(rows[0]['matched_by'],['lexical','vector'])
        self.assertNotIn('matched_by',rag.section(rows[0]['id'])[0])
        self.assertEqual(len(called),1)
        self.assertEqual(rag.section(rows[0]['id'],'guide'),[])

    def test_failed_stdio_preload_keeps_exact_and_lexical_working(self):
        rag=Rag(self.path,encoder=lambda _:self.fail('must not initialize the broken optional backend'))
        with patch('pawnshop_skill_mcp.rag.import_module',side_effect=ImportError('missing optional NumPy')) as load:
            rag.prepare_stdio_runtime()
            load.assert_called_once_with('numpy')
        self.assertEqual(rag.section('api:collect_fountain')[0]['id'],'api:collect_fountain')
        rows,status=rag.search('售水机取款')
        self.assertEqual(status['mode'],'lexical')
        self.assertEqual(rows[0]['matched_by'],['lexical'])

    def test_scope_and_fts_fallback_without_local_encoder(self):
        def no_backend(_):
            raise RuntimeError('should not leak backend diagnostics')
        rag=Rag(self.path,encoder=no_backend)
        rows,status=rag.search('按体积配平',scope='guide')
        self.assertEqual([(r['id'],r['matched_by']) for r in rows],[('pdf-v1.2:p45-1',['lexical'])])
        self.assertEqual(status,{'mode':'lexical','lexical':'used','vector':'unavailable'})
        rows,status=rag.search('按体积配平',semantic_only=True)
        self.assertFalse(rows)
        self.assertEqual(status['vector'],'unavailable')

    def test_failed_rebuild_preserves_working_index_and_cache_refreshes_after_success(self):
        rag=Rag(self.path,encoder=lambda _:vec(0))
        self.assertEqual(rag.search('test',semantic_only=True)[0][0]['id'],'api:collect_fountain')
        before=self.path.read_bytes()
        with self.assertRaises(ValueError):
            builder.build(self.path,self.docs,lambda rows: iter([vec(1)]))
        self.assertEqual(self.path.read_bytes(),before)
        builder.build(self.path,self.docs[::-1],lambda rows: (vec(i) for i in range(len(rows))))
        self.assertEqual(rag.search('test',semantic_only=True)[0][0]['id'],'wiki:power')

    def test_builder_will_not_replace_other_sqlite_database(self):
        foreign=self.path.with_name('other.sqlite')
        with closing(sqlite3.connect(foreign)) as db, db:
            db.execute('CREATE TABLE not_a_rag (key TEXT)')
        before=foreign.read_bytes()
        with self.assertRaises(sqlite3.Error):
            builder.build(foreign,self.docs,lambda rows: iter([]))
        self.assertEqual(foreign.read_bytes(),before)


if __name__=='__main__':
    unittest.main()
