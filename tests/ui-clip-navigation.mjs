import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { expect as playwrightExpect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/clip-navigation';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const context = await browser.newContext({ viewport: { width: 1440, height: 1100 } });
context.setDefaultTimeout(10000);
await authenticateContext(context, base);
const page = await context.newPage();
const expect = playwrightExpect.configure({ timeout: 10000 });
const result = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(), cases: [], errors: [], http5xx: [] };
page.on('pageerror', e => result.errors.push(e.message));
page.on('response', r => { if (r.status() >= 500) result.http5xx.push(new URL(r.url()).pathname); });
const response = await context.request.get(base + '/api/clips?limit=200&order=desc');
assert.ok(response.ok());
const all = (await response.json()).items;
assert.ok(all.length >= 2, 'use at least two existing clips');
const sorted = (items, order) => [...items].sort((a, b) => {
  const n = a.start_at < b.start_at ? -1 : a.start_at > b.start_at ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  return order === 'asc' ? n : -n;
});
const descending = sorted(all, 'desc');
const ids = () => page.locator('[data-play]').evaluateAll(nodes => nodes.map(n => n.dataset.play));
async function clickResponse(locator, path, predicate = () => true) {
  const ready = page.waitForResponse(r => new URL(r.url()).pathname === path && predicate(new URL(r.url())));
  await locator.click();
  assert.ok((await ready).ok());
}
async function go() {
  await page.goto(base + '/clips');
  await page.locator('#search-clips').waitFor();
  await expect.poll(ids).toEqual(descending.slice(0, 24).map(c => c.id));
}
async function open(clip, index, total) {
  await page.locator(`[data-play="${clip.id}"]`).click();
  await expect(page.locator('#player-title')).toHaveText(clip.name);
  await expect(page.locator('#player-position')).toHaveText(`第 ${index+1} / ${total} 个`);
  await expect(page.locator('#player')).toHaveAttribute('src', `/api/clips/${clip.id}/video`);
  await expect(page.locator('#player-detail a')).toHaveAttribute('href', `/api/clips/${clip.id}/download`);
}
async function move(direction, clip, index, total) {
  await clickResponse(page.locator(direction === 'next' ? '#next-clip' : '#previous-clip'), `/api/clips/${clip.id}/navigation`);
  await expect(page.locator('#player-title')).toHaveText(clip.name);
  await expect(page.locator('#player-position')).toHaveText(`第 ${index+1} / ${total} 个`);
  await expect(page.locator('#player')).toHaveAttribute('src', `/api/clips/${clip.id}/video`);
  await expect(page.locator('#player-detail a')).toHaveAttribute('href', `/api/clips/${clip.id}/download`);
  await expect(page.locator('#player-dialog')).toBeVisible();
}
async function test(name, fn) {
  try { const detail = await fn(); result.cases.push({ name, passed: true, detail }); console.log('PASS', name); }
  catch (error) { result.cases.push({ name, passed: false, error: error.stack }); console.log('FAIL', name, error.message); }
}
try {
  await test('default newest-first and one-click oldest-first reset pagination', async () => {
    await go();
    await expect(page.locator('#toggle-clip-order')).toHaveText('⇅ 最新在前');
    if (all.length > 24) await clickResponse(page.locator('[data-pager=clip][data-delta="1"]'), '/api/clips', u => u.searchParams.get('offset') === '24');
    await clickResponse(page.locator('#toggle-clip-order'), '/api/clips', u => u.searchParams.get('order') === 'asc');
    await expect.poll(ids).toEqual(sorted(all, 'asc').slice(0, 24).map(c => c.id));
    await expect(page.locator('[data-pager=clip][data-delta="-1"]')).toBeDisabled();
    await expect(page.locator('#toggle-clip-order')).toHaveText('⇅ 最旧在前');
    await clickResponse(page.locator('#toggle-clip-order'), '/api/clips', u => u.searchParams.get('order') === 'desc');
    await expect.poll(ids).toEqual(descending.slice(0, 24).map(c => c.id));
  });
  await test('filter combinations survive sorting and govern dialog navigation', async () => {
    await go();
    const clip = all.find(c => c.source_file.includes('事件')) || all[0];
    const camera = clip.camera, day = clip.start_at.slice(0, 10), query = clip.source_file.includes('事件') ? '事件' : '';
    await page.locator('#clip-camera').selectOption(camera);await page.locator('#clip-day').fill(day);await page.locator('#clip-query').fill(query);
    await clickResponse(page.locator('#search-clips'), '/api/clips', u => u.searchParams.get('camera') === camera && u.searchParams.get('day') === day);
    await clickResponse(page.locator('#toggle-clip-order'), '/api/clips', u => u.searchParams.get('order') === 'asc');
    const expectedResponse = await context.request.get(base + '/api/clips?' + new URLSearchParams({ camera, day, q: query, order: 'asc', limit: '200' }));
    const wanted = (await expectedResponse.json()).items;
    await expect.poll(ids).toEqual(wanted.slice(0, 24).map(c => c.id));
    await expect(page.locator('#clip-camera')).toHaveValue(camera);await expect(page.locator('#clip-day')).toHaveValue(day);await expect(page.locator('#clip-query')).toHaveValue(query);
    await open(wanted[0], 0, wanted.length);
    await expect(page.locator('#previous-clip')).toBeDisabled();
    if (wanted.length > 1) {
      await move('next', wanted[1], 1, wanted.length);
      assert.equal(await page.locator('#player').evaluate(v => v.paused), true);
    }
    await page.keyboard.press('Escape');
    await expect(page.locator('#player')).not.toHaveAttribute('src', /video/);
    return { matches: wanted.length };
  });
  await test('next and previous switch real videos without closing the dialog', async () => {
    await go();await open(descending[0], 0, all.length);
    await expect(page.locator('#previous-clip')).toBeDisabled();
    await page.waitForFunction(() => document.querySelector('#player').readyState >= 1);
    await page.locator('#player').evaluate(v => { v.muted = true; return v.play(); });
    await page.waitForFunction(() => document.querySelector('#player').currentTime > .2);
    await move('next', descending[1], 1, all.length);
    await page.waitForFunction(() => document.querySelector('#player').currentTime > .2);
    assert.equal(await page.locator('#player').evaluate(v => v.paused), false);
    await move('previous', descending[0], 0, all.length);
    await page.locator('#close-player').click();await expect(page.locator('#player-navigation')).toBeHidden();
  });
  await test('next and previous cross the 24-item page boundary', async () => {
    if (all.length <= 24) return { productionOnly: true, count: all.length };
    await go();await open(descending[23], 23, all.length);
    await move('next', descending[24], 24, all.length);await move('previous', descending[23], 23, all.length);
    await expect.poll(ids).toEqual(descending.slice(0, 24).map(c => c.id));
    await page.locator('#close-player').click();
  });
  await test('last clip, one-result and empty-result boundaries', async () => {
    await go();
    for (let offset = 24; offset < all.length; offset += 24) await clickResponse(page.locator('[data-pager=clip][data-delta="1"]'), '/api/clips', u => u.searchParams.get('offset') === String(offset));
    await open(descending.at(-1), all.length-1, all.length);await expect(page.locator('#next-clip')).toBeDisabled();await page.locator('#close-player').click();
    await page.locator('#clip-query').fill(descending[0].name);await clickResponse(page.locator('#search-clips'), '/api/clips');
    await expect.poll(ids).toEqual([descending[0].id]);await open(descending[0], 0, 1);
    await expect(page.locator('#previous-clip')).toBeDisabled();await expect(page.locator('#next-clip')).toBeDisabled();await page.keyboard.press('Escape');
    await page.locator('#clip-query').fill('__missing_navigation_clip__');await clickResponse(page.locator('#search-clips'), '/api/clips');await expect.poll(ids).toEqual([]);
    await clickResponse(page.locator('#toggle-clip-order'), '/api/clips', u => u.searchParams.get('order') === 'asc');await expect.poll(ids).toEqual([]);
    await clickResponse(page.locator('#clear-clips'), '/api/clips', u => u.searchParams.get('order') === 'desc' && !u.searchParams.get('q'));
    await expect.poll(ids).toEqual(descending.slice(0, 24).map(c => c.id));
  });
  await test('closing a pending switch prevents stale responses from reopening the player', async () => {
    await go();await open(descending[0], 0, all.length);
    let release;const gate = new Promise(resolve => { release = resolve; });
    const match = url => url.pathname === `/api/clips/${descending[1].id}/navigation`;
    let calls = 0;
    await page.route(match, async route => { calls++;await gate;await route.continue(); });
    try {
      await page.locator('#next-clip').click();await expect.poll(() => calls).toBe(1);
      await expect(page.locator('#next-clip')).toBeDisabled();await page.locator('#next-clip').dispatchEvent('click');assert.equal(calls, 1);
      await page.keyboard.press('Escape');await expect(page.locator('#player-dialog')).toBeHidden();
      const completed = page.waitForResponse(r => match(new URL(r.url())));release();await completed;
      await page.waitForTimeout(100);await expect(page.locator('#player-dialog')).toBeHidden();await expect(page.locator('#player')).not.toHaveAttribute('src', /video/);
    } finally { release();await page.unroute(match); }
  });
  await test('a failed switch preserves the current clip and allows retry', async () => {
    await go();await open(descending[0], 0, all.length);
    const match = url => url.pathname === `/api/clips/${descending[1].id}/navigation`;
    await page.route(match, route => route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: '片段暂不可用' }) }));
    try {
      await page.locator('#next-clip').click();
      await expect(page.locator('#toast')).toHaveText('片段暂不可用');
      await expect(page.locator('#player-dialog')).toBeVisible();
      await expect(page.locator('#player')).toHaveAttribute('src', `/api/clips/${descending[0].id}/video`);
      await expect(page.locator('#player-position')).toHaveText(`第 1 / ${all.length} 个`);
      await expect(page.locator('#next-clip')).toBeEnabled();
    } finally { await page.unroute(match); }
    await move('next', descending[1], 1, all.length);await page.locator('#close-player').click();
  });
  await test('task details hide clip navigation controls', async () => {
    await page.goto(base + '/');await page.locator('[data-task]').first().waitFor();await page.locator('[data-task]').first().click();
    await expect(page.locator('#player-title')).toHaveText('任务详情');await expect(page.locator('#player-navigation')).toBeHidden();await page.locator('#close-player').click();
  });
  await test('desktop/mobile light/dark toolbar and player controls fit', async () => {
    for (const width of [1440, 390, 320]) for (const theme of ['light', 'dark']) {
      await page.setViewportSize({ width, height: 1100 });await go();await selectTheme(page, theme);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await open(descending[0], 0, all.length);
      for (const selector of ['#player-dialog', '#previous-clip', '#next-clip']) {
        const box = await page.locator(selector).boundingBox();assert.ok(box.x >= 0 && box.x + box.width <= width);
      }
      if (process.env.SAVE_SCREENSHOTS && theme === 'light' && width !== 320) await page.locator('#player-dialog').screenshot({ path: `${output}/player-${width}.png` });
      await page.locator('#close-player').click();
    }
    return { layouts: 6 };
  });
  assert.equal(new URL(page.url()).hash, '');
  result.passed = result.cases.every(c => c.passed) && !result.errors.length && !result.http5xx.length;result.clips = all.length;
  await writeFile(output + '/result.json', JSON.stringify(result, null, 2) + '\n');
  assert.ok(result.passed, 'clip navigation/sorting acceptance failed');
} finally { await browser.close(); }
