"""Balanced capture evidence stays byte-bound when passed to code repair."""
import pytest
from PIL import Image

from aiforstudy.blocks.media import validation
from aiforstudy.blocks.media.code_execution import _feedback
from aiforstudy.core.digest import digest_file
from aiforstudy.core.review_mode import review_override
from aiforstudy.errors import ContractError


@pytest.mark.parametrize('mutation', ['changed', 'missing'])
def test_balanced_catalog_binds_actual_capture_and_refuses_changed_feedback(
        tmp_path, monkeypatch, mutation):
    image = tmp_path / 'actual.png'
    Image.new('RGB', (40, 30), 'navy').save(image)

    def capture(path, **kwargs):
        return [{'image_path': str(path), 'image_hash': digest_file(path),
                 'profile_id': 'desktop'}]

    monkeypatch.setattr(validation, 'capture_display', capture)

    class Reviewer:
        def chat_json(self, messages, *, images, **kwargs):
            assert images == [str(image)]
            return {'data': {'verdicts': [{'status': 'fail', 'reason': '端点坐标错误。'}]}}

    request = {'request_id': 'R', 'kind': 'drawing', 'caption': '坐标'}
    result = {'source_dir': str(tmp_path), 'resources': [{
        'kind': 'image', 'relative_path': image.name, 'sha256': digest_file(image)}]}
    with review_override(True):
        report = validation.validate_media(request, result, client=Reviewer(),
                                           content={}, workspace_root=tmp_path)
        frame = report['evidence_catalog']['frame:1']
        assert frame['sha256'] == frame['image_hash'] == digest_file(image)
        row = {'request': request, 'validation': report}
        feedback = _feedback(row)
        assert feedback['images'] == [str(image)]
        assert feedback['image_labels'] == [frame['image_label']]
        if mutation == 'changed':
            image.write_bytes(b'changed after review')
        else:
            image.unlink()
        with pytest.raises(ContractError):
            _feedback(row)
