"""The sole approval-bound, immutable mathematical authority for media executors."""
from __future__ import annotations
from dataclasses import dataclass
import json
from ...core.digest import canonical_json, digest_of
from ...errors import ContractError
from ..math import parse_math_model
from .media_requirements import require_approval


@dataclass(frozen=True, init=False)
class ApprovedMathContext:
    _payload: str
    _generation_payload: str

    def __init__(self, *args, **kwargs):
        raise ContractError('ApprovedMathContext requires from_approved_content(content, approval, request)')

    @classmethod
    def from_approved_content(cls, content, approval, request):
        require_approval(content,approval)
        return cls.from_content_binding(content,approval,request)

    @classmethod
    def from_content_binding(cls, content, approval, request):
        """Immutable source identity; callers carry verification state separately."""
        from ..content.content_contracts import as_dict
        from .media_context import generation_input
        c,a=as_dict(content),as_dict(approval)
        obj=object.__new__(cls)
        object.__setattr__(obj,'_payload',canonical_json({'content':c,'approval':a,'request':request}))
        object.__setattr__(obj,'_generation_payload',canonical_json(generation_input(c,a,request)))
        return obj

    def _data(self): return json.loads(self._payload)
    @property
    def unit_id(self): return self._data()['content']['unit_id']
    @property
    def book_id(self): return self._data()['content']['book_id']
    @property
    def request(self): return self._data()['request']
    @property
    def content_digest(self): return digest_of(self._data()['content'],check=False)
    @property
    def approval_digest(self): return digest_of(self._data()['approval'])
    @property
    def digest(self): return digest_of({'content':self.content_digest,'approval':self.approval_digest,'request':self.request})

    @property
    def generation_input(self):
        return json.loads(self._generation_payload)

    @property
    def generation_digest(self):
        return digest_of(self.generation_input)

    def model_by_id(self, model_id):
        refs={r['model_id']:r['digest'] for r in self.request['math_model_refs']}
        if model_id not in refs: raise ContractError('mathematical model is outside approved request: '+str(model_id))
        raw=next(m for m in self._data()['content']['math_models'] if m['model_id']==model_id)
        model=parse_math_model(raw)
        if model.digest!=refs[model_id]: raise ContractError('approved mathematical model digest changed')
        return model

    def object_by_ref(self, ref):
        if not isinstance(ref,dict) or set(ref)!={'model_id','object_id'} or ref not in self.request['object_refs']:
            raise ContractError('object binding is outside approved request')
        return self.model_by_id(ref['model_id']).object_by_id(ref['object_id'])

    def goal_claim_ids(self, goal_id):
        if goal_id not in self.request['goal_refs']: raise ContractError('goal is outside approved request')
        return tuple(next(g for g in self._data()['content']['teaching_plan']['goals'] if g['id']==goal_id)['claim_refs'])

    def claim_model_ids(self, claim_id):
        if claim_id not in self.request['claim_ids']: raise ContractError('claim is outside approved request')
        return tuple(next(c for c in self._data()['content']['teaching_plan']['claims'] if c['id']==claim_id)['math_model_refs'])


def from_approved_content(content, approval, request):
    return ApprovedMathContext.from_approved_content(content,approval,request)
