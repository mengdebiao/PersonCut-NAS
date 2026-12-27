import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { expect as playwrightExpect } from '@playwright/test';
import { launchBrowser, authenticateContext } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/theme-menu';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const expect = playwrightExpect.configure({ timeout: 10000 });
const result = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(), cases: [], layouts: [], errors: [], writes: [], http5xx: [] };
async function prepareContext(context) {
  context.setDefaultTimeout(10000);await authenticateContext(context, base);
  if (process.env.TEST_LOCAL_ASSETS) await context.route('**/assets/*', async route => {
    const name = new URL(route.request().url()).pathname.split('/').at(-1);
    const types = { css: 'text/css', js: 'text/javascript', svg: 'image/svg+xml' };
    await route.fulfill({ body: await readFile('personcut/static/' + name), contentType: types[name.split('.').at(-1)] });
  });
  if (process.env.TEST_LOCAL_ASSETS) await context.route(base + '/**', async route => {
    if (route.request().resourceType() === 'document') {
      await route.fulfill({ body: await readFile('personcut/static/index.html'), contentType: 'text/html' });
    } else await route.fallback();
  });
  context.on('page', page => {
    page.on('pageerror', error => result.errors.push(error.message));
    page.on('response', r => { if (r.status() >= 500) result.http5xx.push(new URL(r.url()).pathname); });
    page.on('request', r => { if (!['GET', 'HEAD'].includes(r.method())) result.writes.push(new URL(r.url()).pathname); });
  });
}
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 }, colorScheme: 'light' });
  await prepareContext(context);
  const page = await context.newPage();
  const trigger = page.locator('#theme'),menu = page.locator('#theme-menu');
  const option = value => page.locator(`[data-theme="${value}"]`);
  const labels = { light: '明亮模式', dark: '暗黑模式', system: '跟随系统' };
  const saved = await context.request.get(base + '/api/status').then(r => r.json());
  async function go() { await page.goto(base + '/settings');await page.locator('#settings-form').waitFor(); }
  async function choose(value) {
    await trigger.click();await expect(menu).toBeVisible();await option(value).click();await expect(menu).toBeHidden();
    await expect(trigger).toHaveAttribute('aria-label', new RegExp(labels[value]));
  }
  async function test(name, fn) {
    if (process.env.TEST_CASE_FILTER && !new RegExp(process.env.TEST_CASE_FILTER).test(name)) return;
    try { await fn();result.cases.push({ name, passed: true });console.log('PASS', name); }
    catch (error) { result.cases.push({ name, passed: false, error: error.stack });console.log('FAIL', name, error.message); }
  }
  await test('hover exposes icon-only theme options and pointer can enter and leave the menu', async () => {
    await go();await expect(menu).toBeHidden();await trigger.hover();await expect(menu).toBeVisible();
    await expect(trigger).toHaveAttribute('aria-expanded', 'true');
    assert.equal((await trigger.textContent()).trim(), '');assert.equal(await trigger.locator('svg').count(), 1);
    assert.equal(await page.locator('.sidebar-tools select').count(), 0);
    await option('light').hover();await expect(menu).toBeVisible();
    await page.mouse.move(1000, 0);await expect(menu).toBeHidden();await expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });
  await test('three modes update the icon, selected option and persisted preference', async () => {
    await go();
    for (const value of ['dark', 'light', 'system']) {
      await choose(value);assert.equal(await page.evaluate(() => localStorage.getItem('personcut-theme')), value);
      await page.reload();await page.locator('#settings-form').waitFor();await expect(trigger).toHaveAttribute('aria-label', new RegExp(labels[value]));
      await trigger.hover();await expect(option(value)).toHaveAttribute('aria-checked', 'true');
      assert.equal(await page.locator('[data-theme][aria-checked=true]').count(), 1);
      assert.equal(await page.evaluate(() => document.documentElement.classList.contains('dark')), value === 'dark');
      await page.mouse.move(1000, 0);await expect(menu).toBeHidden();
    }
  });
  await test('system mode follows operating-system changes while explicit modes remain selected', async () => {
    await go();await choose('system');await page.emulateMedia({ colorScheme: 'dark' });
    await expect(page.locator('html')).toHaveClass(/dark/);await expect(trigger).toHaveAttribute('aria-label', /跟随系统.*暗黑/);
    await page.emulateMedia({ colorScheme: 'light' });await expect(page.locator('html')).not.toHaveClass(/dark/);
    await choose('light');await page.emulateMedia({ colorScheme: 'dark' });await expect(page.locator('html')).not.toHaveClass(/dark/);
    await choose('dark');await page.emulateMedia({ colorScheme: 'light' });await expect(page.locator('html')).toHaveClass(/dark/);
    await choose('system');
  });
  await test('click pins the menu and outside clicks or a second trigger click dismiss it', async () => {
    await go();await trigger.click();await expect(menu).toBeVisible();await page.mouse.move(1000, 0);await expect(menu).toBeVisible();
    await page.locator('#page-title').click();await expect(menu).toBeHidden();
    await trigger.click();await expect(menu).toBeVisible();await trigger.click();await expect(menu).toBeHidden();
    await page.waitForTimeout(250);await expect(menu).toBeHidden();
  });
  await test('keyboard selection, arrows, Home/End, Escape and Tab work without trapping focus', async () => {
    await go();await trigger.focus();await page.keyboard.press('Enter');await expect(menu).toBeVisible();await expect(option('system')).toBeFocused();
    await page.keyboard.press('Home');await expect(option('light')).toBeFocused();await page.keyboard.press('ArrowDown');await expect(option('dark')).toBeFocused();
    await page.keyboard.press('End');await expect(option('system')).toBeFocused();await page.keyboard.press('ArrowDown');await expect(option('light')).toBeFocused();
    await page.keyboard.press('ArrowUp');await expect(option('system')).toBeFocused();await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();await expect(trigger).toBeFocused();
    await page.keyboard.press('ArrowDown');await expect(option('light')).toBeFocused();await page.keyboard.press('Space');
    await expect(menu).toBeHidden();await expect(trigger).toHaveAttribute('aria-label', /明亮模式/);
    await page.keyboard.press('ArrowUp');await expect(option('system')).toBeFocused();await page.keyboard.press('Tab');await expect(menu).toBeHidden();
    await choose('system');
  });
  await test('sidebar and popover fit wide, compact and phone layouts in light/dark modes', async () => {
    await go();
    for (const width of [1440, 900, 390, 320]) for (const value of ['light', 'dark']) {
      await page.setViewportSize({ width, height: width === 1440 ? 700 : 1100 });await choose(value);await trigger.hover();await expect(menu).toBeVisible();
      const box = await menu.boundingBox(),button = await trigger.boundingBox();
      result.layouts.push({ width, mode: value, menu: box, trigger: button });
      assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= (width === 1440 ? 700 : 1100), JSON.stringify({ width, mode: value, menu: box }));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.ok(width > 720 ? box.y + box.height <= button.y : box.y >= button.y + button.height);
      if (process.env.SAVE_SCREENSHOTS && width === 1440) {
        const sidebar = await page.locator('.sidebar').boundingBox(),height = Math.min(250, sidebar.height);
        await page.screenshot({ path: `${output}/sidebar-${value}.png`, clip: { x: sidebar.x, y: sidebar.y + sidebar.height - height, width: sidebar.width, height } });
      }
      await page.mouse.move(width-1, 0);await expect(menu).toBeHidden();
    }
    await page.setViewportSize({ width: 1440, height: 1100 });await choose('system');
  });
  await test('theme changes preserve current rule drafts and server configuration', async () => {
    await go();await page.locator('[name=confidence]').fill('0.35');await choose('dark');await choose('light');
    await expect(page.locator('[name=confidence]')).toHaveValue('0.35');await expect(page.locator('#settings-save-state')).toHaveText('有未保存的更改');
    assert.deepEqual((await context.request.get(base + '/api/status').then(r => r.json())).settings, saved.settings);
    await choose('system');
  });
  await test('touch users can tap the icon and select an option on phone layouts', async () => {
    for (const width of [390, 320]) {
      const touch = await browser.newContext({ viewport: { width, height: 900 }, isMobile: true, hasTouch: true });
      try {
        await prepareContext(touch);const p = await touch.newPage();await p.goto(base + '/');await p.locator('#workbench .overview').waitFor();
        await expect(p.locator('#theme-menu')).toBeHidden();await p.locator('#theme').tap();await expect(p.locator('#theme-menu')).toBeVisible();
        await p.locator('[data-theme=dark]').tap();await expect(p.locator('#theme-menu')).toBeHidden();await expect(p.locator('html')).toHaveClass(/dark/);
        assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      } finally { await touch.close(); }
    }
  });
  result.passed = result.cases.every(c => c.passed) && !result.errors.length && !result.http5xx.length && !result.writes.length;
  await writeFile(output + '/ui-result.json', JSON.stringify(result, null, 2) + '\n');assert.ok(result.passed, 'theme menu acceptance failed');
} finally { await browser.close(); }
