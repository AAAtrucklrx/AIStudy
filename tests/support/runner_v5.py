"""Real graph-5 engine with a fixed, inspectable offline model transport.

Model responses and the browser startup preflight are offline fixtures.
The production stages still record their actual review and browser evidence.
"""
from copy import deepcopy
import json
from unittest.mock import patch
from aiforstudy.contracts.enums import Profile
from aiforstudy.pipeline.engine import run_request, resume_request, build_engine, execute
from aiforstudy.pipeline.services import Providers
from aiforstudy.providers.capabilities import Capability
from aiforstudy.core.jsonio import read_json, write_json_atomic
from support.book_factory import _mini_book, _request, BOOK, UNIT, ScriptedTransport
from support.content_case import teaching_case, none_decision, authoring, repair_answer, IntentReviewer
from support.prompt_context import expand_prompt_material


class TeachingTransport(ScriptedTransport):
    def __init__(self, *, reject_first=False, refuse_repair=False, fail_protocol=False):
        super().__init__()
        self.reject_first=reject_first; self.refuse_repair=refuse_repair
        self.fail_protocol=fail_protocol; self.repaired=False
        self.author_calls=0; self.review_calls=0; self.patch_calls=0; self.content_repairs=0
        self.repair_bodies=[]

    def _answer(self, system, user):
        raw,_=json.JSONDecoder().raw_decode(user)
        data=expand_prompt_material(raw,raw)
        task=data.get('role_task'); frozen=data.get('frozen_context',{})
        if task == 'author':
            self.author_calls+=1
            c,_=teaching_case();c.update(book_id=frozen['book_id'],unit_id=frozen['unit_id'])
            c['body_markdown']=frozen['source_text']
            if frozen['source_obligations']:
                obligation=frozen['source_obligations'][0]
                c['teaching_plan']['claims'][0].update(kind=obligation['kind'],
                    conditions=obligation['conditions'],conclusion=obligation['conclusion'],
                    source_refs=[{'kind':'textbook','obligation_id':obligation['id'],'quote':obligation['source_excerpt']}])
            if self.reject_first: c['body_markdown']='n 表示正整数，不含零。'
            return json.dumps(authoring(c),ensure_ascii=False)
        if task == 'repair':
            # D16-5：返修不再是补丁，而是「以上一次正文为底稿整份重写」。
            # 交付物必须是与首次生成同一格式的 ContentAuthoringV1 完整信封。
            self.patch_calls+=1; self.content_repairs+=1; self.repaired=True
            # 记下提示词里给的底稿：它必须**是上一次正文**，不是空手重生成。
            self.repair_bodies.append(frozen['content']['body_markdown'])
            return json.dumps(repair_answer(frozen,
                frozen['source_context']['source_text']+' 请判断 n=0 是否符合约定，并说明理由。'),
                ensure_ascii=False)
        if task == 'reviewer':
            self.review_calls+=1
            if self.fail_protocol:
                self.fail_protocol=False
                return json.dumps({'accepted':True})
            bad = self.reject_first and (not self.repaired or self.refuse_repair)
            return json.dumps({'blocking_issues': [{'message': '正文将非负改为正，需恢复含零条件。'}] if bad else [],
                               'warnings': []}, ensure_ascii=False)
        if 'candidates' in data:
            decisions=[]
            for target in data['candidates']:
                row=none_decision();row.update(target_id=target['target_id'],goal_id=target['target_id']);decisions.append(row)
            return json.dumps({'decisions':decisions,'requests':[]},ensure_ascii=False)
        raise AssertionError(f'unrecognized current protocol: {task!r}, {system[:70]!r}')


def setup_book(tmp_path):
    workspace=_mini_book(tmp_path)
    parse=workspace.root/'book/parse'
    text=teaching_case()[1]['source_text']
    chapters=read_json(parse/'chapters.json')
    for unit in chapters['lesson_units']:
        (parse/unit['original_text']).write_text(text,encoding='utf-8')
    write_json_atomic(parse/'concepts.json',{'_meta':{'schema_version':'1.0','file_type':'concepts'},'concepts':[]})
    for path in (parse/'concepts.parts').glob('*.json'):
        row=read_json(path);row['concepts']=[]
        from aiforstudy.core.digest import digest_file
        source=next(u for u in chapters['lesson_units'] if u['unit_id']==row['unit_id'])
        row['_meta']['text_sha256']=digest_file(parse/source['original_text'])
        write_json_atomic(path,row)
    return workspace


def run_book(tmp_path, *, transport=None, until='lesson'):
    workspace=setup_book(tmp_path);transport=transport or TeachingTransport()
    request=_request()
    sandbox = Capability('sandbox:chromium', 'sandbox', True, 'offline preflight fixture')
    with patch('aiforstudy.pipeline.engine.probe_chromium_sandbox', return_value=sandbox):
        result,store,engine=run_request(request,workspace,providers=Providers(llm=transport),until=until)
    return result,store,engine,transport
