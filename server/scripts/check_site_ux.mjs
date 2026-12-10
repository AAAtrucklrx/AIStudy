// Run from any directory. All service state and uploads live in a disposable workspace.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { copyFile, mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';

const server = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const root = dirname(server);
const python = join(server, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const artifacts = join(server, 'test-artifacts/site-review');
const tmp = await mkdtemp(join(tmpdir(), 'starry-site-'));
const token = randomUUID();
const env = {...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONPATH: join(root, 'src'),
  STARRY_ADMIN_TOKEN: token, STARRY_DATA_DIR: join(tmp, 'data'), STARRY_NGINX_ACCEL_PREFIX: ''};
const child = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '0',
  '--no-access-log', '--no-use-colors'], {cwd: server, env, stdio: ['ignore', 'ignore', 'pipe']});
const exited = new Promise(resolve => child.once('close', resolve));
const issues = [];
const shots = [];
let browser;

async function start() {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('本地服务启动超时')), 15000);
    const lines = createInterface({input: child.stderr});
    let log = '';
    lines.on('line', line => {
      log = (log + '\n' + line).slice(-2000);
      const match = line.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
      if (match) { clearTimeout(timeout); resolve(match[1]); }
    });
    child.once('error', error => { clearTimeout(timeout); reject(error); });
    child.once('close', () => { clearTimeout(timeout); reject(new Error(log)); });
  });
}

function publish(base, ...args) {
  execFileSync(python, [join(server, 'scripts/publish.py'), '--server', base, ...args],
    {env, cwd: root, stdio: ['ignore', 'pipe', 'inherit']});
}

async function seed(base) {
  const editions = join(tmp, 'editions');
  execFileSync(python, [join(server, 'scripts/site_review_fixture.py'), editions], {cwd: root, env});
  publish(base, 'publish-all', editions, '--book-id', 'linear-algebra', '--version', 'v1',
    '--subject', '数学', '--cover-color', '#305a49', '--description', '从平面上的一支箭头出发，用投影和坐标读懂线性代数。');
  for (const [name, platform] of [['AIStudy-Reader-0.1.1-x64.exe', 'win-nsis'],
                                 ['AIStudy-Reader-0.1.1-x86_64.AppImage', 'linux-appimage']]) {
    const file = join(tmp, name);
    await writeFile(file, Buffer.from(('Starry local QA fixture ' + platform + '\n').repeat(8192)));
    publish(base, 'release', file, '--version', '0.1.1', '--platform', platform,
      '--notes', '支持在白板上粘贴笔记，也可以让 AI 伴学停靠在课件旁。');
  }
  const res = await fetch(base + '/api/feedback', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({book_id:'linear-algebra', version:'v1', entry:'CH01', note:'希望补充一个投影方向相反的例子。',
      selected_text:'向量的投影', client_version:'0.1.1'})});
  assert.equal(res.status, 201);
}

async function contextFor(base, options) {
  const ctx = await browser.newContext({...options, deviceScaleFactor: 1, locale:'zh-CN'});
  // Authoring mistakes such as remote fonts must surface even when running offline.
  await ctx.route(/^https?:/, async route => {
    const url = route.request().url();
    if (new URL(url).origin === base) return route.continue();
    issues.push('站外资源 ' + url);
    await route.abort();
  });
  ctx.on('page', page => {
    page.on('pageerror', error => issues.push(error.message));
    page.on('console', msg => { if (['error', 'warning'].includes(msg.type())) issues.push(msg.text()); });
    page.on('response', res => { if (res.status() >= 400) issues.push(res.status() + ' ' + res.url()); });
    page.on('requestfailed', req => {
      if (req.failure()?.errorText !== 'net::ERR_ABORTED') issues.push(req.url() + ' ' + req.failure()?.errorText);
    });
  });
  return ctx;
}

async function shot(page, name) {
  await page.evaluate(() => document.fonts.ready);
  const widths = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
  assert.ok(widths[0] <= widths[1], name + ' 横向溢出 ' + widths);
  await page.screenshot({path:join(tmp, name), animations:'disabled'});
  shots.push(name);
}

async function verifyShowcase(page, button) {
  await button.click();
  const filename = await button.getAttribute('data-image');
  await page.waitForFunction(name => {
    const img = document.querySelector('#showcase-image');
    return img.currentSrc && new URL(img.currentSrc).pathname.endsWith('/' + name) && img.complete && img.naturalWidth > 0;
  }, filename);
}

async function verifyChapter(page, id) {
  const frame = page.frameLocator('iframe');
  await frame.locator('#content .katex').first().waitFor();
  const summary = await frame.locator('#content').evaluate(async content => {
    await document.fonts.ready;
    const data = window.__DATA__;
    return {chapter: data.tree[0].id, text: content.innerText, title: Object.values(data.units)[0].title,
      formulas: content.querySelectorAll('.katex-mathml math').length};
  });
  assert.equal(summary.chapter, id);
  assert.ok(summary.text.includes(summary.title) && summary.formulas > 0, JSON.stringify(summary));
  return frame;
}

try {
  const base = await start();
  assert.equal((await fetch(base + '/api/health')).status, 200);
  await seed(base);
  browser = await chromium.launch({executablePath: process.env.AIFS_BROWSER_EXECUTABLE ||
    join(root, '.devtools/chrome/chrome-linux64/chrome'), chromiumSandbox:true});
  const desktop = await contextFor(base, {viewport:{width:1440, height:900},
    userAgent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/143.0.0.0 Safari/537.36'});
  const page = await desktop.newPage();
  await page.goto(base);
  const book = page.locator('.book-card').filter({hasText:'线性代数讲义'});
  await book.waitFor();
  assert.match(await book.innerText(), /数学/);
  assert.match(await book.innerText(), /投影和坐标/);
  assert.match(await book.innerText(), /收录 2 章/);
  await page.locator('.release-card.recommended').waitFor();
  assert.match(await page.locator('#download-cta').getAttribute('href'), /\.AppImage$/);
  assert.match(await page.locator('.release-card.recommended h3').innerText(), /Linux/);
  for (const button of await page.locator('.showcase-switch button').all()) await verifyShowcase(page, button);
  await verifyShowcase(page, page.getByRole('button',{name:'白板阅读'}));
  await shot(page, '01-home-hero.png');

  await book.locator('summary').click();
  assert.equal(await book.locator('a[href*="?chapter="]').count(), 2);
  assert.equal(await book.locator('a[href$=".zip"]').count(), 3);
  assert.match(await page.locator('#release-meta').innerText(), /0\.1\.1/);
  assert.equal(await page.locator('.release-card').count(), 2);
  await page.getByRole('link', {name:'直接在线看书'}).click();
  await shot(page, '02-home-library-downloads.png');

  await book.getByRole('link', {name:'在线阅读 →'}).click();
  await page.waitForURL(base + '/read/linear-algebra');
  const selector = page.getByRole('combobox',{name:'切换章节'});
  assert.equal(await selector.inputValue(), 'CH01');
  const frame = await verifyChapter(page, 'CH01');
  const figure = frame.locator('#content img[src$=".svg"]').first();
  await figure.waitFor();
  assert.ok(await figure.evaluate(async img => { await img.decode(); return img.naturalWidth > 0; }));
  const area = await page.locator('iframe').boundingBox();
  assert.equal(area.y, 48);
  assert.equal(area.height, 852);
  await shot(page, '03-online-reader.png');
  await selector.selectOption('CH02');
  await page.waitForURL(base + '/read/linear-algebra?chapter=CH02');
  await verifyChapter(page, 'CH02');

  const mobile = await contextFor(base, {...devices['iPhone 13'], viewport:{width:390,height:844}});
  const phone = await mobile.newPage();
  await phone.goto(base);
  await phone.locator('.book-card').waitFor();
  await phone.locator('.release-card').first().waitFor();
  await phone.locator('#showcase-image').evaluate(img => img.decode());
  assert.equal(await phone.locator('.release-card.recommended').count(), 0);
  const singleLine = await phone.locator('.masthead nav a').evaluateAll(links => links.every(a => {
    const css = getComputedStyle(a);
    return a.offsetHeight <= Math.ceil(parseFloat(css.lineHeight) + parseFloat(css.paddingTop) + parseFloat(css.paddingBottom));
  }));
  assert.ok(singleLine, '手机导航标签应在同一行');
  await shot(phone, '04-mobile-home.png');
  await mobile.close();

  const windows = await contextFor(base, {...devices['Desktop Chrome'],
    userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/143.0.0.0 Safari/537.36'});
  const pc = await windows.newPage();
  await pc.goto(base);
  await pc.locator('.release-card.recommended').waitFor();
  assert.match(await pc.locator('#download-cta').getAttribute('href'), /\.exe$/);
  await windows.close();

  await page.goto(base + '/admin');
  await page.locator('#token-input').fill(token);
  await page.getByRole('button', {name:'连接并加载'}).click();
  await page.getByRole('button', {name:'编辑书目'}).click();
  const revised = '从向量的正交投影到矩阵的面积变换，配合公式与几何图解逐章阅读。';
  await page.locator('#edit-form [name=description]').fill(revised);
  await page.getByRole('button', {name:'保存修改'}).click();
  await page.locator('#books-list').getByText(revised).waitFor();
  const visitor = await desktop.newPage();
  await visitor.goto(base);
  await visitor.reload();
  await visitor.locator('.book-card').getByText(revised).waitFor();
  await visitor.close();
  const feedback = page.locator('#feedback-list');
  await feedback.getByText('希望补充一个投影方向相反的例子。').waitFor();
  await feedback.getByRole('button', {name:'标记已处理'}).click();
  await feedback.getByText('暂无符合条件的反馈。').waitFor();
  await page.locator('#feedback-filter').selectOption('resolved');
  await feedback.getByRole('button',{name:'重新打开'}).waitFor();
  await shot(page, '05-admin-panel.png');
  assert.deepEqual(issues, [], '浏览器诊断');
  await mkdir(artifacts, {recursive:true});
  for (const name of shots) await copyFile(join(tmp, name), join(artifacts, name));
  console.log('通过：真实发布、首页与手机布局、SVG / KaTeX、章节切换、书目编辑和反馈处理。');
  console.log(shots.map(name => join(artifacts, name)).join('\n'));
} finally {
  try { await browser?.close(); }
  finally {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    const force = setTimeout(() => child.kill('SIGKILL'), 5000);
    try { await exited; } finally { clearTimeout(force); await rm(tmp, {recursive:true, force:true}); }
  }
}
