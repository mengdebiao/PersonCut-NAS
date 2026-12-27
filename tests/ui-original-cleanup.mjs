import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { launchBrowser, authenticateContext, selectTheme, enableOriginalCleanup } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/original-cleanup/browser';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const result = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(), cases: [], errors: [] };
try {
  const context = await browser.newContext();
  context.setDefaultTimeout(10000);
  await authenticateContext(context, base);
  const page = await context.newPage();
  page.on('pageerror', e => result.errors.push(e.message));
  const before = await context.request.get(base + '/api/settings').then(r => r.json());
  const toggle = () => page.getByRole('checkbox', { name: '成功处理后清理原片', exact: true });
  const delay = () => page.getByRole('spinbutton', { name: '原片清理等待', exact: true });
  async function test(name, fn) {
    await fn(); result.cases.push(name); console.log('PASS', name);
  }
  await page.goto(base + '/settings');
  await page.locator('#settings-form').waitFor();
  await test('cleanup policy and delay are visible and match saved rules', async () => {
    const status = await context.request.get(base + '/api/status').then(r => r.json());
    assert.equal(status.defaults.delete_originals, false, 'cleanup must be opt-in');
    assert.equal(await toggle().count(), 1, 'cleanup policy must be available');
    assert.equal(await toggle().isChecked(), before.delete_originals);
    assert.equal(await delay().inputValue(), String(before.cleanup_delay_minutes));
    assert.equal(await page.locator('#settings-form input[type=number]').count(), 11);
  });
  if (!process.env.TEST_READ_ONLY) {
    await test('cleanup checkbox and delay drafts survive polling and navigation', async () => {
      if (before.delete_originals) await toggle().uncheck();
      else await enableOriginalCleanup(page);
      await delay().fill('90');
      await delay().blur();
      await page.waitForTimeout(3000);
      await page.locator('[data-page=clips]').click();
      await page.locator('#clip-query').waitFor();
      await page.locator('[data-page=settings]').click();
      await page.locator('#settings-form').waitFor();
      assert.equal(await toggle().isChecked(), !before.delete_originals);
      assert.equal(await delay().inputValue(), '90');
      assert.deepEqual(await context.request.get(base+'/api/settings').then(r=>r.json()), before);
    });
    await test('save preserves checkbox boolean and numeric delay; reload restores them', async () => {
      const response = page.waitForResponse(r => r.url()===base+'/api/settings' && r.request().method()==='PUT');
      await page.getByRole('button', { name: '保存规则', exact: true }).click();
      const saved = await response;assert.ok(saved.ok());
      const body = await saved.json();
      assert.equal(body.delete_originals, !before.delete_originals);
      assert.equal(body.cleanup_delay_minutes, 90);
      await page.reload();await page.locator('#settings-form').waitFor();
      assert.equal(await toggle().isChecked(), !before.delete_originals);
      assert.equal(await delay().inputValue(), '90');
    });
    await test('restore defaults includes cleanup policy; values remain drafts until saved', async () => {
      await page.getByRole('button', { name: '恢复默认', exact: true }).click();
      assert.equal(await toggle().isChecked(), false);
      assert.equal(await delay().inputValue(), '60');
      const stillSaved = await context.request.get(base+'/api/settings').then(r=>r.json());
      assert.equal(stillSaved.cleanup_delay_minutes,90);
      assert.equal(stillSaved.delete_originals, !before.delete_originals);
      const response = page.waitForResponse(r => r.url()===base+'/api/settings' && r.request().method()==='PUT');
      await page.getByRole('button', { name: '保存规则', exact: true }).click();
      const saved = await response;assert.ok(saved.ok());
      assert.equal((await saved.json()).delete_originals, false);
      await page.reload();await page.locator('#settings-form').waitFor();
      assert.equal(await toggle().isChecked(), false);
      assert.equal(await delay().inputValue(), '60');
      assert.ok((await context.request.put(base+'/api/settings',{data:before})).ok());
      await page.reload();await page.locator('#settings-form').waitFor();
    });
  }
  await test('cleanup controls fit desktop and mobile in both themes', async () => {
    for (const width of [1440,390,320]) {
      await page.setViewportSize({width,height:900});
      for (const theme of ['light','dark']) {
        await selectTheme(page,theme);
        await toggle().scrollIntoViewIfNeeded();
        const geometry=await page.evaluate(()=>({width:innerWidth,scrollWidth:document.documentElement.scrollWidth}));
        assert.ok(geometry.scrollWidth<=width);
        const box=await delay().boundingBox();assert.ok(box.x>=0&&box.x+box.width<=width);
        if(width===390&&theme==='light') await page.screenshot({path:output+'/cleanup-mobile.png'});
      }
    }
  });
  await test('workbench reports net space and shows the cleanup policy', async () => {
    await page.goto(base);await page.locator('#workbench .overview').waitFor();
    const current=await context.request.get(base+'/api/status').then(r=>r.json());
    const overview=await page.locator('#workbench .overview').innerText();
    assert.ok(overview.includes(current.stats.cleanup.net_bytes<0?'净增加占用':'净节省空间'));
    assert.ok(overview.includes(`已清理 ${current.stats.cleanup.deleted} 个原片`));
    assert.ok((await page.locator('main footer').innerText()).includes(current.settings.delete_originals?'自动清理原片':'原片保留'));
  });
  assert.deepEqual(result.errors,[]);
  assert.deepEqual(await context.request.get(base+'/api/settings').then(r=>r.json()),before);
  result.passed=true;
} finally {
  await writeFile(output+'/result.json',JSON.stringify(result,null,2)+'\n');
  await browser.close();
}
