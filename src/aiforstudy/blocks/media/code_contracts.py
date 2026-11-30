"""JSON transport and authoring schema for generated media programs."""
from __future__ import annotations
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ...errors import ContractError

MAX_CODE_CHARS = 100_000
BACKENDS = {'drawing':'manim', 'animation':'manim'}


class _CodeRecord(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    @field_validator('*')
    @classmethod
    def nonblank_text(cls, value):
        if isinstance(value, str) and not value.strip():
            raise ValueError('text must not be blank')
        return value

    def as_dict(self):
        return self.model_dump(mode='json', exclude_unset=True)


class MediaCodeStepV1(_CodeRecord):
    step_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z][A-Za-z0-9_-]{0,63}$')
    author_step_index: int = Field(ge=0)
    caption: str = Field(min_length=1)
    observation: str = Field(min_length=1)
    expected_change: str = Field(min_length=1)
    # Optional authored layers. Legacy steps remain valid; review metadata is
    # an editorial assertion, never a mathematical or pronunciation proof.
    narration_text: str | None = None
    canonical_spoken_text: str | None = None
    display_markdown: str | None = None
    director_notes: str | None = None
    spoken_review: dict[str, str] | None = None


class MediaCodeObjectBindingV1(_CodeRecord):
    display_id: str = Field(min_length=1)
    model_id: str = Field(min_length=1)
    object_id: str = Field(min_length=1)


class GeneratedMediaCodeV1(_CodeRecord):
    schema_version: Literal['GeneratedMediaCodeV1']
    request_id: str = Field(min_length=1)
    backend: Literal['matplotlib','manim']
    code: str = Field(min_length=1, max_length=MAX_CODE_CHARS)
    steps: list[MediaCodeStepV1]
    object_bindings: list[MediaCodeObjectBindingV1]


def validate_media_code(program, request, content=None):
    """Validate the JSON payload. The isolated worker loads the program."""
    raw = program.as_dict() if hasattr(program, 'as_dict') else program
    try:
        return json.loads(json.dumps(raw, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ContractError('Generated media JSON: '+str(exc)) from exc
