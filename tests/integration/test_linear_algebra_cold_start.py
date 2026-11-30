"""Regressions exposed by the real linear-algebra cold run."""
import json
import subprocess
import sys
from pathlib import Path
import pytest


def test_sandbox_probe_reports_unavailable_when_host_denies_spawn(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from aiforstudy.providers import capabilities as cap
    from aiforstudy.blocks.visual import worker
    from aiforstudy.core.workspace import Workspace
    monkeypatch.setattr(cap, 'resolve_worker_dir', lambda *a: tmp_path)
    monkeypatch.setattr(cap, 'resolve_manim_interpreter', lambda *a: sys.executable)
    monkeypatch.setattr(worker, 'select_isolation', lambda *a: SimpleNamespace(available=True, backend='bwrap'))
    def denied(**kwargs):
        raise PermissionError('host denied worker spawn')
    monkeypatch.setattr(worker, 'probe_isolation', denied)
    result = cap._probe_sandbox('worker', {}, Workspace(root=tmp_path))
    assert result.available is False
    assert 'PermissionError' in result.detail


@pytest.mark.parametrize('missing', [None, 'toc_ref', 'display_anchor', 'source_span', 'overlap'])
def test_same_title_with_independent_source_identities_is_not_merged_or_blocked(missing):
    from dataclasses import replace
    from aiforstudy.core.identity import UnitRef, detect_ambiguities
    a = UnitRef(unit_key='CH01-S01', chapter_key='CH01', content_sha256='a',
                teaching_role='section', title='向量的线性运算', toc_ref='T-0002',
                display_anchor='1.1', source_span=(5, 6))
    b = replace(a, unit_key='CH01-S01-SS02', content_sha256='b', toc_ref='T-0004',
                display_anchor='1.1.2', source_span=(11, 15))
    if missing == 'overlap':
        b = replace(b, source_span=(6, 15))
    elif missing:
        b = replace(b, **{missing: None if missing == 'source_span' else ''})
    findings = detect_ambiguities((a, b))
    assert any(f.kind == 'duplicate-title' for f in findings) == (missing is not None)


def test_authority_line_search_recovers_section_sign_without_relaxing_fuzzy_threshold():
    from blocks.parse.toc.align import _search_line
    assert _search_line(['上一节正文。', '§3.2 行列式的性质', '正文。'],
                        '3.2 行列式的性质', 1, 4) == (1.0, 2, '§3.2 行列式的性质')


@pytest.mark.parametrize('earlier', ['5.6 子空间运算', '子空间运算'])
def test_line_search_prefers_correct_number_over_earlier_same_title(earlier):
    from blocks.parse.toc.align import _search_line
    assert _search_line([earlier, '上一节的尾段。', '§5.7 子空间运算'],
                        '5.7 子空间运算', 1, 4) == (1.0, 3, '§5.7 子空间运算')


def test_anchor_export_keeps_authoritative_title_repeated_as_running_header(tmp_path):
    source = tmp_path / 'document.md'
    source.write_text('\n'.join([
        '[第 1 页]', '第五章 线性空间', '章导言。',
        '§5.7 子空间运算*', '本节讨论子空间运算。',
        '[第 2 页]', '§5.7 子空间运算*',
        '§5.7.1 子空间的交*', '两个子空间的交仍是子空间。',
        '[第 3 页]', '§5.7 子空间运算*', '证明的后续部分。',
    ]))
    decisions = tmp_path / 'toc.decisions.json'
    decisions.write_text(json.dumps({'decisions': [
        {'line': 2, 'level': 1, 'number': '第五章', 'title': '线性空间'},
        {'line': 4, 'level': 2, 'number': '5.7', 'title': '子空间运算*'},
        {'line': 8, 'level': 3, 'number': '5.7.1', 'title': '子空间的交*'},
    ]}))
    subprocess.run([sys.executable, '-m', 'blocks.parse.structure.cli', 'structure',
                    str(source), '--out', str(tmp_path), '--authority', str(decisions)],
                   cwd=Path(__file__).resolve().parents[2], check=True, capture_output=True)
    result = (tmp_path / 'structured.anchor3.md').read_text()
    assert '## §5.7 子空间运算*' in result
    assert '### 5.7.1 子空间的交*' in result
    assert result.index('## §5.7 ') < result.index('### 5.7.1 ')
