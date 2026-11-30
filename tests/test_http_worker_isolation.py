"""HTTP children keep the package chosen by their already-imported parent."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading

import pytest

from aiforstudy.providers.http_exchange import exchange
from aiforstudy.providers.transport import RealTransport


@contextmanager
def endpoint():
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            body = json.dumps({'choices': [{'message': {'content': 'selected-worker'}}],
                               'usage': {'total_tokens': 1}}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            body = b'selected-exchange'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


@pytest.mark.parametrize('old_location', ['cwd', 'pythonpath'])
def test_model_http_worker_uses_parents_package_from_foreign_launch_directory(tmp_path, monkeypatch, old_location):
    old = tmp_path / 'old-copy'
    package = old / 'aiforstudy/providers'
    package.mkdir(parents=True)
    (package.parent / '__init__.py').touch()
    (package / '__init__.py').touch()
    (package / 'http_worker.py').write_text(
        'import json; print(json.dumps({"text":"old-copy", "usage":{}}))')
    current = tmp_path / 'outside'
    current.mkdir()
    monkeypatch.chdir(old if old_location == 'cwd' else current)
    monkeypatch.setenv('PYTHONPATH', str(old) if old_location == 'pythonpath' else
                       str(Path(__file__).resolve().parents[1] / 'src'))
    with endpoint() as (url, seen):
        wire = RealTransport(model='offline', api_key='offline-placeholder', base_url=url)
        result = wire(model='offline', effort='low', messages=[], images=[], max_tokens=8, timeout=5)
    assert result == ('selected-worker', {'total_tokens': 1})
    assert len(seen) == 1


def test_mineru_http_worker_ignores_inherited_module_search_path(tmp_path, monkeypatch):
    old = tmp_path / 'old-copy/http'
    old.mkdir(parents=True)
    (old / '__init__.py').write_text('raise RuntimeError("IMPORTED_OLD_HTTP_MODULE")')
    monkeypatch.setenv('PYTHONPATH', str(old.parent))
    with endpoint() as (url, _):
        assert exchange(url, timeout=5) == (200, b'selected-exchange')
