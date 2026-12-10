import { spawnSync } from 'node:child_process';
import { writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import parser from '../../../blocks/render/assets/reader-markdown.js';
import marked from '../../../blocks/render/vendor/marked.min.js';
import { createCanvas } from '@napi-rs/canvas';

export const sourceLine = '沿着斜坡的那一部分力能推动小车，垂直于斜坡的那一部分则压在轨道上。';
export const question = '怎样算出一个向量在水平方向上的投影？';
export const answer = token => [
  '### 取出水平方向的分量', '',
  '把光从正上方照下来，箭头在横轴上的影子就是水平投影。取单位方向 $u=(1,0)$，向量 $v=(4,3)$。', '',
  '$$v \\cdot u = 4 \\times 1 + 3 \\times 0 = 4$$', '',
  '用一行代码核对点积：', '', '```python', 'sum(a * b for a, b in zip((4, 3), (1, 0)))', '```', '',
  '因此投影的长度是 4，投影向量是 $(4,0)$。' + token
].join('\n');

// A textbook figure used as both an authored illustration and an actual PNG clipboard item.
function diagram() {
  const canvas = createCanvas(900, 296), g = canvas.getContext('2d');
  g.fillStyle = '#f2f7f5'; g.fillRect(0, 0, 900, 296);
  function line(x1, y1, x2, y2, color, width, dashed = false) {
    g.beginPath(); g.strokeStyle = color; g.lineWidth = width; g.setLineDash(dashed ? [7, 7] : []);
    g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke();
  }
  function label(text, x, y, color, font) {
    g.fillStyle = color; g.font = font; g.fillText(text, x, y);
  }
  const ox = 240, oy = 234, unit = 63;
  const x = ox + 4 * unit, y = oy - 3 * unit;
  for (let i = -2; i <= 6; i++) line(ox + i*unit, 20, ox + i*unit, 248, '#d8e5df', 1);
  for (let i = 0; i <= 3; i++) line(98, oy-i*unit, 684, oy-i*unit, '#d8e5df', 1);
  line(98, oy, 721, oy, '#819b91', 2);
  line(ox, 254, ox, 15, '#819b91', 2);
  line(ox, oy, x, y, '#215f54', 5);
  line(x-20, y+4, x, y, '#215f54', 4); line(x, y, x-9, y+18, '#215f54', 4);
  line(x, y+3, x, oy, '#8e9e95', 2, true);
  line(ox, oy, x, oy, '#ad682e', 5);
  line(x, oy-14, x-14, oy-14, '#90a79d', 2); line(x-14, oy-14, x-14, oy, '#90a79d', 2);
  label('v = (4, 3)', x+16, y+8, '#215f54', 'italic 27px serif');
  label('(4, 0)', x-20, oy+33, '#955723', '24px serif');
  label('O', ox-28, oy+22, '#47655c', 'italic 22px serif');
  label('x', 731, oy+5, '#47655c', 'italic 24px serif'); label('y', ox-24, 27, '#47655c', 'italic 24px serif');
  return canvas.toBuffer('image/png');
}

export async function writeLesson(tmp) {
  const root = resolve(import.meta.dirname, '../../..'), folder = join(tmp, 'CH01');
  const id = 'CH01-S01', title = '向量的正交投影';
  const body = [
    '## 从一支箭头的影子说起',
    '把一支箭头放在坐标平面里。如果只关心它让你向右走了多远，就可以把纵向的移动暂时放到一边。留下的这段水平位移，叫作向量在横轴上的正交投影。',
    '图中绿色箭头表示向量，棕色线段是它的水平投影。虚线垂直于横轴，标出了箭头端点对应的位置。',
    '## 用点积量出长度',
    '选定一条直线，在它上面取一个长度为 1 的方向向量 $u$。沿这个方向观察向量 $v$，点积给出的正负号描述方向，绝对值描述长度。',
    '$$s=v\\cdot u=\\lVert v\\rVert\\cos\\theta$$',
    '把这个有符号的数再乘上方向向量，就得到真正落在直线上的那个向量。整条计算只需要一次点积和一次数乘。',
    '## 分解斜坡上的力',
    sourceLine,
    '先把轨道的上坡方向写成单位向量，再计算力与它的点积。当结果为负，说明这股力沿着轨道向下。',
    '$$F_{\\parallel}=(F\\cdot u)u, \\qquad F_{\\perp}=F-F_{\\parallel}$$',
    '这两股分力相加会回到原来的力。沿轨道移动时，垂直分力不会改变小车在轨道方向上的速度。',
    '## 检查剩下的方向',
    '用原向量减去投影向量，就得到垂直于直线的余量。它与方向向量的点积应当等于零。',
    '如果你得到的结果不为零，可以先检查方向向量是否已经归一化，再核对点积与数乘的先后顺序。',
    '## 自己试一试',
    '取向量 $v=(3,4)$，分别求它在横轴、纵轴和直线 $y=x$ 上的投影。画出三个垂足，判断哪一个离原向量的端点最近。'
  ].join('\n\n');
  const blocks = [['title', title, '标题'], ['body_markdown', body, '正文']].map(([group, markdown, field_label]) => ({
    group, block_id: id + '-' + group, json_pointer: '/' + group, owner_id: id, anchor: 'reader-' + id + '-' + group,
    markdown, raw_text: markdown, visible_text: markdown, field_label, collapsed: false,
  }));
  const field = blocks[1];
  const anchor = parser.parseReaderField(body,{marked,field}).blocks.find(b => body.slice(b.source_start_cp,b.source_end_cp).includes('把一支箭头'));
  const mount = {mount_id:'projection-mount', anchor_id:'project', target_pointer:'/body_markdown',
    resolved_block_id:anchor.block_id, edge:'after', order_at_anchor:0, source_id:'projection', source_kind:'media',
    unit_id:id, owner_id:id, source_hash:'projection-figure'};
  const data = {figures:{projection:{file:'projection.png',alt:'向量与它在横轴上的正交投影'}},book:'vector-study', scope:[id], concepts:{}, tree:[{id:'CH01',title:'向量与几何',children:[{id,title,unit:true}]}],
    units:{[id]:{title,reader_media:[{request_id:'projection',figure_id:'projection',kind:'figure'}],
      reader_layout:{schema_version:'ReaderLayoutV1',mounts:[mount]},reader_document:{schema_version:'ReaderDocumentV1',unit_id:id,blocks}}}};
  const python = join(root,'server/.venv',process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const result = spawnSync(python, ['-c', 'import json,sys; from blocks.render.build import write_reader_site; write_reader_site(json.load(sys.stdin),sys.argv[1],book="线性代数讲义")',folder], {
    cwd:root, encoding:'utf8', input:JSON.stringify(data), env:{...process.env,PYTHONPATH:join(root,'src'),PYTHONDONTWRITEBYTECODE:'1'}
  });
  if (result.error) throw result.error;
  if (result.status !== 0) throw Error(result.stderr);
  const png = diagram();
  await writeFile(join(folder,'projection.png'), png);
  return {folder,png};
}
