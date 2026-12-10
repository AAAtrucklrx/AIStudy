import { randomUUID } from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import { mkdir, readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';

const root = resolve(import.meta.dirname,'../../..');
const serverRoot = join(root,'server');
const python = join(serverRoot,'.venv',process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');

function readerData(chapter,version) {
  const labels = chapter === 'CH01' ? ['向量与长度','向量相加'] : ['线性方程','方程的解'];
  const units = {};
  const children = labels.map((title,index) => {
    const id = chapter + '-S0' + (index + 1);
    const text = (index === 0 ? '取平面向量的两个分量，它的长度平方为 $x^2+y^2$。' : '逐个分量相加，结果为 $(x+a,y+b)$。')
      + '\n\n本节对应试读版次 ' + version + '。';
    const block = (group, blockId, markdown, fieldLabel) => ({
      group, block_id:id+'-'+blockId, json_pointer:'/'+group, owner_id:id, anchor:'reader-'+id+'-'+blockId,
      markdown, raw_text:markdown, visible_text:markdown, field_label:fieldLabel, collapsed:false,
    });
    units[id] = {title,reader_document:{schema_version:'ReaderDocumentV1',unit_id:id,
      blocks:[block('title','title',title,'标题'),block('body_markdown','body',text,'正文')]}};
    return {id,title,unit:true};
  });
  return {book:'math',scope:Object.keys(units),units,concepts:{},tree:[{id:chapter,title:chapter==='CH01'?'向量':'方程',children}]};
}

// Build the real offline shell with its vendored renderer, KaTeX and fonts.
// Only the two lesson payloads are fixtures. No model or network is used.
async function chapterZip(tmp,chapter,version) {
  const out = join(tmp,'packages',version);
  await mkdir(out,{recursive:true});
  const build = spawnSync(python,['-c',[
    'import json, shutil, sys',
    'from pathlib import Path',
    'from blocks.render.build import write_reader_site',
    'parent, entry = Path(sys.argv[1]), sys.argv[2]',
    'write_reader_site(json.load(sys.stdin), parent / entry, book="数学试读")',
    'shutil.make_archive(str(parent / entry), "zip", parent, entry)',
  ].join('\n'),out,chapter],{cwd:root,input:JSON.stringify(readerData(chapter,version)),encoding:'utf8',
    env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:join(root,'src'),PYTHONIOENCODING:'utf-8'}});
  if (build.error) throw build.error;
  if (build.status !== 0) throw Error('构建离线阅读器失败。\n' + build.stderr);
  return readFile(join(out,chapter + '.zip'));
}

export async function startStarry(tmp) {
  const token = randomUUID();
  const processEnv = {...process.env,STARRY_DATA_DIR:join(tmp,'starry'),STARRY_ADMIN_TOKEN:token,
    STARRY_NGINX_ACCEL_PREFIX:'',PYTHONDONTWRITEBYTECODE:'1',NO_COLOR:'1'};
  const child = spawn(python,['-m','uvicorn','app.main:app','--host','127.0.0.1','--port','0','--no-access-log','--no-use-colors'],
    {cwd:serverRoot,env:processEnv,stdio:['ignore','ignore','pipe']});
  const ready = Promise.withResolvers();
  let diagnostics = '';
  const lines = createInterface({input:child.stderr});
  lines.on('line',line => {
    diagnostics = (diagnostics + '\n' + line).slice(-2000);
    const address = /Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/.exec(line);
    if (address) ready.resolve(address[1]);
  });
  child.on('error',error=>ready.reject(error));
  const exited = new Promise(done=>child.once('close',code=>{
    ready.reject(Error('Starry 已退出（' + code + '）。' + diagnostics));
    done();
  }));
  async function close() {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    const force = setTimeout(()=>child.kill('SIGKILL'),5000);
    try { await exited; } finally { clearTimeout(force); }
  }
  const timeout = setTimeout(()=>ready.reject(Error('启动 Starry 超时。' + diagnostics)),15000);
  try {
    const base = await ready.promise;
    async function upload(path,fields,name,bytes) {
      const form = new FormData();
      for (const [key,value] of Object.entries(fields)) form.append(key,value);
      form.append('file',new Blob([bytes]),name);
      const res = await fetch(base + '/api/admin/' + path,{method:'POST',headers:{Authorization:'Bearer ' + token},body:form,
        signal:AbortSignal.timeout(20000)});
      if (!res.ok) throw Error('Starry 上传失败，HTTP ' + res.status + ' ' + await res.text());
    }
    async function publishChapter(chapter,version) {
      await upload('books/upload',{book_id:'math',title:'数学试读',version,chapter_id:chapter,chapter_title:chapter==='CH01'?'向量':'方程'},
        chapter+'.zip',await chapterZip(tmp,chapter,version));
    }
    for (const [platform,name] of [['linux-deb','Reader.deb'],['linux-appimage','Reader.AppImage'],['win-nsis','Reader.exe']]) {
      await upload('releases/upload',{version:'9.8.7',platform,notes:'用于本地联调'},name,'试验安装包占位，不可执行');
    }
    await publishChapter('CH01','v1');
    return {base,token,close,async update() { await publishChapter('CH01','v2'); await publishChapter('CH02','v2'); }};
  } catch (error) {
    await close(); throw error;
  } finally { clearTimeout(timeout); }
}
