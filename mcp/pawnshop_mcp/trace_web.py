"""Loopback-only trace viewer; no bridge client and no action routes."""
import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from .settings import Settings
from .trace_store import TraceStore

ASSETS = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'), '/style.css': ('style.css', 'text/css')}
ID = re.compile(r'[a-f0-9]{24}')
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"


class TraceHandler(BaseHTTPRequestHandler):
    server_version = 'PawnshopTrace'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        pass

    def send_data(self, status, data, content_type='application/json', etag=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', CSP)
        if etag:
            self.send_header('ETag', etag)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def problem(self, code, reason):
        self.send_data(code, json.dumps({'error': reason}).encode('utf-8'))

    def do_GET(self):
        host = self.headers.get_all('Host') or []
        port = self.server.server_port
        if len(host) != 1 or host[0].lower() not in (f'127.0.0.1:{port}', f'localhost:{port}'):
            return self.problem(403, 'loopback_host_required')
        try:
            url = urlsplit(self.path)
            query = parse_qs(url.query, strict_parsing=True, max_num_fields=2)
        except ValueError:
            return self.problem(400, 'invalid_url')
        if url.scheme or url.netloc or url.fragment:
            return self.problem(400, 'relative_request_path_required')
        if url.path in ASSETS and not query:
            filename, content_type = ASSETS[url.path]
            return self.send_data(200, self.server.assets[filename], content_type)
        if url.path == '/api/runs' and not query:
            value = {'runs': self.server.store.runs()}
        elif url.path in ('/api/timeline', '/api/event'):
            expected = {'run', 'id'} if url.path == '/api/event' else {'run'}
            if set(query) != expected or any(len(v) != 1 or not ID.fullmatch(v[0]) for v in query.values()):
                return self.problem(400, 'invalid_opaque_identifier')
            ident = query['run'][0]
            value = self.server.store.detail(ident, query['id'][0]) if 'id' in query else self.server.store.timeline(ident)
            if value is None:
                return self.problem(404, 'not_found')
        else:
            return self.problem(404, 'not_found')
        payload = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        etag = '"' + sha256(payload).hexdigest() + '"'
        if self.headers.get('If-None-Match') == etag:
            return self.send_data(304, b'', etag=etag)
        return self.send_data(200, payload, etag=etag)

    def _deny_write(self):
        self.problem(405, 'read_only')

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _deny_write


class TraceServer(ThreadingHTTPServer):
    def __init__(self, root, port=8765):
        self.store = TraceStore(root)
        ui = files('pawnshop_mcp').joinpath('trace_ui')
        self.assets = {filename: ui.joinpath(filename).read_bytes() for filename, _ in ASSETS.values()}
        super().__init__(('127.0.0.1', port), TraceHandler)


def main():
    parser = argparse.ArgumentParser(description='Read-only local water merchant and MCP trace dashboard')
    parser.add_argument('--config', type=Path, help='Project config; default uses PAWNSHOP_CONFIG or config.json')
    parser.add_argument('--root', type=Path, help='Audit directory to read; default is the directory of the Wiki index')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    root = args.root if args.root is not None else Settings.load(args.config).index.parent
    if not root.is_dir():
        parser.error('audit root must already exist')
    if not 0 <= args.port <= 65535:
        parser.error('port must be in 0..65535')
    try:
        server = TraceServer(root, args.port)
    except OSError as error:
        parser.error(f'cannot start loopback dashboard: {error}')
    print(f'Trace dashboard: http://127.0.0.1:{server.server_port}/', flush=True)
    print(f'Read-only audit root: {server.store.root}', flush=True)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
