import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { expect as playwrightExpect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/number-controls';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const expect = playwrightExpect.configure({ timeout: 10000 });
const result = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(), cases: [], layouts: [], errors: [], http5xx: [] };
const fields = [
  ['sample_fps', 1, 1.2, .2, 2], ['confidence', .3, .35, .05, .95],
  ['review_seconds', 5, 6, 0, 15], ['probe_seconds', 10, 11, 0, 120],
  ['before_seconds', 3, 3.5, 0, 30], ['after_seconds', 3, 3.1, .1, 30],
  ['merge_seconds', 20, 20.5, 0, 60], ['scan_seconds', 30, 31, 5, 3600],
  ['stable_seconds', 60, 61, 5, 3600], ['cleanup_delay_minutes', 60, 61, 1, 10080], ['nms_iou', .45, .5, .1, .9],
];
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
  context.setDefaultTimeout(10000);
  await authenticateContext(context, base);
  const page = await context.newPage();
  page.on('pageerror', error => result.errors.push(error.message));
  page.on('response', r => { if (r.status() >= 500) result.http5xx.push(new URL(r.url()).pathname); });
  if (process.env.TEST_LOCAL_ASSETS) await page.route('**/assets/*', async route => {
    const name = new URL(route.request().url()).pathname.split('/').at(-1);
    const types = { css: 'text/css', js: 'text/javascript', svg: 'image/svg+xml' };
    await route.fulfill({ body: await readFile('personcut/static/' + name), contentType: types[name.split('.').at(-1)] });
  });
  const response = await context.request.get(base + '/api/status');assert.ok(response.ok());
  const saved = (await response.json()).settings;
  const input = name => page.locator(`[name="${name}"]`);
  const button = (name, delta) => input(name).locator('xpath=ancestor::*[contains(@class,"number-control")]').locator(`[data-number-step="${delta}"]`);
  async function go() {
    await page.goto(base + '/settings');await page.locator('#settings-form').waitFor();
    await page.locator('.advanced-rule').evaluate(n => { n.open = true; });
  }
  async function test(name, fn) {
    try { await fn();result.cases.push({ name, passed: true });console.log('PASS', name); }
    catch (error) { result.cases.push({ name, passed: false, error: error.stack });console.log('FAIL', name, error.message); }
  }
  await test('all number fields align when focused at desktop/mobile sizes and with mixed base CSS', async () => {
    await go();assert.equal(await page.locator('#settings-form input[type=number]').count(), 11);
    const baseCss = await context.request.get(base + '/assets/style.css').then(r => r.text());
    for (const mixed of [false, true]) {
      const style = mixed ? await page.addStyleTag({ content: baseCss.replaceAll(':not([type=radio])', '') }) : null;
      try {
        for (const width of [1440, 390, 320]) for (const theme of ['light', 'dark']) {
          await page.setViewportSize({ width, height: 1100 });await selectTheme(page, theme);
          assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
          for (const [name] of fields) {
            await input(name).focus();
            const geometry = await input(name).evaluate(n => {
              const wrap = n.closest('.number-control'),unit = wrap.querySelector('.number-unit') || wrap.querySelector('span');
              const a = n.getBoundingClientRect(),b = wrap.getBoundingClientRect(),c = unit.getBoundingClientRect();
              return { marginTop: getComputedStyle(n).marginTop, centerOffset: a.y+a.height/2-b.y-b.height/2,
                unitOffset: c.y+c.height/2-b.y-b.height/2, textAlign: getComputedStyle(n).textAlign,
                appearance: getComputedStyle(n).appearance, inside: a.x >= b.x && a.right <= b.right,
                buttonCount: wrap.querySelectorAll('[data-number-step]').length };
            });
            result.layouts.push({ mixed, width, theme, name, ...geometry });
            assert.ok(Math.abs(geometry.centerOffset) < 1, `${name} displaced ${geometry.centerOffset}px`);
            assert.ok(Math.abs(geometry.unitOffset) < 1, `${name} unit displaced`);
            assert.equal(geometry.marginTop, '0px');assert.equal(geometry.textAlign, 'center');
            assert.equal(geometry.appearance, 'textfield');assert.equal(geometry.buttonCount, 2);assert.ok(geometry.inside);
          }
          if (process.env.SAVE_SCREENSHOTS && !mixed && theme === 'light' && width !== 320) {
            await input('scan_seconds').focus();
            await input('scan_seconds').locator('xpath=ancestor::*[contains(@class,"number-grid")]').screenshot({ path: `${output}/controls-${width}.png` });
          }
        }
      } finally { if (style) await style.evaluate(n => n.remove()); }
    }
  });
  await test('custom buttons change every field by its actual decimal step and disable at bounds', async () => {
    await go();
    for (const [name, start, next, min, max] of fields) {
      await input(name).fill(String(start));await button(name, 1).click();await expect(input(name)).toHaveValue(String(next));
      await button(name, -1).click();await expect(input(name)).toHaveValue(String(start));
      await input(name).fill(String(min));await expect(button(name, -1)).toBeDisabled();await expect(button(name, 1)).toBeEnabled();
      await input(name).fill(String(max));await expect(button(name, 1)).toBeDisabled();await expect(button(name, -1)).toBeEnabled();
      await input(name).fill(String(start));
    }
    await expect(page.locator('#settings-save-state')).toHaveText('有未保存的更改');
  });
  await test('keyboard steps, empty input and native validation remain usable', async () => {
    await go();await input('scan_seconds').fill('30');await page.keyboard.press('ArrowUp');await expect(input('scan_seconds')).toHaveValue('31');
    await page.keyboard.press('ArrowDown');await expect(input('scan_seconds')).toHaveValue('30');
    await button('scan_seconds', 1).focus();await page.keyboard.press('Space');await expect(input('scan_seconds')).toHaveValue('31');
    await input('scan_seconds').fill('');assert.equal(await input('scan_seconds').evaluate(n => n.validity.valueMissing), true);
    await button('scan_seconds', 1).click();await expect(input('scan_seconds')).toHaveValue('5');
    await input('scan_seconds').fill('3601');assert.equal(await input('scan_seconds').evaluate(n => n.validity.rangeOverflow), true);
    await input('confidence').fill('0.32');assert.equal(await input('confidence').evaluate(n => n.validity.stepMismatch), true);
    await button('confidence', 1).click();await expect(input('confidence')).toHaveValue('0.35');
    await input('scan_seconds').fill('30');assert.equal(await page.locator('#settings-form').evaluate(n => n.checkValidity()), true);
  });
  await test('reset recalculates buttons and stepped drafts survive polling and navigation', async () => {
    await go();await input('scan_seconds').fill('5');await input('merge_seconds').fill('60');
    await expect(button('scan_seconds', -1)).toBeDisabled();await expect(button('merge_seconds', 1)).toBeDisabled();
    await page.locator('#reset-rules').click();await expect(input('scan_seconds')).toHaveValue('30');await expect(input('merge_seconds')).toHaveValue('20');
    await expect(button('scan_seconds', -1)).toBeEnabled();await expect(button('merge_seconds', 1)).toBeEnabled();
    await input('confidence').fill('0.3');await button('confidence', 1).click();await page.waitForTimeout(5250);
    await expect(input('confidence')).toHaveValue('0.35');
    await page.getByRole('button', { name: '目标片段', exact: true }).click();await page.locator('#clip-day').waitFor();
    await page.getByRole('button', { name: '录像设置', exact: true }).click();await page.locator('#settings-form').waitFor();
    await expect(input('confidence')).toHaveValue('0.35');await expect(button('confidence', 1)).toBeEnabled();
  });
  if (process.env.TEST_CONTAINER) await test('saving a stepped value persists after reload in the isolated fixture', async () => {
    try {
      const response = page.waitForResponse(r => r.request().method() === 'PUT' && new URL(r.url()).pathname === '/api/settings');
      await page.getByRole('button', { name: '保存规则', exact: true }).click();assert.ok((await response).ok());
      await page.reload();await page.locator('#settings-form').waitFor();await expect(input('confidence')).toHaveValue('0.35');
    } finally { assert.ok((await context.request.put(base + '/api/settings', { data: saved })).ok()); }
  });
  const after = await context.request.get(base + '/api/status').then(r => r.json());assert.deepEqual(after.settings, saved);
  result.passed = result.cases.every(c => c.passed) && !result.errors.length && !result.http5xx.length;
  await writeFile(output + '/ui-result.json', JSON.stringify(result, null, 2) + '\n');
  assert.ok(result.passed, 'number control acceptance failed');
} finally { await browser.close(); }
