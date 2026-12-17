"""Project run events and persisted review findings for the local workbench."""
from __future__ import annotations

from typing import Any, Iterable


STAGE_LABELS = {
    'parse': '教材解析',
    'prepare': '目录与原文准备',
    'lesson': '正文生成与审核',
    'media': '媒体制作与审核',
    'interaction': '交互生成与校验',
    'chapter_summary': '本章实战小结',
    'build': '阅读器构建与验收',
}

#: 媒体阶段的中文名（界面分组标题）。
MEDIA_PHASES = {"planning": "媒体规划", "draft": "媒体 draft",
                "check": "媒体检查", "final": "媒体 final"}


def stage_label(stage: str) -> str:
    """阶段的中文标签；未知阶段**原样回显**，不编一个像样的名字。"""
    name = str(stage or "")
    return STAGE_LABELS.get(name, name or "（未知阶段）")


def media_phase(stage: str, data: dict | None = None, message: str = "") -> str:
    """Use the current media event's own phase when supplied."""
    if stage != 'media':
        return ''
    phase = (data or {}).get('media_phase')
    return phase if phase in MEDIA_PHASES else ''


def build_timeline(events: Iterable[Any]) -> list[dict]:
    """把事件流摊平成界面要用的时间线（label／media_phase／具体说明）。

    `events` 是 `pipeline.events.Event` 或它们的 `as_dict()`；两种都收。
    返回的行**保留原始字段**（`kind`/`stage`/`seq`/`message`），只在上面加
    `label` 与 `media_phase` —— 界面要能点回原始事件去核对。
    """
    rows: list[dict] = []
    for event in events:
        payload = event.as_dict() if hasattr(event, "as_dict") else dict(event or {})
        data = payload.get("data") or {}
        phase = media_phase(payload.get("stage"), data, payload.get("message"))
        rows.append({
            "seq": payload.get("seq"),
            "at": payload.get("at"),
            "kind": payload.get("kind") or "",
            "stage": payload.get("stage") or "",
            "node_id": payload.get("node_id") or "",
            "scope_key": payload.get("scope_key") or "",
            "message": payload.get("message") or "",
            "label": stage_label(payload.get("stage")),
            "media_phase": phase,
            "media_label": MEDIA_PHASES.get(phase, ""),
        })
    return rows


def collect_failure_cards(state: dict) -> list[dict]:
    """Display persisted phase errors and review findings."""
    cards = []
    for node in (state.get('nodes') or {}).values():
        execution = node.get('execution_state')
        quality = node.get('quality_state')
        if execution not in {'failed', 'blocked'} and quality not in {'needs_review', 'rejected'}:
            continue
        findings = [str(item.get('message') or item.get('why') or item.get('reason') or item.get('code') or '')
                    for item in node.get('findings', []) if isinstance(item, dict)]
        error = node.get('error') or {}
        reason = error.get('reason') or error.get('message')
        messages = list(dict.fromkeys(message for message in [reason, *findings] if message))
        cards.append({'label': stage_label(node.get('stage')), 'scope_key': node.get('scope_key'),
                      'execution_state': execution, 'quality_state': quality,
                      'messages': messages, 'attempt': node.get('attempt')})
    return cards
