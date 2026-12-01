import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { createCanvas, loadImage } from '@napi-rs/canvas';
import { runCompanion } from '../runtime/companion.mjs';

test('课件工具返回的实际图片随下一轮视觉请求发送，尺寸与颜色一致', async t => {
  const workspace=await mkdtemp(join(tmpdir(),'aifs-vision-'));
  t.after(()=>rm(workspace,{recursive:true,force:true}));
  await mkdir(join(workspace,'uploads'));
  // 7 × 5 opaque green PNG fixture.
  const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAcAAAAFCAIAAAAG+GGPAAAACXBIWXMAAAPoAAAD6AG1e1JrAAAAEUlEQVQImWNg2VKPiRhoJAoAErcqhvBpK/cAAAAASUVORK5CYII=','base64');
  await writeFile(join(workspace,'uploads/page.png'),png);
  const requests=[];
  const server=createServer(async(req,res)=>{
    let body='';
    for await(const chunk of req) body+=chunk;
    requests.push(JSON.parse(body));
    const draft=requests.length===1, first=requests.length===2;
    const delta=first ? {role:'assistant',tool_calls:[{index:0,id:'view',type:'function',function:{name:'inspect_slide_page',arguments:'{}'}}]}
      : {role:'assistant',content:draft?'这是未读页时的草稿。':'读到一页。'};
    res.writeHead(200,{'content-type':'text/event-stream'});
    for (const choice of [{delta,finish_reason:null},{delta:{},finish_reason:first?'tool_calls':'stop'}]) {
      res.write('data: '+JSON.stringify({id:'image-fixture',model:'vision-test',choices:[{index:0,...choice}]})+'\n\n');
    }
    res.end('data: [DONE]\n\n');
  });
  server.listen(0,'127.0.0.1'); await once(server,'listening');
  t.after(()=>new Promise(resolve=>server.close(resolve)));
  const tools=[{name:'inspect_slide_page',description:'读取课件图片',parameters:{type:'object',properties:{}},
    execute:()=>({images:['page.png']}),imageFiles:result=>result.images}];
  const calls=[], streamed=[];
  const answer=await runCompanion({apiKey:'fixture-vision',baseURL:'http://127.0.0.1:'+server.address().port+'/v1',
    model:'vision-test',workspace,onText:text=>streamed.push(text),
    needsEvidence:()=>calls.length ? undefined : {tools:['inspect_slide_page'],instruction:'必须先调用 inspect_slide_page。'},messages:[{role:'user',content:'检查这张图片。'}],tools,onTool:name=>calls.push(name),
    signal:AbortSignal.timeout(10000)});
  assert.equal(answer,'读到一页。');
  assert.deepEqual(calls,['inspect_slide_page']);
  assert.equal(requests.length,3);
  assert.equal(streamed.join(''),answer);
  assert.deepEqual(requests[1].tools.map(t=>t.function.name),['inspect_slide_page']);
  const parts=requests[2].messages.flatMap(m=>Array.isArray(m.content)?m.content:[]);
  const dataURL=parts.find(p=>p.type==='image_url')?.image_url.url;
  assert.match(dataURL,/^data:image\/[a-z]+;base64,/);
  const image=await loadImage(Buffer.from(dataURL.split(',')[1],'base64'));
  assert.deepEqual([image.width,image.height],[7,5]);
  const canvas=createCanvas(image.width,image.height);
  const ctx=canvas.getContext('2d');
  ctx.drawImage(image,0,0);
  const {data}=ctx.getImageData(0,0,image.width,image.height);
  assert.ok(Math.abs(data[0]-4)<12 && Math.abs(data[1]-180)<12 && Math.abs(data[2]-127)<12);
});
