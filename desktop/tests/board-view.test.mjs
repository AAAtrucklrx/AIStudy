import test from 'node:test';
import assert from 'node:assert/strict';
import { zoomAt, worldPoint } from '../dist/ui/board.js';

test('zoom preserves the world point under the pointer for a panned and centered reading column', () => {
  const initial = { x: -330, y: 80, scale: 0.8 };
  const pointer = { x: 580, y: 160 };
  const before = worldPoint(initial, 120, pointer);
  for (const scale of [0.35, 1, 2.5]) {
    const next = zoomAt(initial, 120, pointer, scale);
    const after = worldPoint(next, 120, pointer);
    assert.ok(Math.abs(after.x - before.x) < 1e-9);
    assert.ok(Math.abs(after.y - before.y) < 1e-9);
  }
});

test('zoom buttons and wheel use the same scale limits', () => {
  const initial = { x: 0, y: 0, scale: 1 };
  assert.equal(zoomAt(initial, 0, { x: 20, y: 30 }, 0).scale, 0.35);
  assert.equal(zoomAt(initial, 0, { x: 20, y: 30 }, 3).scale, 2.5);
});
