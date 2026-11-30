"""Status vocabulary for media verdicts and their aggregate reports.

Evidence-resolution tickets use their own needs_evidence contract. A blocked
report records an unavailable check; an individual verdict cannot be blocked.
"""

MEDIA_VERDICT_STATUSES = ('pass', 'fail', 'needs_review')
MEDIA_REPORT_STATUSES = (*MEDIA_VERDICT_STATUSES, 'blocked')


REVIEW_STATUSES = ('pass', 'warn', 'fail', 'skipped')
REVIEW_PASSED = ('pass', 'warn')


def review_result(status, issues=(), *, warnings=(), rounds=0):
    """The shared stage review summary. Rounds count repairs after generation."""
    return {'status': status, 'issues': list(issues), 'warnings': list(warnings), 'rounds': rounds}


def parse_review_result(response, *, retained=None):
    from ..blocks.content.generation_corrections import LocalCorrectionRequired

    retained = {} if retained is None else retained
    fields = ('blocking_issues', 'warnings')
    errors = []
    for key in fields:
        rows = response.get(key) if isinstance(response, dict) else None
        if isinstance(rows, list) and all(
                isinstance(row, dict) and isinstance(row.get('message'), str) and row['message'].strip()
                for row in rows):
            retained.setdefault(key, rows)
        elif key not in retained:
            errors.append({'path': f'/{key}', 'code': 'review_format',
                           'fix': '返回对象数组，每项包含非空 message。保留已有实质判断。'})
    if errors:
        raise LocalCorrectionRequired('审核答复缺少可读取的问题列表', kind='fields',
            allowed_paths=[error['path'] for error in errors], errors=errors)
    issues, warnings = (retained[key] for key in fields)
    return review_result('fail' if issues else 'warn' if warnings else 'pass', issues, warnings=warnings)
