const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const renderDir = path.resolve(__dirname, '../../blocks/render');
const script = name => fs.readFileSync(path.join(renderDir, name), 'utf8');

async function lab(t, template, params) {
  const dom = new JSDOM('<figure><div class="model-stage"></div><div class="model-ui"></div></figure>', {
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const win = dom.window;
  t.after(() => win.close());
  if (template === 'space-lab') {
    win.eval(script('vendor/mathbox/three.min.js'));
    win.eval(script('vendor/mathbox/OrbitControls.js'));
    // Use the bundled Three camera and geometry. Only WebGL drawing needs a browser.
    win.THREE.WebGLRenderer = class {
      domElement = win.document.createElement('canvas');
      setPixelRatio() {}
      setSize() {}
      setClearColor() {}
      render(scene, camera) { camera.updateMatrixWorld(); }
    };
  }
  win.eval(script('assets/models.js'));
  const figure = win.document.querySelector('figure');
  const stage = figure.querySelector('.model-stage');
  await win.Models.TEMPLATES[template].render(stage, figure.querySelector('.model-ui'), { id: 'lab', params });
  const errors = [];
  win.addEventListener('error', event => { errors.push(event.message); event.preventDefault(); });
  function click(label, root = figure) {
    const button = [...root.querySelectorAll('button')].find(b => b.textContent === label);
    assert.ok(button, label);
    button.click();
    assert.deepEqual(errors, []);
  }
  return { figure, click };
}

test('plane presets and reset synchronize range values, output, drawing and active mode', async t => {
  const { figure, click } = await lab(t, 'plane-lab', {
    vectors: [[2, 1], [1, 2], [1, 0]], coefficients: [1, 0.5, 1],
    presets: [
      { label: '反向 λa', mode: 'scale', coefficients: [-1, 0, 2] },
      { label: '放大到 1.25 倍', mode: 'scale', coefficients: [1.25] },
    ],
  });
  const rows = [...figure.querySelectorAll('.mdl-slider')];
  const values = () => rows.map(row => [row.querySelector('input').value, row.querySelector('.mdl-slider-value').textContent]);
  const modes = () => figure.querySelector('[aria-label="模式切换"]');
  const activeMode = () => modes().querySelector('[aria-pressed="true"]').textContent;

  click('反向 λa');
  assert.deepEqual(values(), [['-1', '-1.00'], ['0', '0.00'], ['2', '2.00']]);
  assert.match(figure.querySelector('.lab-status').textContent, /方向与原向量相反/);
  assert.equal(figure.querySelectorAll('.lab-handle').length, 1);
  assert.equal(activeMode(), '数乘伸缩');
  assert.deepEqual(rows.map(row => row.querySelector('input').disabled), [false, true, true]);
  assert.ok(!modes().textContent.includes('反向 λa'));
  const presets = figure.querySelector('[aria-label="快捷预设"]');
  click('放大到 1.25 倍', presets);
  const first = rows[0].querySelector('input');
  assert.equal(first.valueAsNumber, 1.25);
  assert.equal(first.validity.stepMismatch, false);

  click('重置');
  assert.equal(activeMode(), '平行四边形');
  assert.deepEqual(values(), [['1', '1.00'], ['0.5', '0.50'], ['1', '1.00']]);
  assert.equal(figure.querySelectorAll('.lab-handle').length, 3);
  assert.ok(rows.every(row => !row.hidden && !row.querySelector('input').disabled));
  click('三角形平移', modes());
  assert.equal(activeMode(), '三角形平移');
});

test('space height presets update the slider, geometry readout and current view independently', async t => {
  const { figure, click } = await lab(t, 'space-lab', { view: [4, 4] });
  const range = figure.querySelector('input[type=range]');
  const output = figure.querySelector('.mdl-slider-value');
  const activeView = () => figure.querySelector('[aria-label="视角切换"] [aria-pressed="true"]').textContent;

  click('翘出平面 (h=1.5)');
  assert.equal(range.value, '1.5');
  assert.equal(output.textContent, '1.50');
  assert.match(figure.querySelector('.lab-status').textContent, /不共面/);
  assert.equal(activeView(), '侧视');
  for (const view of ['俯视', '侧视', '斜视']) {
    click(view);
    assert.equal(activeView(), view);
    assert.equal(range.value, '1.5');
  }
  click('共面 (h=0)');
  assert.equal(range.value, '0');
  assert.equal(output.textContent, '0.00');
  assert.ok(figure.querySelector('.lab-status.is-coplanar'));
  assert.equal(activeView(), '斜视');
});
