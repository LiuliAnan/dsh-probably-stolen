"""Build the pawnshop SQLite FTS + vector index from explicit local reference inputs."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
from pawnshop_skill_mcp.field_knowledge import pack, public
from pawnshop_skill_mcp.item_prices import catalog, lookup_price, ALIASES
from pawnshop_skill_mcp.native_reference import contracts, lookup_native, REFERENCE
from pawnshop_skill_mcp.rag import (DIMENSION, MODEL, MODEL_FILES, MODEL_REPO, MODEL_REVISION,
                 Rag, SCHEMA, connect, local_encoder, normalized, tokens)

DEFAULT_INDEX = REPO / '.local' / 'rag' / 'index.sqlite'
DEFAULT_MODEL_CACHE = REPO / '.local' / 'rag-model'

PDF_SECTIONS = ((5, 8, '开局物资、水质档位、颜色与成分'), (9, 12, '卖家、收购鉴伪、水管与供货'),
                (13, 17, '水分收集器、储水容器与空瓶'), (18, 21, '滤水器、净水药片、紫外线与海德拉'),
                (22, 32, '台式净水器、批量、模组和处理路线'), (33, 36, '供水事件、展示、自然顾客与预算'),
                (37, 42, '原版特殊回头客、声望与需求'), (43, 44, '自动售水机、独立供电与余额'),
                (45, 46, '配平、规格、抹零与成长流程'))
API_NAMES = ('API.zh-CN.md', 'api/TRADING-API.zh-CN.md', 'api/TOOLS-API.zh-CN.md',
             'api/NETWORK-API.zh-CN.md', 'api/PRODUCTION-API.zh-CN.md', 'api/AUTOMATION-API.zh-CN.md',
             'api/AFTERHOURS-API.zh-CN.md', 'api/START-STORAGE-API.zh-CN.md', 'api/S4C-API.zh-CN.md',
             'api/S6-SPECIAL-API.zh-CN.md', 'api/TASKS-KNOWLEDGE-API.zh-CN.md')
NOISE = re.compile(r'^(?:(?:bi?li?){1,4}[\w尘仙]*|(?:尘仙的小酒窝|转载请注明出处|转载注明出处)*)$', re.I)
DEV = re.compile(r'(developer\.|\bF[89]\b|开发(?:模式|准备|样本|专用)|调试控制台|生成测试顾客)', re.I)


def fragments(text, size=420):
    """Break long observations without relying on a tokenizer or losing end-of-section text."""
    text = text.strip()
    while len(text) > size:
        cut = max((text.rfind(ch, size//2, size) for ch in '\n。！？；'), default=-1)
        cut = cut+1 if cut >= 0 else size
        if text[:cut].strip():
            yield text[:cut].strip()
        text = text[cut:].strip()
    if text:
        yield text


def compact(value):
    for field in ('body', 'excerpt', 'conditions', 'steps', 'verification'):
        v = value.get(field)
        if isinstance(v, str):
            yield v
        elif isinstance(v, list):
            yield from v


def render(value):
    return '\n'.join(compact(value))


def static_docs():
    price_index, = lookup_price('section', 'price:index', 'prices')
    yield 'price', price_index['id'], price_index, ['查价', '物品图鉴', '价目表']
    for row in catalog()[0].values():
        aliases = [alias for alias, zh in ALIASES.items() if zh == row['name']]
        yield 'price', row['id'], row, aliases
    data = pack()
    terms = json.loads((REPO / 'pawnshop_skill_mcp' / 'reference' / 'rag-terms.json').read_text(encoding='utf-8'))
    for row in (*data['cards'], *data['sources']):
        family = 'rule' if row['kind'] == 'rule' else 'guide_card' if row['id'].startswith('guide-v1.2:') else (
            'api_contract' if row['id'].startswith('api:') else 'wiki' if row['id'].startswith('wiki:') else 'history')
        yield family, row['id'], public(row), row.get('aliases', []) + terms.get(row['id'], [])
    for key in (*REFERENCE, *('api:'+kind for kind in contracts())):
        row, = lookup_native('section', key)
        extra = terms.get(key, [])
        aliases = [key.removeprefix('api:'), row.get('bridge_operation', '')] + extra
        if extra:
            row['title'] += ' · ' + extra[0]
        yield 'api_contract', key, row | {'authority': 'skill_contract_not_current_option'}, aliases


def pdf_docs(path, extractor):
    run = subprocess.run([extractor, '-enc', 'UTF-8', str(path), '-'], capture_output=True, timeout=90, check=True)
    pages = run.stdout.decode('utf-8').rstrip('\f\r\n').split('\f')
    if len(pages) != 46 or not re.search(r'V1\.2', pages[0]) or 'Rev116' not in pages[0]:
        raise ValueError('expected the 46-page V1.2 / Rev116 guide; use curated anchors for other revisions')
    for n, text in enumerate(pages, 1):
        if n < 5:  # The matching curated index covers the contents and avoids TOC hits outranking passages.
            continue
        heading = next(title for a, b, title in PDF_SECTIONS if a <= n <= b)
        lines = [re.sub(r' {2,}', ' ', s.strip()) for s in text.splitlines()]
        clean = '\n'.join(s for s in lines if len(s) >= 2 and not NOISE.fullmatch(s))
        parts = list(fragments(clean))
        if not parts:
            raise ValueError(f'no text extracted for PDF page {n}')
        for i, part in enumerate(parts, 1):
            yield 'guide_pdf', f'pdf-v1.2:p{n}', {
                'id': f'pdf-v1.2:p{n:02d}-{i}', 'title': f'V1.2 第 {n} 页 · {heading}',
                'kind': 'guide_passage', 'source': 'guide-v1.2-pdf', 'authority': 'guide_rev116_not_current_observation',
                'page_start': n, 'page_end': n, 'body': part, 'references': ['guide-v1.2:index'],
            }, []


def manual_docs(root):
    from pawnshop_mcp.knowledge import chunks
    for rel in API_NAMES:
        path = root / rel
        if not path.is_file():
            raise ValueError(f'API docs are incomplete: missing {rel}')
        lines, in_block = [], False
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if line.lstrip().startswith(('```', '~~~')):
                in_block = not in_block
                lines.append('')
            else:
                lines.append('' if in_block or DEV.search(line) else line)
        for heading, start, end, body in chunks('\n'.join(lines), target=405):
            for i, part in enumerate(fragments(body), 1):
                yield 'api_manual', f'{rel}:{start}', {
                    'id': f'apibridge:{path.stem}:{start}-{end}:{i}', 'title': f'APIbridge · {heading or path.stem}',
                    'kind': 'api_manual', 'source': 'apibridge-docs', 'path': rel,
                    'authority': 'upstream_api_reference_not_skill_permission', 'line_start': start,
                    'line_end': end, 'body': part, 'references': ['api:scope'],
                }, []


def wiki_docs(path):
    with closing(connect(path)) as db:
        data = list(db.execute('SELECT c.id,c.slug,p.title,c.heading,c.line_start,c.line_end,c.body,p.path '
                               'FROM chunks c JOIN pages p ON c.slug=p.slug ORDER BY c.rowid'))
    for r in data:
        parts = list(fragments(r['body']))
        for i, body in enumerate(parts, 1):
            yield 'wiki', r['slug'], {
                'id': r['id'] if len(parts) == 1 else f"{r['id']}/p{i}",
                'title': ' · '.join(filter(None, (r['title'], r['heading']))), 'kind': 'wiki_passage', 'source': 'offline-wiki',
                'authority': 'community_wiki_not_live_state', 'body': body,
                'line_start': r['line_start'], 'line_end': r['line_end'], 'path': r['path'],
            }, []


def build(path, docs, embed, provenance=None, progress=None):
    """Replace only this schema and only after a complete index has been closed."""
    path = Path(path).resolve()
    if path.is_file():
        with closing(connect(path)) as existing:
            Rag.metadata(existing)
    docs = list(docs)
    if not docs or len({doc[2]['id'] for doc in docs}) != len(docs):
        raise ValueError('empty corpus or duplicated source id')
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{uuid4().hex}.tmp')
    stats = dict(Counter(f for f, _, _, _ in docs))
    meta = {'schema': SCHEMA, 'id': uuid4().hex, 'model': MODEL, 'revision': MODEL_REVISION,
            'dimension': str(DIMENSION), 'counts': json.dumps(stats), **(provenance or {})}
    try:
        with closing(sqlite3.connect(tmp)) as db, db:
            db.executescript('''
                CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE documents(id TEXT NOT NULL UNIQUE,family TEXT NOT NULL,group_id TEXT NOT NULL,payload TEXT NOT NULL,embedding BLOB NOT NULL);
                CREATE VIRTUAL TABLE search USING fts5(title,aliases,body,tokenize='unicode61');
            ''')
            embed_inputs = [f"{doc['title']}。{(' '.join(aliases)+'。') if aliases else ''}{render(doc)}"[:475]
                            for _, _, doc, aliases in docs]
            for n, ((family, group, doc, aliases), vector) in enumerate(zip(docs, embed(embed_inputs), strict=True), 1):
                rid = db.execute('INSERT INTO documents VALUES(?,?,?,?,?)',
                                 (doc['id'], family, group, json.dumps(doc, ensure_ascii=False), normalized(vector).tobytes())).lastrowid
                db.execute('INSERT INTO search(rowid,title,aliases,body) VALUES(?,?,?,?)',
                           (rid, ' '.join(tokens(doc['title'])), ' '.join(tokens(' '.join(aliases+[doc['id']]))),
                            ' '.join(tokens(render(doc)))))
                if progress and n % 256 == 0:
                    progress(n, len(docs))
            db.executemany('INSERT INTO meta VALUES(?,?)', meta.items())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return stats


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('pdf', 'api-docs', 'config'):
        p.add_argument('--'+arg, required=True, type=Path)
    p.add_argument('--index', type=Path, default=DEFAULT_INDEX)
    p.add_argument('--model-cache', type=Path, default=DEFAULT_MODEL_CACHE)
    p.add_argument('--pdftotext', default='pdftotext')
    args = p.parse_args()
    from pawnshop_mcp.settings import Settings
    from huggingface_hub import snapshot_download
    paths = Settings.load(args.config.resolve())
    if args.index.resolve() in (args.pdf.resolve(), paths.index.resolve(), args.config.resolve()):
        p.error('RAG index must not be one of its input files')
    exe = shutil.which(args.pdftotext)
    if not exe:
        p.error('pdftotext is required to read the V1.2 PDF')
    model_cache = args.model_cache.resolve()
    def docs():
        yield from static_docs()
        yield from pdf_docs(args.pdf.resolve(), exe)
        yield from manual_docs(args.api_docs.resolve())
        yield from wiki_docs(paths.index)
    corpus = list(docs())
    print(f'Collected {len(corpus)} sections; encoding on the local CPU.', flush=True)
    snapshot = model_cache / ('models--'+MODEL_REPO.replace('/', '--')) / 'snapshots' / MODEL_REVISION
    if not all((snapshot / file).is_file() for file in MODEL_FILES):
        snapshot_download(MODEL_REPO, revision=MODEL_REVISION, cache_dir=model_cache, allow_patterns=list(MODEL_FILES))
    encoder = local_encoder(model_cache)
    wiki_meta = dict(_read_wiki_meta(paths.index))
    stats = build(args.index, corpus, lambda rows: encoder.embed(rows, batch_size=12),
                  {'pdf_sha256': hashlib.sha256(args.pdf.read_bytes()).hexdigest(),
                   'wiki_source_manifest_sha256': wiki_meta.get('source_manifest_sha256', '')},
                  progress=lambda n, total: print(f'{n}/{total} embedded', flush=True))
    print(json.dumps({'index': str(args.index.resolve()), 'model': MODEL, 'dimension': DIMENSION, 'sections': stats}, ensure_ascii=False))


def _read_wiki_meta(path):
    with closing(connect(path)) as db:
        return db.execute('SELECT key,value FROM meta').fetchall()


if __name__ == '__main__':
    main()
