"""Versioned source index: Chinese lexical retrieval with local page/line provenance."""
import hashlib
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
import uuid

INDEX_SCHEMA = '1'
PARTS = re.compile(r'[\u3400-\u9fff]+|[a-z0-9]+(?:[._-][a-z0-9]+)*', re.I)
ATX = re.compile(r'^(#{1,6})\s+(.+?)\s*$')
SETEXT = re.compile(r'^\s*(?:={3,}|-{3,})\s*$')
IMAGE = re.compile(r'!\[([^\]]*)\]\([^\n)]*\)')
LINK = re.compile(r'\[([^\]]*)\]\([^\n)]*\)')
ALIASES = {
    '乔王尔德': '乔·王尔德', '红魔鬼': '酒厂 啤酒', '買斷': '买断 买店',
    '房契': '买断 买店', '办证': '营业许可证', '卖水': '水生产 净水 售水机',
    '保底现金': '房租 现金', '义体人': '改造体', '上下料': '进出料斗',
}

def lex(text):
    for part in PARTS.findall(unicodedata.normalize('NFKC', text).lower()):
        if ord(part[0]) > 127:
            if len(part) == 1:
                yield part
            else:
                yield from (part[i:i+2] for i in range(len(part)-1))
        else:
            yield part

def strip_markup(text):
    return LINK.sub(r'\1', IMAGE.sub(r'\1', text))

def local_page(root, rel):
    root = root.resolve()
    path = (root / rel).resolve()
    if not path.is_relative_to(root / 'markdown') or path.suffix.lower() != '.md':
        raise ValueError('Manifest contains a path outside markdown/')
    return path

def chunks(markdown, target=950):
    lines = markdown.splitlines()
    start = 0
    if lines and lines[0] == '---':
        start = lines.index('---', 1) + 1
    stack = []
    buf = []
    count = 0
    out = []
    def flush():
        nonlocal buf, count
        if buf:
            out.append((' / '.join(v for _, v in stack), buf[0][0], buf[-1][0],
                        '\n'.join(text for _, text in buf)))
        buf, count = [], 0
    i = start
    while i < len(lines):
        text = lines[i].strip()
        heading = ATX.match(text)
        setext = (not heading and text and i+1 < len(lines) and SETEXT.match(lines[i+1])
                  and not text.startswith(('|', '>', '- ', '* ')))
        if heading or setext:
            flush()
            level, label = ((len(heading[1]), heading[2]) if heading else
                            (1 if lines[i+1].lstrip().startswith('=') else 2, text))
            label = strip_markup(label).strip()
            if label in {'相关文章', '标签'}:
                break
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, label))
            i += 2 if setext else 1
            continue
        clean = strip_markup(text).strip()
        if clean and not re.fullmatch(r'[|:\- ]+', clean):
            if count >= target and not text.startswith('|'):
                flush()
            # Long tables are chunks too. Repeat the section title in the index, not fake source lines.
            if count >= 2 * target:
                flush()
            buf.append((i+1, clean))
            count += len(clean)
        i += 1
    flush()
    return out

def build(root: Path, dest: Path):
    root, dest = Path(root), Path(dest)
    if dest.resolve().is_relative_to(root.resolve()):
        raise ValueError('Put the writable index outside the source mirror')
    manifest_bytes = (root / 'manifest.json').read_bytes()
    manifest = json.loads(manifest_bytes.decode('utf-8-sig'))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f'.{dest.name}.{uuid.uuid4().hex}.tmp')
    stats = Counter()
    seen = set()
    try:
        with closing(sqlite3.connect(tmp)) as db, db:
            db.executescript('''
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE pages (slug TEXT PRIMARY KEY, title TEXT, section TEXT, path TEXT,
                source TEXT, modified TEXT, crawled TEXT, sha256 TEXT, body_indexed INTEGER);
            CREATE TABLE chunks (id TEXT UNIQUE, slug TEXT, heading TEXT, line_start INTEGER,
                line_end INTEGER, body TEXT);
            CREATE VIRTUAL TABLE idx USING fts5(title, heading, body, tokenize='unicode61');
            ''')
            for row in manifest['pages']:
                slug, path = row['slug'].rstrip('/'), row['markdown']
                if slug in seen:
                    raise ValueError(f'Duplicate slug: {slug}')
                seen.add(slug)
                content = local_page(root, path).read_bytes()
                kind = row['section']
                use = kind in {'wiki','guides'} and slug.split('/')[-1] not in {'wiki','guides','index'}
                crawled = manifest['generatedDate']
                db.execute('INSERT INTO pages VALUES(?,?,?,?,?,?,?,?,?)', (slug, row['title'], kind, path,
                           row['url'], row.get('modified',''), crawled, hashlib.sha256(content).hexdigest(), int(use)))
                stats['pages'] += 1
                if not use:
                    continue
                stats['articles'] += 1
                title = ' '.join(lex(row['title']+' '+row.get('description','')))
                for heading, lo, hi, body in chunks(content.decode('utf-8-sig')):
                    cid = f'{slug}:{lo}-{hi}'
                    rowid = db.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?)', (cid, slug, heading, lo, hi, body)).lastrowid
                    db.execute('INSERT INTO idx(rowid,title,heading,body) VALUES(?,?,?,?)',
                               (rowid, title, ' '.join(lex(heading)), ' '.join(lex(body))))
                    stats['chunks'] += 1
            db.executemany('INSERT INTO meta VALUES(?,?)', {
                'schema': INDEX_SCHEMA, 'source_manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(),
                'crawled': manifest['generatedDate'], 'stats': json.dumps(stats)}.items())
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(stats)

CONNECT = '''SELECT c.id,c.slug,p.title,c.heading,c.line_start,c.line_end,c.body,
       p.path,p.source,p.modified,p.crawled,p.sha256,p.section
       FROM chunks c JOIN pages p ON c.slug=p.slug'''

class Knowledge:
    def __init__(self, database: Path):
        self.database = Path(database)

    def connect(self):
        if not self.database.is_file():
            raise ValueError('Knowledge index missing; run pawnshop index first')
        db = sqlite3.connect(self.database.resolve().as_uri()+'?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        return db

    def search(self, query, limit=5):
        if not isinstance(query,str) or not 1 <= len(query.strip()) <= 300 or not 1 <= limit <= 10:
            raise ValueError('Query must contain 1–300 characters; limit must be 1–10')
        synonym = ' '.join(value for key,value in ALIASES.items() if key in query)
        tokens = list(dict.fromkeys(lex(query+' '+synonym)))[:85]
        if not tokens:
            return []
        match = ' OR '.join('"'+token+'"' for token in tokens)
        with closing(self.connect()) as db:
            rows = db.execute(CONNECT + ' JOIN idx ON idx.rowid=c.rowid WHERE idx MATCH ? '
                'ORDER BY bm25(idx,5.0,3.0,1.0),c.id LIMIT ?', (match, limit*10)).fetchall()
        seen = Counter()
        result = []
        for row in rows:
            if seen[row['slug']] >= 2:
                continue
            seen[row['slug']] += 1
            data = dict(row)
            data['body'] = data['body'][:1100]
            data['authority'] = 'community_wiki_not_live_state'
            result.append(data)
            if len(result) == limit:
                break
        return result

    def get(self, chunk_id):
        with closing(self.connect()) as db:
            row = db.execute(CONNECT+' WHERE c.id=?', (chunk_id,)).fetchone()
        if not row:
            return None
        return dict(row) | {'authority':'community_wiki_not_live_state'}

    def metadata(self):
        with closing(self.connect()) as db:
            return dict(db.execute('SELECT key,value FROM meta').fetchall())
