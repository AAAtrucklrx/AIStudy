"""A local textbook import must become an isolated, selectable registry entry."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from aiforstudy.core.registry import load_registry
from aiforstudy.core.workspace import Workspace
from aiforstudy.errors import AifsError
from aiforstudy.ui.server import ControlServer


def empty_server(root):
    (root / 'config').mkdir(parents=True)
    (root / 'config/books.json').write_text('{"workspace":".","books":{}}')
    return ControlServer(Workspace(root))


def payload(name='新教材.pdf', book_id='new-book', title='New textbook', data=b'%PDF-local-only'):
    return {'name': name, 'book_id': book_id, 'title': title,
            'content_base64': base64.b64encode(data).decode()}


def test_import_registers_source_and_is_immediately_selectable(tmp_path):
    server = empty_server(tmp_path)
    answer = server.api_import(payload())
    assert answer.get('book_id') == 'new-book'
    selected = server.api_books()['books']
    assert [(row['book_id'], row['title']) for row in selected] == [('new-book', 'New textbook')]
    context = load_registry(server.workspace).resolve('new-book')
    assert context.sources[0].path.read_bytes() == b'%PDF-local-only'
    assert context.sources[0].sha256 == answer['sha256']
    assert context.workspace == tmp_path
    assert not context.parse.exists()
    assert not context.runs_root.exists()
    saved = json.loads((tmp_path / 'config/books.json').read_text())['books']['new-book']
    assert saved['sources'][0]['path'] == answer['path']


def test_duplicate_book_id_leaves_original_registry_and_raw_file_unchanged(tmp_path):
    server = empty_server(tmp_path)
    first = server.api_import(payload())
    before = {str(path.relative_to(tmp_path)): path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()}
    with pytest.raises(AifsError):
        server.api_import(payload('different.pdf', title='Different', data=b'changed'))
    after = {str(path.relative_to(tmp_path)): path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()}
    assert after == before
    assert (tmp_path / first['path']).read_bytes() == b'%PDF-local-only'


def test_concurrent_imports_of_same_id_register_only_one_source(tmp_path):
    server = empty_server(tmp_path)
    def import_one(name):
        try:
            return server.api_import(payload(name))
        except AifsError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(import_one, ['one.pdf', 'two.pdf']))
    assert sum(result is not None for result in outcomes) == 1
    assert len(list((tmp_path / 'data/raw').iterdir())) == 1
    assert len(server.api_books()['books']) == 1


def test_filename_default_identity_is_safe_and_repeatable(tmp_path):
    server = empty_server(tmp_path)
    request = payload('新 教材.pdf')
    request.pop('book_id'); request.pop('title')
    answer = server.api_import(request)
    assert answer.get('book_id') == '新-教材'
    context = load_registry(server.workspace).resolve('新-教材')
    assert context.title == '新 教材'
    assert context.runs_root.is_relative_to(tmp_path)


def test_invalid_book_id_cannot_leave_an_imported_file(tmp_path):
    server = empty_server(tmp_path)
    with pytest.raises(AifsError):
        server.api_import(payload(book_id='../outside'))
    assert not (tmp_path / 'data/raw/新教材.pdf').exists()
    assert json.loads((tmp_path / 'config/books.json').read_text())['books'] == {}


def test_relative_source_path_is_bound_to_workspace_not_process_cwd(tmp_path, monkeypatch):
    server = empty_server(tmp_path / 'selected')
    (server.workspace.root / 'input.pdf').write_bytes(b'selected-material')
    other = tmp_path / 'old'; other.mkdir()
    (other / 'input.pdf').write_bytes(b'old-material')
    monkeypatch.chdir(other)
    request = payload(); request.pop('content_base64'); request['source_path'] = 'input.pdf'
    answer = server.api_import(request)
    assert (server.workspace.root / answer['path']).read_bytes() == b'selected-material'
