import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { resolve, join } from 'node:path';
import { _electron } from 'playwright-core';
import electron from 'electron';

const [source, slides, pdf] = process.argv.slice(2);
const { DEEPSEEK_API_KEY: key, ...env } = process.env;
if (!source || !key) throw Error('请提供教材路径并通过环境变量 DEEPSEEK_API_KEY 注入真实凭据。');
const profile = await mkdtemp(join(tmpdir(),'aifs-study-check-'));
const packaged = env.AIFS_DESKTOP_EXECUTABLE;
const args = ['--user-data-dir=' + profile];
if (!packaged) args.push(resolve(import.meta.dirname,'..'));
let app,page;
try {
  app = await _electron.launch({executablePath:packaged || electron,args,env,chromiumSandbox:env.AIFS_TEST_NO_SANDBOX !== '1'});
  page = await app.firstWindow();
  page.setDefaultTimeout(20000);
  await page.evaluate(() => {
    window.checkTools = [];
    window.desktop.onTool(name => window.checkTools.push(name));
  });
  page.on('pageerror', e => console.error('页面错误',e.message));
  await app.evaluate(({dialog},file) => { dialog.showOpenDialog = async()=>({filePaths:[file],canceled:false}); },resolve(source));
  await page.locator('#import-dir').click();
  await page.locator('.read-action').first().click();
  const book = page.frameLocator('#reader-host').frameLocator('#book');
  await book.locator('html[data-reader-ready="ok"]').waitFor();
  const frame = page.frames().find(f=>f.url().includes('/library/'));
  const selection = await frame.evaluate(() => {
    const formula = document.querySelector('#content [data-reader-block] .katex');
    formula.scrollIntoView({block:'center'});
    const range = document.createRange(); range.selectNodeContents(formula);
    const selection = getSelection(); selection.removeAllRanges(); selection.addRange(range);
    return formula.querySelector('annotation')?.textContent;
  });
  await page.locator('#ask-selection').click();
  await page.locator('#send-chat').click();
  await page.locator('#key-guide').click();
  await page.locator('input[name="apiKey"]').evaluate((input,value)=>{ input.value = value; },key);
  await page.locator('#settings-form button[type=submit]').click();
  await page.locator('#settings-dialog').waitFor({state:'hidden'});
  await page.locator('#question').fill('请用一句中文和一个 LaTeX 公式解释刚才选中的公式，先用工具确认选区和正文。给出一个可点击的教材原文块出处。');
  await page.locator('#send-chat').click();
  await page.locator('#stop-chat').waitFor();
  await page.locator('#stop-chat').waitFor({state:'hidden',timeout:190000});
  const link=page.locator('.assistant .citation[data-citation*="block="]').first();
  assert.ok(await link.count(), '模型未返回教材引用。'+await page.locator('#chat-status').textContent());
  await link.click();
  await book.locator('.reader-source-highlight, #drawer[aria-hidden="false"]').first().waitFor({state:'attached'});
  await page.locator('#expand-chat').click();
  await page.locator('#panel-divider').waitFor();
  console.log(JSON.stringify({live:true,model:(await page.evaluate(()=>window.desktop.settings())).model,unit:await frame.locator('html').getAttribute('data-reader-unit'),
    selectedFormula:selection,answerCharacters:(await page.locator('.assistant').last().innerText()).length,formulas:await page.locator('.assistant .katex').count(),cited:await link.innerText()}));
  if (slides) {
    const pick = async file => {
      await app.evaluate(({dialog},path)=>{ dialog.showOpenDialog = async()=>({filePaths:[path],canceled:false}); },resolve(file));
      await page.locator('#upload-slides').click();
      await page.locator('#slide-page:not(:empty)').waitFor();
    };
    await pick(slides);
    await page.locator('#slide-page.pptx img').first().waitFor();
    const deckId = await page.locator('#slide-deck').inputValue();
    await page.evaluate(()=>{ window.checkTools = []; });
    await page.locator('#compare-slide').click();
    await page.locator('#stop-chat').waitFor();
    await page.locator('#stop-chat').waitFor({state:'hidden',timeout:190000});
    const tools = await page.evaluate(()=>window.checkTools);
    assert.ok(tools.includes('inspect_slide_page') && tools.some(n=>['get_reader_context','search_book_content','read_book_unit'].includes(n)), '实际工具记录 '+JSON.stringify(tools));
    const output = page.locator('.assistant').last();
    const slideLink = output.locator('[data-citation^="aifs://slide/"]').first();
    const bookLink = output.locator('[data-citation^="aifs://unit/"], [data-citation^="aifs://concept/"]').first();
    assert.ok(await slideLink.count() && await bookLink.count(),'模型未给出两侧出处。');
    const destination = Number(new URL(await slideLink.getAttribute('data-citation')).pathname.slice(1));
    await page.locator(destination === 1 ? '#next-slide':'#prev-slide').click();
    await slideLink.click();
    await page.waitForFunction(page => document.querySelector('#slide-number').value === String(page),destination);
    await bookLink.click();
    const bookTarget = new URL(await bookLink.getAttribute('data-citation'));
    if (bookTarget.hostname === 'concept') await book.locator('#drawer[aria-hidden="false"]').waitFor();
    else await frame.waitForFunction(id=>document.documentElement.dataset.readerUnit===id,decodeURIComponent(bookTarget.pathname.slice(1)));
    assert.ok(!(await page.locator('#chat-status').innerText()).trim(),'引用定位出现错误');
    if (env.AIFS_VISION_MODEL && slides.endsWith('comparison.pptx')) {
      await page.locator('#slide-number').fill('2');
      await page.locator('#slide-number').press('Enter');
      await page.getByText('该页以图片为主', { exact:false }).first().waitFor();
      await page.locator('#chat-settings').click();
      await page.locator('select[name=provider]').selectOption('custom');
      await page.locator('input[name="visionModel"]').fill(env.AIFS_VISION_MODEL);
      await page.locator('#settings-form button[type=submit]').click();
      await page.locator('#settings-dialog').waitFor({state:'hidden'});
      await page.evaluate(()=>{ window.checkTools = []; });
      await page.locator('#compare-slide').click();
      await page.locator('#stop-chat').waitFor();
      await page.locator('#stop-chat').waitFor({state:'hidden',timeout:190000});
      const visual = page.locator('.assistant').last();
      const trace = await page.evaluate(()=>window.checkTools);
      assert.ok(trace.includes('inspect_slide_page') && await visual.locator('[data-citation^="aifs://slide/"]').count(), '视觉回答未能引用课件');
      assert.ok(!(await page.locator('#chat-status').innerText()).trim(),'视觉请求失败');
      console.log(JSON.stringify({visionModel:env.AIFS_VISION_MODEL, imagePage:2, tools:trace,answer:(await visual.innerText()).slice(0,160)}));
    }
    if (pdf) {
      await pick(pdf);
      const preview = page.locator('#slide-page.pdf img').first();
      await preview.waitFor();
      await preview.evaluate(img=>img.decode());
      assert.ok(await preview.evaluate(img=>img.naturalWidth>=1000 || img.naturalHeight>=1000));
    }
    console.log(JSON.stringify({comparison:true, tools, bookCitation:bookTarget.hostname, slideDestination:destination, deckId, pdfPreview:!!pdf}));
    if (env.AIFS_CHECK_SCREENSHOT) await page.screenshot({path:env.AIFS_CHECK_SCREENSHOT});
  }
} catch (error) {
  if (page) console.error('界面状态', await page.locator('#chat-status,#shelf-message,#settings-error').allTextContents().catch(()=>[]));
  throw error;
} finally {
  await app?.close();
  await rm(profile,{recursive:true,force:true});
}
