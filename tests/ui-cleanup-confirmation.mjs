import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { expect as playwrightExpect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const readOnly = process.env.TEST_READ_ONLY === '1' || !process.env.TEST_PASSWORD;
assert.ok(readOnly || new URL(base).port !== '8090', 'Saving cleanup requires an isolated fixture');
const output = process.env.SCREENSHOT_DIR || 'validation/private/cleanup-confirmation/browser';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const expect = playwrightExpect.configure({ timeout: 10000 });
const result = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(), readOnly, cases: [], layouts: [], nativeDialogs: [], writes: [], errors: [] };
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  context.setDefaultTimeout(10000);await authenticateContext(context, base);
  function watch(page) {
    page.on('pageerror', e => result.errors.push(e.message));
    page.on('dialog', async d => { result.nativeDialogs.push(d.type());await d.dismiss(); });
    page.on('request', r => { if (r.method() === 'PUT' && new URL(r.url()).pathname === '/api/settings') result.writes.push(r.postDataJSON()); });
  }
  const page = await context.newPage();watch(page);
  const settings = async () => (await context.request.get(base + '/api/settings')).json();
  const before = await settings();assert.equal(before.delete_originals, false);
  const toggle = () => page.getByRole('checkbox', { name: '成功处理后清理原片', exact: true });
  const dialog = page.locator('#cleanup-confirm-dialog'),cancel = page.locator('#cleanup-confirm-cancel'),accept = page.locator('#cleanup-confirm-accept'),ack = page.locator('#cleanup-confirm-ack');
  async function go() { await page.goto(base + '/settings');await page.locator('#settings-form').waitFor();await expect(toggle()).not.toBeChecked(); }
  async function open() { await toggle().click();await expect(dialog).toBeVisible({ timeout: 1500 });await expect(toggle()).not.toBeChecked(); }
  async function unchanged() { assert.deepEqual(await settings(), before);assert.equal(result.writes.length, 0); }
  async function test(name, fn, mutates = false) {
    if (readOnly && mutates || process.env.TEST_CASE_FILTER && !new RegExp(process.env.TEST_CASE_FILTER).test(name)) return;
    try { await fn();result.cases.push({ name, passed: true });console.log('PASS', name); }
    catch (error) { result.cases.push({ name, passed: false, error: error.stack });console.log('FAIL', name, error.message); }
  }
  await test('opening cleanup requires a warning and leaves the switch off', async () => {
    await go();await open();await expect(dialog).toHaveAttribute('role', 'alertdialog');
    const text = await dialog.innerText();
    for (const message of ['永久删除', '未检测到所选目标', '整段删除', '漏检', '无法在应用内恢复', '新任务', '保存规则']) assert.ok(text.includes(message), message);
    await expect(cancel).toBeFocused();await expect(accept).toBeDisabled();await expect(ack).not.toBeChecked();
    assert.deepEqual(result.nativeDialogs, []);await cancel.click();await expect(dialog).toBeHidden();await expect(toggle()).not.toBeChecked();await unchanged();
  });
  await test('cancel Escape close and default Enter keep cleanup disabled', async () => {
    await go();
    for (const method of ['cancel', 'Escape', 'close', 'Enter']) {
      await open();
      if (method === 'cancel') await cancel.click();
      else if (method === 'close') await page.locator('#cleanup-confirm-close').click();
      else await page.keyboard.press(method);
      await expect(dialog).toBeHidden();await expect(toggle()).not.toBeChecked();await expect(toggle()).toBeFocused();
    }
    await unchanged();
  });
  await test('backdrop keeps the warning and acknowledgement without enabling cleanup', async () => {
    await go();await open();await page.mouse.click(2, 2);
    await expect(dialog).toBeVisible();await expect(accept).toBeDisabled();
    await ack.check();await page.mouse.click(2, 2);
    await expect(dialog).toBeVisible();await expect(ack).toBeChecked();await expect(accept).toBeEnabled();
    await expect(toggle()).not.toBeChecked();await unchanged();
    await cancel.click();await expect(dialog).toBeHidden();await expect(toggle()).not.toBeChecked();
  });
  await test('acknowledgement gates confirmation and keyboard focus stays in the dialog', async () => {
    await go();await open();
    for (const key of ['Tab', 'Tab', 'Tab', 'Shift+Tab', 'Shift+Tab']) {
      await page.keyboard.press(key);assert.ok(await dialog.evaluate(d => d.contains(document.activeElement)));
    }
    await ack.check();await expect(accept).toBeEnabled();await ack.uncheck();await expect(accept).toBeDisabled();
    await cancel.click();await unchanged();
  });
  await test('polling preserves the warning and other drafts and pending confirmation prevents saving', async () => {
    await go();await page.locator('[name=confidence]').fill('0.35');await open();
    await page.waitForTimeout(3100);await expect(dialog).toBeVisible();await expect(toggle()).not.toBeChecked();
    await page.evaluate(() => document.querySelector('#settings-form').requestSubmit());
    await page.waitForTimeout(200);await expect(dialog).toBeVisible();await unchanged();
    await cancel.click();await expect(page.locator('[name=confidence]')).toHaveValue('0.35');
    await expect(page.locator('#settings-save-state')).toHaveText('有未保存的更改');
  });
  await test('explicit acknowledgement enables only a draft and reopening always asks again', async () => {
    await go();await open();await ack.check();await accept.click();await expect(dialog).toBeHidden();await expect(toggle()).toBeChecked();
    await expect(page.locator('#settings-save-state')).toHaveText('有未保存的更改');await unchanged();
    await page.waitForTimeout(3000);await page.locator('[data-page=clips]').click();await page.locator('#clip-query').waitFor();
    await page.locator('[data-page=settings]').click();await page.locator('#settings-form').waitFor();await expect(toggle()).toBeChecked();
    await toggle().uncheck();await expect(dialog).toBeHidden();await open();await expect(ack).not.toBeChecked();await expect(accept).toBeDisabled();
    await cancel.click();await expect(toggle()).not.toBeChecked();await unchanged();
  }, true);
  await test('warning and acknowledgement fit desktop phone and both themes', async () => {
    await go();
    for (const width of [1440, 900, 390, 320]) for (const theme of ['light', 'dark']) {
      await page.setViewportSize({ width, height: width === 1440 ? 700 : 900 });await selectTheme(page, theme);await open();
      const box = await dialog.boundingBox(),button = await accept.boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= (width === 1440 ? 700 : 900));
      assert.ok(button.x >= box.x && button.x + button.width <= box.x + box.width);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      result.layouts.push({ width, theme });
      if (width === 1440 && theme === 'dark') { await ack.check();await expect(accept).toBeEnabled(); }
      if (width === 1440 && theme === 'dark' || width === 390 && theme === 'light') await page.screenshot({ path: `${output}/warning-${width}-${theme}.png` });
      await cancel.click();
    }
    await page.setViewportSize({ width: 1440, height: 900 });await unchanged();
  });
  await test('touch opening and cancelling never changes saved cleanup', async () => {
    for (const width of [390, 320]) {
      const touch = await browser.newContext({ viewport: { width, height: 900 }, isMobile: true, hasTouch: true });
      try {
        await authenticateContext(touch, base);const p = await touch.newPage();watch(p);await p.goto(base + '/settings');await p.locator('#settings-form').waitFor();
        await p.getByRole('checkbox', { name: '成功处理后清理原片', exact: true }).tap();await expect(p.locator('#cleanup-confirm-dialog')).toBeVisible();
        await p.locator('#cleanup-confirm-cancel').tap();await expect(p.locator('#cleanup-confirm-dialog')).toBeHidden();
        await expect(p.getByRole('checkbox', { name: '成功处理后清理原片', exact: true })).not.toBeChecked();
      } finally { await touch.close(); }
    }
    await unchanged();
  });
  await test('only confirmed and explicitly saved cleanup persists and disabling does not warn', async () => {
    await go();await open();await ack.check();await accept.click();
    const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/settings' && r.request().method() === 'PUT');
    try {
      await page.getByRole('button', { name: '保存规则', exact: true }).click();assert.ok((await response).ok());
      assert.equal((await settings()).delete_originals, true);await page.reload();await page.locator('#settings-form').waitFor();await expect(toggle()).toBeChecked();
      await toggle().uncheck();await expect(dialog).toBeHidden();
      const disabled = page.waitForResponse(r => new URL(r.url()).pathname === '/api/settings' && r.request().method() === 'PUT');
      await page.getByRole('button', { name: '保存规则', exact: true }).click();assert.ok((await disabled).ok());assert.equal((await settings()).delete_originals, false);
    } finally { assert.ok((await context.request.put(base + '/api/settings', { data: before })).ok()); }
  }, true);
  await test('session expiry closes a pending warning without enabling cleanup', async () => {
    await go();const count = result.writes.length;await open();await context.clearCookies();
    await expect(page.locator('#login')).toBeVisible();await expect(dialog).toBeHidden();await expect(page.locator('#login [name=password]')).toBeFocused();
    assert.equal(result.writes.length, count);await authenticateContext(context, base);await go();assert.deepEqual(await settings(), before);
  }, true);
  await test('an expired enabling draft needs new acknowledgement and cancel clears it across navigation', async () => {
    await go();const count = result.writes.length;await open();await ack.check();await accept.click();await expect(toggle()).toBeChecked();
    await context.clearCookies();await expect(page.locator('#login')).toBeVisible();
    await page.locator('#login [name=password]').fill(process.env.TEST_PASSWORD);
    await page.getByRole('button', { name: '进入工作空间', exact: true }).click();await page.locator('#settings-form').waitFor();
    await page.getByRole('button', { name: '保存规则', exact: true }).click();await expect(dialog).toBeVisible();await expect(toggle()).not.toBeChecked();
    await expect(ack).not.toBeChecked();await expect(accept).toBeDisabled();await cancel.click();
    await page.locator('[data-page=clips]').click();await page.locator('#clip-query').waitFor();
    await page.locator('[data-page=settings]').click();await page.locator('#settings-form').waitFor();
    await page.waitForTimeout(3000);await expect(toggle()).not.toBeChecked();
    assert.equal(result.writes.length, count);assert.deepEqual(await settings(), before);
  }, true);
  await test('live API rejects old clients and requires a strict one-time enabling acknowledgement', async () => {
    const put = data => context.request.put(base + '/api/settings', { data });
    try {
      for (const extra of [{}, { confirm_delete_originals: false }]) {
        const rejected = await put({ ...before, delete_originals: true, ...extra });assert.equal(rejected.status(), 400);
        assert.ok((await rejected.json()).detail.includes('确认'));assert.deepEqual(await settings(), before);
      }
      assert.equal((await put({ ...before, delete_originals: true, confirm_delete_originals: 'true' })).status(), 422);
      assert.equal((await put({ ...before, delete_originals: true, confirm_delete_originals: true })).status(), 200);
      assert.equal((await settings()).delete_originals, true);assert.ok(!Object.hasOwn(await settings(), 'confirm_delete_originals'));
      assert.equal((await put({ ...before, delete_originals: true, confidence: 0.35 })).status(), 200);
      assert.equal((await put(before)).status(), 200);
      assert.equal((await put({ ...before, delete_originals: true })).status(), 400);
    } finally { assert.ok((await put(before)).ok()); }
    assert.deepEqual(await settings(), before);
  }, true);
  result.passed = result.cases.length > 0 && result.cases.every(c => c.passed) && !result.nativeDialogs.length && !result.errors.length && (!readOnly || !result.writes.length);
  await writeFile(output + '/result.json', JSON.stringify(result, null, 2) + '\n');assert.ok(result.passed, 'Cleanup confirmation acceptance failed');
} finally { await browser.close(); }
