import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';
import assert from 'node:assert/strict';
import { readFile, mkdir, writeFile } from 'node:fs/promises';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/screenshots-polish';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const errors = [];
const layouts = [];
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  await authenticateContext(context, base);
  if (process.env.TEST_LOCAL_ASSETS) {
    await context.route('**/assets/*', async route => {
      const name = new URL(route.request().url()).pathname.split('/').at(-1);
      const types = { css: 'text/css', js: 'text/javascript', svg: 'image/svg+xml' };
      await route.fulfill({ body: await readFile('personcut/static/' + name), contentType: types[name.split('.').at(-1)] });
    });
    await context.route(base + '/', async route => {
      await route.fulfill({ body: await readFile('personcut/static/index.html'), contentType: 'text/html' });
    });
  }
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base);
  await page.locator('#workbench .overview').waitFor();
  await page.getByRole('button', { name: '录像设置', exact: true }).click();
  await page.locator('#settings-form').waitFor();
  const saved = await context.request.get(base + '/api/status').then(r => r.json());
  assert.equal(await page.locator('#settings-form input[type=number]').count(), 11);
  await page.locator('.mode-option').filter({ hasText: '精细筛查' }).click();
  assert.equal(await page.locator('[name=mode][value=fine]').isChecked(), true);
  await page.locator('[name=mode][value=fine]').focus();
  await page.keyboard.press('ArrowLeft');
  assert.equal(await page.locator('[name=mode][value=smart]').isChecked(), true);
  const toggle = page.getByRole('checkbox', { name: '自动扫描新录像', exact: true });
  await toggle.focus();
  await page.keyboard.press('Space');
  assert.equal(await toggle.isChecked(), !saved.settings.auto_scan);
  await page.keyboard.press('Space');
  await page.locator('[name=confidence]').fill('0.35');
  await page.locator('[name=confidence]').blur();
  await page.waitForTimeout(5500);
  assert.equal(await page.locator('[name=confidence]').inputValue(), '0.35');
  await page.getByRole('button', { name: '目标片段', exact: true }).click();
  await page.locator('#clip-day').waitFor();
  await page.getByRole('button', { name: '录像设置', exact: true }).click();
  await page.locator('#settings-form').waitFor();
  assert.equal(await page.locator('[name=confidence]').inputValue(), '0.35', 'draft survives page navigation');
  await page.reload();
  await page.locator('#settings-form').waitFor();
  assert.equal(await page.locator('[name=confidence]').inputValue(), String(saved.settings.confidence));

  for (const [width, theme] of [[1440, 'light'], [1440, 'dark'], [1024, 'light'], [390, 'light'], [390, 'dark'], [320, 'light']]) {
    await page.setViewportSize({ width, height: 1000 });
    await selectTheme(page, theme);
    for (const [name, id, ready] of [['工作台', 'workbench', '.overview'], ['目标片段', 'clips', '#clip-day'], ['录像设置', 'settings', '#settings-form']]) {
      await page.getByRole('button', { name, exact: true }).click();
      await page.locator('#' + id + ' ' + ready).waitFor();
      if (id === 'workbench' && saved.stats.files > 0) {
        await page.locator('[data-queue]').first().waitFor();
      }
      if (id === 'clips') {
        await page.getByRole('button', { name: '重置', exact: true }).click();
        if (saved.stats.clips > 0) await page.locator('[data-play]').first().waitFor();
        else await page.locator('#clips .empty').waitFor();
      }
      const layout = await page.evaluate(() => ({ width: innerWidth, scrollWidth: document.documentElement.scrollWidth }));
      assert.ok(layout.scrollWidth <= width, `${id} overflows at ${width}px: ${layout.scrollWidth}`);
      layouts.push({ page: id, theme, ...layout });
      await page.mouse.move(0, 0);
      await page.waitForTimeout(220);
      await page.screenshot({ path: `${output}/${id}-${width}-${theme}.png`, fullPage: true });
      if (id === 'settings' && width === 1440 && theme === 'light') {
        await page.locator('.rule-section').first().screenshot({ path: `${output}/screening-modes.png` });
      }
    }
    await page.getByRole('button', { name: '添加来源', exact: true }).click();
    await page.locator('#source-dialog').waitFor({ state: 'visible' });
    const dialog = await page.locator('#source-dialog').boundingBox();
    assert.ok(dialog.x >= 0 && dialog.x + dialog.width <= width);
    await page.screenshot({ path: `${output}/source-${width}-${theme}.png` });
    await page.locator('#source-dialog [data-close]').first().click();
  }
  assert.deepEqual(errors, []);
  await writeFile(output + '/ui-result.json', JSON.stringify({ passed: true, browser: process.env.TEST_BROWSER || 'webkit', localAssets: !!process.env.TEST_LOCAL_ASSETS, errors, layouts, checks: ['card click', 'radio arrow keys', 'switch space key', 'draft after polling and navigation', 'saved values after reload', 'all pages and source dialog at six size/theme combinations'] }, null, 2));
  console.log(`UI polish acceptance passed: ${layouts.length} page layouts, 6 source dialogs, keyboard and draft checks`);
} finally {
  await browser.close();
}
