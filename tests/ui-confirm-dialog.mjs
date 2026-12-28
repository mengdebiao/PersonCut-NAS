import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { expect as playwrightExpect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const readOnly = process.env.TEST_READ_ONLY === '1' || !process.env.TEST_PASSWORD;
assert.ok(readOnly || new URL(base).port !== '8090', 'Actual removal tests require an isolated authenticated fixture');
const output = process.env.SCREENSHOT_DIR || 'validation/private/confirm-dialog';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const expect = playwrightExpect.configure({ timeout: 10000 });
const result = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(), readOnly, cases: [], layouts: [], errors: [], nativeDialogs: [], deletes: [], http5xx: [], expectedFailures: [] };
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'light' });
  context.setDefaultTimeout(10000);await authenticateContext(context, base);
  function watch(p) {
    p.on('pageerror', error => result.errors.push(error.message));
    p.on('dialog', async d => { result.nativeDialogs.push(d.type());await d.dismiss(); });
    p.on('request', r => { if (r.method() === 'DELETE') result.deletes.push(new URL(r.url()).pathname); });
    p.on('response', r => { if (r.status() >= 500) {
      const entry = { path: new URL(r.url()).pathname, status: r.status() };
      (r.status() === 503 && r.headers()['x-personcut-test'] === 'expected-removal-failure' ? result.expectedFailures : result.http5xx).push(entry);
    } });
  }
  const page = await context.newPage();watch(page);
  const get = async path => { const r = await context.request.get(base + '/api' + path);assert.ok(r.ok());return r.json(); };
  const initial = await get('/status'),source = initial.sources.find(s => s.camera === 'A') || initial.sources[0];
  assert.ok(source, 'At least one existing source is required');
  const dialog = page.locator('#confirm-dialog'),cancel = page.locator('#confirm-cancel'),accept = page.locator('#confirm-accept');
  const trigger = id => page.locator(`[data-remove-source="${id}"]`);
  async function go() { await page.goto(base + '/settings');await page.locator('#settings-form').waitFor(); }
  async function open(s = source) { await trigger(s.id).click();await expect(dialog).toBeVisible(); }
  async function unchanged() {
    const current = await get('/status');assert.deepEqual(current.settings, initial.settings);
    assert.deepEqual(current.sources.map(s => s.id).sort(), initial.sources.map(s => s.id).sort());
  }
  async function test(name, fn, mutates = false) {
    if (mutates && readOnly || process.env.TEST_CASE_FILTER && !new RegExp(process.env.TEST_CASE_FILTER).test(name)) return;
    try { await fn();result.cases.push({ name, passed: true });console.log('PASS', name); }
    catch (error) { result.cases.push({ name, passed: false, error: error.stack });console.log('FAIL', name, error.message); }
  }
  await test('styled confirmation replaces native confirm and cancel does not remove a source', async () => {
    await go();const count = result.deletes.length;await open();
    assert.deepEqual(result.nativeDialogs, []);
    await expect(dialog).toHaveAttribute('role', 'alertdialog');await expect(cancel).toBeFocused();
    await expect(page.locator('#confirm-title')).toContainText('移除');
    await expect(page.locator('#confirm-description')).toContainText('原片、已导出片段和任务记录会保留');
    await expect(page.locator('#confirm-source-name')).toHaveText(source.name);await expect(page.locator('#confirm-source-path')).toHaveText(source.path);
    await cancel.click();await expect(dialog).toBeHidden();await expect(trigger(source.id)).toBeFocused();
    assert.equal(result.deletes.length, count);await unchanged();
  });
  await test('Escape, close and default Enter dismiss without sending DELETE', async () => {
    await go();const count = result.deletes.length;
    for (const method of ['Escape', 'close', 'Enter']) {
      await open();
      if (method === 'close') await page.locator('#confirm-close').click();
      else await page.keyboard.press(method);
      await expect(dialog).toBeHidden();await expect(trigger(source.id)).toBeFocused();
    }
    assert.equal(result.deletes.length, count);await unchanged();
  });
  await test('backdrop keeps confirmation open without removing a source', async () => {
    await go();const count = result.deletes.length;await open();
    await page.mouse.click(2, 2);await expect(dialog).toBeVisible();
    assert.equal(result.deletes.length, count);await unchanged();
    await cancel.click();await expect(dialog).toBeHidden();await expect(trigger(source.id)).toBeFocused();
  });
  await test('Tab and Shift+Tab keep keyboard focus inside the confirmation', async () => {
    await go();await open();
    for (const key of ['Tab', 'Tab', 'Tab', 'Shift+Tab', 'Shift+Tab', 'Shift+Tab']) {
      await page.keyboard.press(key);assert.ok(await dialog.evaluate(d => d.contains(document.activeElement)));
    }
    await cancel.focus();await page.keyboard.press('Space');await expect(dialog).toBeHidden();await expect(trigger(source.id)).toBeFocused();
  });
  await test('polling preserves the pending source and unsaved rule draft', async () => {
    await go();await page.locator('[name=confidence]').fill('0.35');const count = result.deletes.length;await open();
    await page.waitForTimeout(3100);await expect(dialog).toBeVisible();await expect(page.locator('#confirm-source-name')).toHaveText(source.name);
    await cancel.click();await expect(page.locator('[name=confidence]')).toHaveValue('0.35');
    await expect(page.locator('#settings-save-state')).toHaveText('有未保存的更改');assert.equal(result.deletes.length, count);await unchanged();
  });
  await test('confirmation fits desktop and phone layouts in light and dark themes', async () => {
    await go();
    for (const width of [1440, 900, 390, 320]) for (const theme of ['light', 'dark']) {
      await page.setViewportSize({ width, height: width === 1440 ? 700 : 900 });await selectTheme(page, theme);await open();
      const box = await dialog.boundingBox(),cancelBox = await cancel.boundingBox(),acceptBox = await accept.boundingBox();
      result.layouts.push({ width, theme, dialog: box, cancel: cancelBox, accept: acceptBox });
      assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= (width === 1440 ? 700 : 900));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.ok(cancelBox.x >= box.x && acceptBox.x + acceptBox.width <= box.x + box.width);
      if (process.env.SAVE_SCREENSHOTS && width === 1440) await dialog.screenshot({ path: `${output}/confirm-${theme}.png` });
      await cancel.click();await expect(dialog).toBeHidden();
    }
    await page.setViewportSize({ width: 1440, height: 900 });await selectTheme(page, 'system');await unchanged();
  });
  await test('phone users can open and cancel with touch', async () => {
    for (const width of [390, 320]) {
      const touch = await browser.newContext({ viewport: { width, height: 900 }, isMobile: true, hasTouch: true });
      try {
        await authenticateContext(touch, base);const p = await touch.newPage();watch(p);await p.goto(base + '/settings');await p.locator('#settings-form').waitFor();
        const count = result.deletes.length;await p.locator(`[data-remove-source="${source.id}"]`).tap();await expect(p.locator('#confirm-dialog')).toBeVisible();
        await p.locator('#confirm-cancel').tap();await expect(p.locator('#confirm-dialog')).toBeHidden();assert.equal(result.deletes.length, count);
      } finally { await touch.close(); }
    }
  });
  await test('explicit confirmation archives exactly the selected source and preserves records and media', async () => {
    await go();const before = await get('/status'),clips = await get('/clips?limit=200'),files = await get('/files?limit=200'),tasks = await get('/tasks?limit=200');
    const clip = clips.items.find(c => c.camera === 'A');assert.ok(clip);
    const hash = async () => { const r = await context.request.get(base + `/api/clips/${clip.id}/download`);assert.ok(r.ok());return createHash('sha256').update(await r.body()).digest('hex'); };
    const mediaHash = await hash(),count = result.deletes.length;
    await open();await accept.focus();await page.keyboard.press('Enter');await expect(dialog).toBeHidden();await expect(trigger(source.id)).toHaveCount(0);
    assert.deepEqual(result.deletes.slice(count), [`/api/sources/${source.id}`]);
    assert.deepEqual((await get('/status')).sources.map(s => s.id).sort(), before.sources.filter(s => s.id !== source.id).map(s => s.id).sort());
    assert.deepEqual((await get('/status')).stats, before.stats);assert.deepEqual(await get('/clips?limit=200'), clips);
    assert.deepEqual((await get('/files?limit=200')).items.map(f => f.id), files.items.map(f => f.id));assert.deepEqual(await get('/tasks?limit=200'), tasks);
    assert.equal(await hash(), mediaHash);
  }, true);
  await test('pending removal prevents duplicate submission and dismissal; failures can be retried', async () => {
    await go();const target = (await get('/status')).sources.find(s => s.camera === 'B');assert.ok(target);
    const match = `**/api/sources/${target.id}`;let seen,release,attempt = 0;
    const pending = new Promise(resolve => { seen = resolve; }),hold = new Promise(resolve => { release = resolve; });
    await page.route(match, async route => {
      if (route.request().method() !== 'DELETE' || attempt++) return route.continue();
      seen();await hold;await route.fulfill({ status: 503, contentType: 'application/json', headers: { 'x-personcut-test': 'expected-removal-failure' }, body: JSON.stringify({ detail: '来源暂时无法移除，请重试' }) });
    });
    try {
      const count = result.deletes.length;await open(target);await accept.dblclick();await pending;
      await expect(dialog).toHaveAttribute('aria-busy', 'true');await expect(accept).toBeDisabled();await expect(cancel).toBeDisabled();await expect(page.locator('#confirm-close')).toBeDisabled();
      await page.keyboard.press('Escape');await page.mouse.click(2, 2);await expect(dialog).toBeVisible();assert.equal(result.deletes.length, count + 1);
      release();await expect(page.locator('#confirm-error')).toHaveText('来源暂时无法移除，请重试');await expect(accept).toBeEnabled();
      await expect(dialog).toHaveAttribute('aria-busy', 'false');assert.ok((await get('/status')).sources.some(s => s.id === target.id));
      await accept.click();await expect(dialog).toBeHidden();assert.equal(result.deletes.length, count + 2);assert.ok(!(await get('/status')).sources.some(s => s.id === target.id));
    } finally { release();await page.unroute(match); }
  }, true);
  await test('session expiry dismisses a pending confirmation and permits login without removal', async () => {
    await go();const target = (await get('/status')).sources[0];assert.ok(target);const count = result.deletes.length;await open(target);
    await context.clearCookies();await expect(page.locator('#login')).toBeVisible();await expect(dialog).toBeHidden();await expect(page.locator('#login [name=password]')).toBeFocused();
    assert.equal(result.deletes.length, count);await page.locator('#login [name=password]').fill(process.env.TEST_PASSWORD);
    await page.getByRole('button', { name: '进入工作空间', exact: true }).click();await expect(page.locator('#app-shell')).toBeVisible();await trigger(target.id).waitFor();
    assert.ok((await get('/status')).sources.some(s => s.id === target.id));
  }, true);
  await test('source names with markup are shown as text in the confirmation', async () => {
    const name = '入口 <img src=x onerror=alert(1)> & <b>测试</b>';
    const r = await context.request.post(base + '/api/sources', { data: { name, camera: 'UI', path: '/recordings/UI', enabled: false, recursive: true, rules: null } });assert.ok(r.ok());
    const target = await r.json();await go();await open(target);await expect(page.locator('#confirm-source-name')).toHaveText(name);assert.equal(await dialog.locator('img,b').count(), 0);
    await cancel.click();await open(target);await accept.click();await expect(dialog).toBeHidden();assert.ok(!(await get('/status')).sources.some(s => s.id === target.id));
  }, true);
  result.passed = result.cases.length > 0 && result.cases.every(c => c.passed) && !result.errors.length && !result.nativeDialogs.length && !result.http5xx.length && (!readOnly || !result.deletes.length);
  await writeFile(output + '/ui-result.json', JSON.stringify(result, null, 2) + '\n');assert.ok(result.passed, 'confirmation dialog acceptance failed');
} finally { await browser.close(); }
