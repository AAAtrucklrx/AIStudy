import test from 'node:test';
import assert from 'node:assert/strict';
import { fitBox, resizeBox, dockWidth } from '../dist/ui/chat-layout.js';

const viewport = { width: 1100, height: 700 };
const box = { left: 120, top: 80, width: 480, height: 410 };
test('moving or restoring a floating panel keeps every edge in the visible window', () => {
  assert.deepEqual(fitBox({...box,left:3000,top:-60},viewport), {...box,left:620,top:0});
  assert.deepEqual(fitBox(box,{width:270,height:240}), {left:0,top:0,width:270,height:240});
});
test('resizing from the near edges leaves the opposite edges fixed', () => {
  const left = resizeBox(box,'w',2000,0,viewport);
  assert.equal(left.left+left.width,600);
  assert.equal(left.width,300);
  const top = resizeBox(box,'n',0,-1000,viewport);
  assert.equal(top.top,0);
  assert.equal(top.top+top.height,490);
  assert.deepEqual(resizeBox(box,'se',4000,4000,viewport), {...box,width:980,height:620});
});
test('dock width ranges from 300px to 65% of the viewport, including compact windows', () => {
  assert.equal(dockWidth(1,1000),300);
  assert.equal(dockWidth(1200,1000),650);
  assert.equal(dockWidth(405,1000),405);
  assert.equal(dockWidth(500,400),260);
});
