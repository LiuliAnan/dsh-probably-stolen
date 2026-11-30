"""Read-only hybrid retrieval over versioned local documents; no game access."""
from collections import Counter
from contextlib import closing
from functools import lru_cache
from importlib import import_module
import json
import math
from pathlib import Path
import re
import sqlite3
import unicodedata

def runtime_paths(settings, index=None, model_cache=None):
    """Runtime data is local operator configuration, never a wheel asset."""
    home = settings.index.parent
    return ((index or settings.rag_index or home / 'rag' / 'index.sqlite').resolve(),
            (model_cache or settings.rag_model_cache or home / 'rag-model').resolve())


SCHEMA = 'pawnshop-rag-1'
MODEL = 'BAAI/bge-small-zh-v1.5'
MODEL_REPO = 'Qdrant/bge-small-zh-v1.5'
MODEL_REVISION = '46fbe35fd4374a00fee7de77dfddaeb6dd6a2c59'
MODEL_FILES = ('model_optimized.onnx', 'config.json', 'tokenizer.json', 'tokenizer_config.json', 'special_tokens_map.json')
DIMENSION = 512
QUERY_PREFIX = '为这个句子生成表示以用于检索相关文章：'
MIN_VECTOR_SCORE = .36
FAMILIES = {'all': (), 'guide': ('guide_card', 'guide_pdf'), 'api': ('api_contract', 'api_manual'),
            'wiki': ('wiki',), 'rules': ('rule',), 'prices': ('price',)}
TERMS = re.compile(r'[\u3400-\u9fff]+|[a-z0-9]+(?:[._-][a-z0-9]+)*', re.I)


def tokens(text):
    for word in TERMS.findall(unicodedata.normalize('NFKC', text).lower()):
        if len(word) > 1 and '\u3400' <= word[0] <= '\u9fff':
            yield from (word[i:i+2] for i in range(len(word)-1))
        else:
            yield word


def connect(path):
    db = sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    return db


@lru_cache(maxsize=2)
def local_encoder(model_cache):
    """No online resolution or download during MCP use; use the build's pinned local files."""
    from fastembed import TextEmbedding
    snapshot = Path(model_cache) / ('models--'+MODEL_REPO.replace('/', '--')) / 'snapshots' / MODEL_REVISION
    if not all((snapshot / file).is_file() for file in MODEL_FILES):
        raise FileNotFoundError('local_embedding_snapshot_missing')
    return TextEmbedding(MODEL, threads=4, local_files_only=True, specific_model_path=str(snapshot.resolve()))


def query_vector(query, model_cache):
    return next(iter(local_encoder(model_cache).embed([QUERY_PREFIX+query], batch_size=1)))


def normalized(vector):
    import numpy as np
    a = np.asarray(vector, dtype='<f4')
    if a.shape != (DIMENSION,) or not np.isfinite(a).all():
        raise ValueError('invalid_embedding')
    norm = np.linalg.norm(a)
    if not math.isfinite(norm) or norm <= 0:
        raise ValueError('invalid_embedding_norm')
    return a / norm


class Rag:
    def __init__(self, path, model_cache=None, encoder=None):
        self.path = Path(path)
        cache = Path(model_cache) if model_cache is not None else self.path.parent / 'rag-model'
        self.encoder = encoder or (lambda q: query_vector(q, cache))
        self.vector_cache = None
        self.numpy_unavailable = False

    def prepare_stdio_runtime(self):
        # On Windows the first NumPy extension import can stall while the MCP
        # stdio reader thread is blocking. Load only the runtime before opening
        # stdio. Keep the larger model and index matrix lazy and optional.
        if self.path.is_file():
            try:
                import_module('numpy')
            except Exception:  # Broken optional numeric runtime must not block MCP startup.
                self.numpy_unavailable = True

    @staticmethod
    def metadata(db):
        meta = dict(db.execute('SELECT key,value FROM meta'))
        if meta.get('schema') != SCHEMA or not meta.get('id'):
            raise ValueError('incompatible_index')
        return meta

    def section(self, source_id, scope='all'):
        if not self.path.is_file():
            return []
        try:
            with closing(connect(self.path)) as db:
                self.metadata(db)
                row = db.execute('SELECT family,payload FROM documents WHERE id=?', (source_id,)).fetchone()
                if row and (not FAMILIES[scope] or row['family'] in FAMILIES[scope]):
                    return [json.loads(row['payload'])]
        except (OSError, ValueError, sqlite3.Error):
            pass
        return []

    @staticmethod
    def lexical(db, query, allowed):
        terms = list(dict.fromkeys(tokens(query)))[:100]
        if not terms:
            return []
        match = ' OR '.join('"'+term+'"' for term in terms)
        family = ' AND d.family IN ('+','.join('?' for _ in allowed)+')' if allowed else ''
        sql = ('SELECT d.rowid FROM search JOIN documents AS d ON search.rowid=d.rowid '
               'WHERE search MATCH ?'+family+' ORDER BY bm25(search,4.0,3.0,1.0),d.rowid LIMIT 25')
        return [row[0] for row in db.execute(sql, (match, *allowed))]

    def vector(self, db, meta, query, allowed):
        if self.numpy_unavailable:
            raise ImportError('numpy_unavailable_at_startup')
        import numpy as np
        if (meta.get('model'), meta.get('revision'), meta.get('dimension')) != (MODEL, MODEL_REVISION, str(DIMENSION)):
            raise ValueError('incompatible_embeddings')
        cache = self.vector_cache
        if cache is None or cache[0] != meta['id']:
            rows = list(db.execute('SELECT rowid,family,embedding FROM documents WHERE embedding IS NOT NULL ORDER BY rowid'))
            if not rows:
                raise ValueError('no_embeddings')
            matrix = np.stack([np.frombuffer(row['embedding'], dtype='<f4', count=DIMENSION) for row in rows])
            if not np.isfinite(matrix).all():
                raise ValueError('invalid_index_vectors')
            cache = meta['id'], [(row['rowid'], row['family']) for row in rows], matrix
            self.vector_cache = cache
        _, items, matrix = cache
        q = normalized(self.encoder(query))
        scores = matrix @ q
        result = [(items[i][0], float(scores[i])) for i in np.argsort(-scores, kind='stable')
                  if scores[i] >= MIN_VECTOR_SCORE and (not allowed or items[i][1] in allowed)]
        return result[:25]

    def search(self, query, *, scope='all', semantic_only=False, limit=4):
        status = {'mode': 'semantic' if semantic_only else 'hybrid', 'lexical': 'skipped', 'vector': 'index_missing'}
        if not self.path.is_file():
            return [], status
        allowed = FAMILIES[scope]
        try:
            with closing(connect(self.path)) as db:
                meta = self.metadata(db)
                words = [] if semantic_only else self.lexical(db, query, allowed)
                status['lexical'] = 'skipped' if semantic_only else 'used'
                try:
                    vectors = self.vector(db, meta, query, allowed)
                    status['vector'] = 'used'
                except Exception:  # ONNX/tokenizer backend failure must not take down full-text lookup.
                    status['vector'] = 'unavailable'
                    vectors = []
                if not semantic_only and status['vector'] != 'used':
                    status['mode'] = 'lexical'
                vr = {rowid: i for i, (rowid, _) in enumerate(vectors, 1)}
                lr = {rowid: i for i, rowid in enumerate(words, 1)}
                allids = vr.keys() | lr.keys()
                # Reciprocal-rank fusion: preserve term matches without treating scores on different scales as equal.
                rank = lambda i: (1/(32+lr[i]) if i in lr else 0) + (1.15/(18+vr[i]) if i in vr else 0)
                groups, sources = Counter(), []
                for i in sorted(allids, key=lambda x: (-rank(x), min(lr.get(x, 999), vr.get(x, 999)), x)):
                    row = db.execute('SELECT family,group_id,payload FROM documents WHERE rowid=?', (i,)).fetchone()
                    if groups[row['group_id']] >= 2:
                        continue
                    groups[row['group_id']] += 1
                    public = json.loads(row['payload'])
                    public['matched_by'] = (['lexical'] if i in lr else []) + (['vector'] if i in vr else [])
                    sources.append(public)
                    if len(sources) >= limit:
                        break
                return sources, status
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return [], status | {'mode': 'unavailable', 'lexical': 'unavailable', 'vector': 'unavailable'}
