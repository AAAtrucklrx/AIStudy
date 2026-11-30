"""An installed wheel must contain every asset the actual reader copies."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import zipfile


ROOT = Path(__file__).resolve().parents[2]
MULTIPLICATION = Path('examples/text-led-multiplication/multiplication.js')


def _build(args, cwd):
    env = {key: value for key, value in os.environ.items()
           if key not in ('PYTHONPATH', 'PYTHONHOME', 'AIFORSTUDY_WORKSPACE')}
    result = subprocess.run([sys.executable, '-I', *args], cwd=cwd, env=env,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-6000:]


def test_sdist_wheel_reader_copies_all_current_runtime_assets(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc', '*.egg-info', '_legacy_tree')
    for name in ('src', 'blocks', 'lib', 'tools/manim_worker'):
        shutil.copytree(ROOT / name, source / name, ignore=ignore)
    for name in ('setup.py', 'pyproject.toml', 'MANIFEST.in', 'README.md', 'requirements-manim.lock'):
        shutil.copy2(ROOT / name, source / name)
    (source / MULTIPLICATION).parent.mkdir(parents=True)
    shutil.copy2(ROOT / MULTIPLICATION, source / MULTIPLICATION)

    _build(['setup.py', 'sdist', '--dist-dir', str(tmp_path / 'sdist')], source)
    archive = next((tmp_path / 'sdist').glob('*.tar.gz'))
    with tarfile.open(archive) as stream:
        stream.extractall(tmp_path / 'unpacked', filter='data')
    unpacked = next((tmp_path / 'unpacked').iterdir())
    assert (unpacked / MULTIPLICATION).read_bytes() == (ROOT / MULTIPLICATION).read_bytes()

    _build(['setup.py', 'bdist_wheel', '--dist-dir', str(tmp_path / 'wheels')], unpacked)
    wheel = next((tmp_path / 'wheels').glob('*.whl'))
    installed = tmp_path / 'installed'
    with zipfile.ZipFile(wheel) as stream:
        stream.extractall(installed)

    runtime = installed / 'aiforstudy/_legacy_tree'
    spec = importlib.util.spec_from_file_location('installed_reader_shell', runtime / 'blocks/render/build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    foreign = tmp_path / 'foreign'
    foreign.mkdir()
    monkeypatch.chdir(foreign)
    data = {'units': {}, 'concepts': {}, 'figures': {}, 'models': {},
            'animations': [], 'counts': {'canvas_models': 1}}
    resources = module.reader_site_inputs(data, has_scene=True)
    assert all(path.is_relative_to(runtime) and path.is_file() for path in resources.values())
    output = foreign / 'reader'
    module.write_reader_site(data, output, book='packaged-reader', has_scene=True)
    assert (output / 'index.html').is_file()
    for relative, expected in module.reader_site_files(data, has_scene=True).items():
        assert (output / relative).read_bytes() == expected.read_bytes(), relative
    assert (output / 'assets/text-led-multiplication.js').read_bytes() == (ROOT / MULTIPLICATION).read_bytes()
