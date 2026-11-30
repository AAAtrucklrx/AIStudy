// Real browser form wiring; every request stays in this offline route fixture.
const test = require('node:test'), assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../src/aiforstudy/resources/control-ui');
test('empty workbench imports a textbook and selects it without starting generation', async () => {
  const browser = await chromium.launch({headless: true, chromiumSandbox: true,
    ...(process.env.CHROME_BIN ? {executablePath: process.env.CHROME_BIN} : {})});
  try {
    const page = await browser.newPage();
    const requests = [];
    let imported = false;
    await page.route('**/*', async route => {
      const request = route.request(), pathname = new URL(request.url()).pathname;
      if (pathname.startsWith('/api/')) {
        requests.push({pathname, body: request.postDataJSON()});
        let data;
        if (pathname === '/api/books') data = {token: 'local-token', books: imported ? [
          {book_id: 'fresh-book', title: 'A new textbook', catalog_present: false}] : []};
        else if (pathname === '/api/books/import') {
          assert.equal(request.headers()['x-aifs-token'], 'local-token');
          imported = true;
          data = {imported: true, book_id: 'fresh-book', title: 'A new textbook', note: '已登记，等待准备教材。'};
        } else if (pathname === '/api/books/fresh-book') data = {
          book_id: 'fresh-book', title: 'A new textbook', chapters: [], units: [], runs: [], note: '请先准备教材。'};
        else throw new Error('Unexpected API request: ' + pathname);
        await route.fulfill({json: data});
        return;
      }
      const filename = pathname === '/' ? 'index.html' : pathname.slice(1);
      if (!['index.html', 'app.js', 'styles.css'].includes(filename)) return route.abort();
      await route.fulfill({path: path.join(root, filename)});
    });
    await page.goto('http://aifs.test/');
    await page.waitForFunction(() => document.querySelector('#book-list').textContent.includes('没有'));
    assert.equal(await page.locator('#book-file').count(), 1, 'empty workspace needs an import form');
    await page.locator('#book-file').setInputFiles({name: 'fresh.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-local')});
    await page.locator('#import-book-id').fill('fresh-book');
    await page.locator('#import-title').fill('A new textbook');
    await page.locator('#import-book-btn').click();
    await page.waitForFunction(() => document.querySelector('#book-list .active')?.dataset.book === 'fresh-book');
    const upload = requests.find(row => row.pathname === '/api/books/import');
    assert.deepEqual(upload.body, {name: 'fresh.pdf', book_id: 'fresh-book', title: 'A new textbook', content_base64: Buffer.from('%PDF-local').toString('base64')});
    assert.match(await page.locator('#import-status').textContent(), /已登记/);
    assert.equal(await page.locator('#import-book-btn').isEnabled(), true);
    assert.equal(requests.filter(row => row.pathname === '/api/books/import').length, 1);
    assert.equal(requests.some(row => ['/api/plans', '/api/runs'].includes(row.pathname)), false);
  } finally { await browser.close(); }
});
