import { expect as playwrightExpect } from '@playwright/test';
import assert from 'node:assert/strict';
import { createHash, createHmac } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { launchBrowser, confirmSourceRemoval } from './browser.mjs';

const base = process.env.TEST_URL;
const password = process.env.TEST_PASSWORD;
assert.ok(base && password, 'Use an isolated password-protected fixture server');
assert.notEqual(new URL(base).port, '8090', 'Do not run mutating flow tests against production');
const work = process.env.TEST_WORK_DIR || 'validation/private/ui-flow-work';
const output = process.env.SCREENSHOT_DIR || 'validation/private/ui-flows';
const manifest = JSON.parse(await readFile(work + '/manifest.json', 'utf8'));
await mkdir(output, { recursive: true });
const expect = playwrightExpect.configure({ timeout: 10000 });
let browser = await launchBrowser();
let context, page;
const cases = [], pageErrors = [], serverErrors = [];
const report = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(),
  selection: process.env.TEST_CASE_FILTER || null,
  fixtureCounts: Object.fromEntries(Object.entries(manifest).map(([k, v]) => [k, v.length])), cases, pageErrors, serverErrors };

function watch(p) {
  p.on('pageerror', error => pageErrors.push(error.message));
  p.on('response', r => { if (r.status() >= 500) serverErrors.push({ path: new URL(r.url()).pathname, status: r.status() }); });
  return p;
}
async function newContext() {
  context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  context.setDefaultTimeout(10000);
  page = watch(await context.newPage());
}
async function request(path, method = 'GET', data) {
  const response = await context.request.fetch(base + '/api' + path, { method, data });
  assert.ok(response.ok(), `${method} ${path}: ${response.status()}`);
  return response.json();
}
async function login(p = page, value = password) {
  await p.locator('#login').waitFor({ state: 'visible' });
  await p.locator('#login [name=password]').fill(value);
  await p.getByRole('button', { name: '进入工作空间', exact: true }).click();
  if (value === password) await p.locator('#app-shell').waitFor({ state: 'visible' });
  else await expect(p.locator('#login-error')).toContainText('访问密码不正确');
}
async function go(name) {
  await page.goto(base + '/');
  await page.reload();
  await page.waitForFunction(() => !document.querySelector('#login').hidden || !document.querySelector('#app-shell').hidden);
  if (await page.locator('#login').isVisible()) await login();
  await page.locator('#app-shell').waitFor({ state: 'visible' });
  await expect(page.locator('[data-select]')).toHaveCount(20);
  if (name !== 'workbench') await page.locator(`[data-page=${name}]`).click();
  await page.locator(name === 'workbench' ? '#file-query' : name === 'clips' ? '#clip-query' : '#settings-form').waitFor();
  if (name === 'clips') await expect(page.locator('[data-play]')).toHaveCount(24);
}
const ids = selector => page.locator(selector).evaluateAll(nodes => nodes.map(n => n.dataset.select || n.dataset.play || n.dataset.task));
const sameSet = (actual, expected) => assert.deepEqual([...actual].sort(), [...expected].sort());
const pager = kind => page.locator(`[data-pager=${kind}][data-delta="1"]`);
async function clickFetch(locator, path, predicate = () => true) {
  const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api' + path && predicate(new URL(r.url())));
  const [r] = await Promise.all([response, locator.click()]);
  await r.finished();
  if (['/files', '/tasks', '/clips'].includes(path)) {
    const data = await r.json(), url = new URL(r.url());
    const offset = Number(url.searchParams.get('offset') || 0);
    const limit = Number(url.searchParams.get('limit'));
    const kind = { '/files': 'file', '/tasks': 'task', '/clips': 'clip' }[path];
    const counter = pager(kind).locator('..').locator('..');
    await expect(counter).toContainText(`共 ${data.total} 项`);
    if (data.total) await expect(counter).toContainText(`${offset + 1}–${Math.min(offset + limit, data.total)}`);
  }
}
async function searchFiles(query) {
  await page.locator('#file-query').fill(query);
  await clickFetch(page.locator('#search-files'), '/files', u => u.searchParams.get('q') === query && u.searchParams.get('offset') === '0');
}
async function clipFilter(camera = '', day = '', query = '') {
  await page.locator('#clip-camera').selectOption(camera);
  await page.locator('#clip-day').fill(day);
  await page.locator('#clip-query').fill(query);
  await clickFetch(page.locator('#search-clips'), '/clips', u => u.searchParams.get('camera') === camera && u.searchParams.get('q') === query && (u.searchParams.get('day') || '') === day && u.searchParams.get('offset') === '0');
}
async function collectPages(kind, selector, expectedCount) {
  const result = [], limit = { file: 20, task: 15, clip: 24 }[kind];
  for (let offset = 0; offset < Math.max(1, expectedCount); offset += limit) {
    await expect(pager(kind).locator('..').locator('..')).toContainText(`共 ${expectedCount} 项`);
    await expect(pager(kind).locator('..').locator('..')).toContainText(expectedCount ? `${offset + 1}–${Math.min(offset + limit, expectedCount)}` : '共 0 项');
    await expect.poll(() => page.locator(selector).count()).toBe(Math.max(0, Math.min(limit, expectedCount - offset)));
    result.push(...await ids(selector));
    if (offset + limit >= expectedCount) { await expect(pager(kind)).toBeDisabled(); break; }
    await clickFetch(pager(kind), '/' + { file: 'files', task: 'tasks', clip: 'clips' }[kind], u => u.searchParams.get('offset') === String(offset + limit));
  }
  assert.equal(new Set(result).size, expectedCount, 'pages contain no repeated or skipped IDs');
  return result;
}
async function taskFilter(status) {
  const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/tasks' && new URL(r.url()).searchParams.get('status') === status);
  const [r] = await Promise.all([response, page.locator('#task-filter').selectOption(status)]);
  await r.finished();
  const total = (await request('/tasks?limit=200&status=' + status)).total;
  await expect.poll(() => page.locator('[data-task]').count()).toBe(Math.min(15, total));
}
async function expiredCookie() {
  const key = await readFile(work + '/data/session.key');
  const expires = String(Math.floor(Date.now() / 1000) - 60);
  const signature = createHmac('sha256', key).update(expires + createHash('sha256').update(password).digest('hex')).digest('hex');
  await context.addCookies([{ name: 'personcut_session', value: expires + '.' + signature, url: base,
    httpOnly: true, sameSite: 'Strict', expires: Math.floor(Date.now() / 1000) + 3600 }]);
}
async function test(name, fn) {
  if (process.env.TEST_CASE_FILTER && !new RegExp(process.env.TEST_CASE_FILTER).test(name)) return;
  const started = Date.now();
  try {
    const detail = await fn();
    cases.push({ name, passed: true, seconds: (Date.now() - started) / 1000, detail });
    console.log('PASS', name);
  } catch (error) {
    cases.push({ name, passed: false, seconds: (Date.now() - started) / 1000, error: error.stack });
    await page.screenshot({ path: output + `/failure-${cases.length}.png`, fullPage: true }).catch(() => {});
    console.log('FAIL', name, error.message);
  }
  await writeFile(output + '/ui-result.json', JSON.stringify(report, null, 2));
}

try {
  await newContext();
  await test('browser login, wrong password, cookie protection, reload and logout', async () => {
    await page.goto(base);
    assert.equal((await context.request.get(base + '/api/status')).status(), 401);
    assert.equal((await context.request.get(base + '/api/clips/' + manifest.clips[0].id + '/video')).status(), 401);
    await login(page, 'incorrect-fixture-password');
    await login();
    await page.locator('#file-query').waitFor();
    const cookie = (await context.cookies()).find(c => c.name === 'personcut_session');
    assert.ok(cookie.httpOnly && cookie.sameSite === 'Strict');
    assert.ok(cookie.expires > Date.now() / 1000 + 6 * 86400);
    assert.ok(!(await page.evaluate(() => document.cookie)).includes('personcut_session'));
    await page.reload();
    await page.locator('#file-query').waitFor();
    await page.locator('#logout').click();
    await page.locator('#login').waitFor({ state: 'visible' });
    assert.equal((await context.request.get(base + '/api/status')).status(), 401);
    await login();
  });
  await test('recording pagination visits four pages without duplicates', async () => {
    await go('workbench');
    await expect(page.locator('[data-pager=file][data-delta="-1"]')).toBeDisabled();
    sameSet(await collectPages('file', '[data-select]', manifest.files.length), manifest.files.map(f => f.id));
    for (let offset = 40; offset >= 0; offset -= 20) {
      await clickFetch(page.locator('[data-pager=file][data-delta="-1"]'), '/files', u => u.searchParams.get('offset') === String(offset));
    }
    await expect(page.locator('[data-pager=file][data-delta="-1"]')).toBeDisabled();
  });
  await test('recording text search, Enter, filtered pagination and empty results', async () => {
    await go('workbench');
    const expected = manifest.files.filter(f => f.relative_path.includes('事件'));
    await page.locator('#file-query').fill('事件');
    await page.locator('#file-query').press('Enter');
    sameSet(await collectPages('file', '[data-select]', expected.length), expected.map(f => f.id));
    await searchFiles('没有这个录像');
    await expect(page.locator('[data-select]')).toHaveCount(0);
    await expect(page.locator('#workbench .empty').first()).toBeVisible();
    await expect(pager('file')).toBeDisabled();
    await searchFiles('');
    await expect(page.locator('[data-select]')).toHaveCount(20);
  });
  await test('search treats underscore and percent as literal filename characters', async () => {
    await go('workbench');
    for (const query of ['literal_needle', '%&<中文>']) {
      await searchFiles(query);
      const expected = manifest.files.filter(f => f.relative_path.includes(query)).map(f => f.id);
      await expect.poll(() => ids('[data-select]')).toEqual(expected);
    }
    await go('clips');
    await clipFilter('', '', 'literal_needle');
    sameSet(await ids('[data-play]'), manifest.clips.filter(c => c.name.includes('literal_needle') || c.source_file.includes('literal_needle')).map(c => c.id));
  });
  await test('clip pagination visits all 54 entries across three pages', async () => {
    await go('clips');
    sameSet(await collectPages('clip', '[data-play]', manifest.clips.length), manifest.clips.map(c => c.id));
  });
  await test('camera/date/text combinations, midnight intersection and reset', async () => {
    await go('clips');
    await clickFetch(pager('clip'), '/clips', u => u.searchParams.get('offset') === '24');
    const combinations = [['A', '', '事件'], ['B', '', '事件'], ['A', '2026-12-26', ''],
      ['A', '2026-12-27', '事件'], ['B', '2026-12-28', '静态'], ['', '2026-12-26', '事件'],
      ['', '2026-12-27', '跨天'], ['', '2026-12-26', '跨天'], ['', '2026-12-28', '跨天'],
      ['A', '2026-12-25', ''], ['A', '', '不存在'], ['', '2026-12-29', '']];
    for (const [camera, day, query] of combinations) {
      await clipFilter(camera, day, query);
      const next = day ? new Date(Date.parse(day + 'T00:00:00Z') + 86400000).toISOString().slice(0, 10) : '';
      const expected = manifest.clips.filter(c => (!camera || c.camera === camera) && (!day || c.start_at < next + 'T00:00:00.000' && c.end_at > day + 'T00:00:00.000') && (!query || c.name.includes(query) || c.source_file.includes(query)));
      await expect.poll(async () => (await ids('[data-play]')).sort()).toEqual(expected.map(c => c.id).sort());
      await expect(page.locator('[data-pager=clip][data-delta="-1"]')).toBeDisabled();
    }
    for (const [day, wanted] of [['2026-12-26', 'midnight-end-fixture'], ['2026-12-27', 'midnight-start-fixture']]) {
      await clipFilter('A', day, '午夜边界');
      sameSet(await ids('[data-play]'), [wanted]);
    }
    await clickFetch(page.locator('#clear-clips'), '/clips', u => !u.searchParams.get('q') && !u.searchParams.get('camera') && !u.searchParams.get('day'));
    await expect(page.locator('[data-play]')).toHaveCount(24);
    await expect(page.locator('#clip-day')).toHaveValue('');
    return { combinations: combinations.length, exactMidnightBoundaries: 2 };
  });
  await test('Chrome video playback, seeking, Escape and named download', async () => {
    await go('clips');
    await clipFilter('A', '2026-12-27', '跨天');
    await page.locator('[data-play]').click();
    await page.waitForFunction(() => document.querySelector('#player').readyState >= 1);
    await page.locator('#player').evaluate(v => { v.muted = true; return v.play(); });
    await page.waitForFunction(() => document.querySelector('#player').currentTime > .3);
    const duration = await page.locator('#player').evaluate(v => v.duration);
    assert.ok(duration > 0);
    await page.locator('#player').evaluate(v => { v.currentTime = Math.min(v.duration / 2, 2); });
    await page.waitForFunction(() => document.querySelector('#player').currentTime > .8);
    await page.keyboard.press('Escape');
    await expect(page.locator('#player-dialog')).not.toBeVisible();
    await expect(page.locator('#player')).not.toHaveAttribute('src', /video/);
    const downloadPromise = page.waitForEvent('download');
    await page.locator('.clip-info a').click();
    const download = await downloadPromise;
    assert.equal(download.suggestedFilename(), 'A_跨天事件.mp4');
    assert.equal(await download.failure(), null);
    const actual = createHash('sha256').update(await readFile(await download.path())).digest('hex');
    const expected = createHash('sha256').update(await readFile(work + '/storage/clips/fixture.mp4')).digest('hex');
    assert.equal(actual, expected);
    return { duration, downloadedBytesMatch: true };
  });
  await test('task pagination and all seeded status filters', async () => {
    await go('workbench');
    sameSet(await collectPages('task', '[data-task]', manifest.tasks.length), manifest.tasks.map(t => t.id));
    for (const status of ['completed', 'failed', 'cancelled', 'queued', 'retrying', 'running']) {
      await taskFilter(status);
      const expected = manifest.tasks.filter(t => t.status === status);
      sameSet(await collectPages('task', '[data-task]', expected.length), expected.map(t => t.id));
    }
  });
  await test('task details show the original file and persisted rule snapshot', async () => {
    await go('workbench');
    await taskFilter('completed');
    const id = (await ids('[data-task]'))[0];
    await page.locator(`[data-task="${id}"]`).click();
    await expect(page.locator('#player-title')).toHaveText('任务详情');
    const task = manifest.tasks.find(t => t.id === id);
    await expect(page.locator('#player-detail')).toContainText(task.snapshot.relative_path);
    assert.deepEqual(JSON.parse(await page.locator('.details-pre').first().textContent()), task.rules);
    await page.locator('#close-player').click();
  });
  await test('selected processing mode survives a background refresh', async () => {
    await go('workbench');
    await page.locator('#queue-mode').selectOption('fine');
    await page.locator('#page-title').click();
    await page.waitForTimeout(3500);
    await expect(page.locator('#queue-mode')).toHaveValue('fine');
  });
  await test('failed-task retry in the browser resets attempts and preserves its rule snapshot', async () => {
    await go('workbench');
    await taskFilter('failed');
    const id = (await ids('[data-task]'))[0];
    const before = await request('/tasks/' + id);
    await page.locator(`[data-retry="${id}"]`).click();
    await expect.poll(async () => (await request('/tasks/' + id)).status).toBe('queued');
    const after = await request('/tasks/' + id);
    assert.equal(after.attempts, 0);
    assert.equal(after.error, null);
    assert.deepEqual(after.rules, before.rules);
    await taskFilter('queued');
    await page.locator(`[data-cancel="${id}"]`).click();
    await expect.poll(async () => (await request('/tasks/' + id)).status).toBe('cancelled');
  });
  await test('select-all skips offline files and supports clearing a page', async () => {
    await go('workbench');
    await clickFetch(pager('file'), '/files', u => u.searchParams.get('offset') === '20');
    await page.locator('#select-all').check();
    const enabled = await page.locator('[data-select]:not(:disabled)').count();
    const disabled = await page.locator('[data-select]:disabled').count();
    assert.equal(disabled, 1);
    await expect(page.locator('#queue-selected')).toHaveText(`处理所选 (${enabled})`);
    await page.locator('#select-all').uncheck();
    await expect(page.locator('#queue-selected')).toBeDisabled();
  });
  let bulk = [];
  await test('cross-page bulk queue preserves selected IDs and explicit mode; duplicate queue is suppressed', async () => {
    await go('workbench');
    const first = (await ids('[data-select]')).slice(0, 2);
    for (const id of first) await page.locator(`[data-select="${id}"]`).check();
    await clickFetch(pager('file'), '/files', u => u.searchParams.get('offset') === '20');
    const third = (await ids('[data-select]'))[0];
    await page.locator(`[data-select="${third}"]`).check();
    await expect(page.locator('#queue-selected')).toHaveText('处理所选 (3)');
    await page.locator('#queue-mode').selectOption('fine');
    const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/queue' && r.request().method() === 'POST');
    await page.locator('#queue-selected').click();
    const result = await (await response).json();
    sameSet(result.items.map(i => i.file_id), [...first, third]);
    assert.ok(result.items.every(i => i.task_id && !i.error));
    bulk = result.items.map(i => i.task_id);
    for (const id of bulk) { const t = await request('/tasks/' + id); assert.equal(t.status, 'queued'); assert.equal(t.rules.mode, 'fine'); }
    await expect(page.locator('#queue-selected')).toBeDisabled();
    await page.reload();
    await page.locator('#file-query').waitFor();
    await searchFiles(manifest.files.find(f => f.id === first[0]).relative_path);
    await page.locator('[data-select]').check();
    await page.locator('#queue-selected').click();
    await expect(page.locator('#toast')).toContainText('0 个任务已入队');
    assert.equal((await request('/tasks?limit=200')).total, manifest.tasks.length + 3);
  });
  await test('cancel and retry through the task UI persist after reload', async () => {
    assert.equal(bulk.length, 3);
    await go('workbench');
    await taskFilter('queued');
    await page.locator(`[data-cancel="${bulk[0]}"]`).click();
    await expect.poll(async () => (await request('/tasks/' + bulk[0])).status).toBe('cancelled');
    await taskFilter('cancelled');
    await page.locator(`[data-retry="${bulk[0]}"]`).click();
    await expect.poll(async () => (await request('/tasks/' + bulk[0])).status).toBe('queued');
    await page.reload();
    await page.locator('#file-query').waitFor();
    await taskFilter('queued');
    await expect(page.locator(`[data-cancel="${bulk[0]}"]`)).toBeVisible();
    for (const id of bulk) {
      await page.locator(`[data-cancel="${id}"]`).click();
      await expect.poll(async () => (await request('/tasks/' + id)).status).toBe('cancelled');
    }
  });
  await test('expired signed session requires login and denies API and video access', async () => {
    await go('settings');
    await expiredCookie();
    await page.locator('#login').waitFor({ state: 'visible' });
    assert.equal((await context.request.get(base + '/api/status')).status(), 401);
    assert.equal((await context.request.get(base + '/api/clips/' + manifest.clips[0].id + '/video')).status(), 401);
    await login();
    await page.locator('#settings-form').waitFor();
    assert.equal((await request('/status')).stats.files, manifest.files.length - 1);
  });
  await test('session expiry dismisses an open modal so the login form remains usable', async () => {
    await go('settings');
    await page.locator('#add-source').click();
    await expect(page.locator('#source-dialog')).toBeVisible();
    await page.locator('#browse-source').click();
    await expect(page.locator('#browse-dialog')).toBeVisible();
    await expiredCookie();
    await page.locator('#login').waitFor({ state: 'visible' });
    await expect(page.locator('#source-dialog')).not.toBeVisible();
    await expect(page.locator('#browse-dialog')).not.toBeVisible();
    await login();
    await page.locator('#settings-form').waitFor();
  });
  await test('server restart preserves the signed browser session and reconnects', async () => {
    assert.equal(process.env.TEST_CONTAINER, 'personcut-nas-ui-flows');
    await go('settings');
    const before = (await context.cookies()).find(c => c.name === 'personcut_session').value;
    execFileSync('docker', ['--context', 'desktop-linux', 'restart', process.env.TEST_CONTAINER], { timeout: 30000, stdio: 'pipe' });
    await expect.poll(async () => { try { return (await request('/auth')).authenticated; } catch { return false; } }, { timeout: 30000 }).toBe(true);
    await expect(page.locator('#connection-text')).toHaveText('服务已连接');
    await page.reload();
    await page.locator('#settings-form').waitFor();
    await expect(page.locator('#login')).not.toBeVisible();
    assert.equal((await context.cookies()).find(c => c.name === 'personcut_session').value, before);
  });
  await test('logout in a second tab invalidates the first tab and its open player', async () => {
    await go('clips');
    await page.locator('[data-play]').first().click();
    const other = watch(await context.newPage());
    await other.goto(base);
    await other.locator('#logout').click();
    await page.locator('#login').waitFor({ state: 'visible' });
    await expect(page.locator('#player-dialog')).not.toBeVisible();
    await login();
    await page.locator('#clip-query').waitFor();
    await other.close();
  });
  await test('network interruption reports disconnection and recovers without reload', async () => {
    await go('settings');
    await context.setOffline(true);
    await expect(page.locator('#connection-text')).toHaveText('连接已中断');
    await context.setOffline(false);
    await expect(page.locator('#connection-text')).toHaveText('服务已连接');
    await expect(page.locator('#app-shell')).toBeVisible();
  });
  await test('Chrome source directory browsing, create, edit and remove', async () => {
    await go('settings');
    await page.locator('#add-source').click();
    const form = page.locator('#source-form');
    await form.locator('[name=name]').fill('Chrome 浏览流程');
    await form.locator('[name=camera]').fill('UI');
    await page.locator('#browse-source').click();
    await page.locator('[data-browse="/recordings"]').click();
    await page.locator('[data-browse="/recordings/UI"]').click();
    await page.locator('#choose-directory').click();
    await expect(form.locator('[name=path]')).toHaveValue('/recordings/UI');
    await form.locator('[name=enabled]').uncheck();
    await page.getByRole('button', { name: '保存来源', exact: true }).click();
    const item = page.locator('.source-item').filter({ hasText: 'Chrome 浏览流程' });
    await expect(item).toBeVisible();
    await item.getByRole('button', { name: '编辑', exact: true }).click();
    await form.locator('[name=source_mode]').selectOption('fine');
    await page.getByRole('button', { name: '保存来源', exact: true }).click();
    await expect(item).toContainText('精细筛查');
    await item.getByRole('button', { name: '移除', exact: true }).click();
    await confirmSourceRemoval(page);
    await expect(item).toHaveCount(0);
  });
  await test('manual scan and live processing controls; no processing is owned by the browser', async () => {
    await go('workbench');
    // Remove only fixture queue leftovers before allowing the real worker to run.
    for (const t of (await request('/tasks?limit=200')).items) {
      if (['queued', 'retrying'].includes(t.status)) await request('/tasks/' + t.id + '/cancel', 'POST');
    }
    await page.locator('#scan-now').click();
    await expect(page.locator('#toast')).toContainText('扫描');
    for (const t of (await request('/tasks?limit=200')).items) {
      if (['queued', 'retrying'].includes(t.status)) await request('/tasks/' + t.id + '/cancel', 'POST');
    }
    await searchFiles('LIVE_POS');
    const positiveFile = manifest.files.find(f => f.relative_path.includes('LIVE_POS'));
    await page.locator(`[data-select="${positiveFile.id}"]`).check();
    const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/queue' && r.request().method() === 'POST');
    await page.locator('#queue-selected').click();
    const id = (await (await response).json()).items[0].task_id;
    assert.ok(id);
    await page.locator('#toggle-pause').click();
    await expect.poll(async () => { const t = await request('/tasks/' + id); return t.status === 'running' && t.frames >= 2; }, { timeout: 90000 }).toBe(true);
    await page.locator('#toggle-pause').click();
    await expect.poll(async () => (await request('/tasks/' + id)).status).toBe('queued');
    await expect(page.locator('#toggle-pause')).toHaveText('继续处理');
    await page.locator('#toggle-pause').click();
    await expect.poll(async () => (await request('/tasks/' + id)).status, { timeout: 120000 }).toBe('completed');
    const task = await request('/tasks/' + id);
    assert.ok(task.target_frames > 0 && task.analysis.segments.length > 0);
    await taskFilter('completed');
    await page.locator(`[data-task="${id}"]`).click();
    await expect(page.locator('#player-detail')).toContainText('人物采样时间点');
    await page.locator('#close-player').click();
    await page.locator('#toggle-pause').click();
    const clipCount = (await request('/clips?camera=LIVE')).total;
    await searchFiles('LIVE_POS');
    await page.locator(`[data-select="${positiveFile.id}"]`).check();
    await page.locator('#queue-mode').selectOption('fine');
    const cancelResponse = page.waitForResponse(r => new URL(r.url()).pathname === '/api/queue' && r.request().method() === 'POST');
    const [cancelQueued] = await Promise.all([cancelResponse, page.locator('#queue-selected').click()]);
    const cancelId = (await cancelQueued.json()).items[0].task_id;
    await page.locator('#toggle-pause').click();
    await expect.poll(async () => { const t = await request('/tasks/' + cancelId); return t.status === 'running' && t.frames >= 2; }, { timeout: 90000 }).toBe(true);
    await taskFilter('running');
    await page.locator(`[data-cancel="${cancelId}"]`).click();
    await expect.poll(async () => (await request('/tasks/' + cancelId)).status).toBe('cancelled');
    assert.equal((await request('/clips?camera=LIVE')).total, clipCount, 'a cancelled running task publishes no replacement');
    await page.locator('#toggle-pause').click();
    await expect(page.locator('#toggle-pause')).toHaveText('继续处理');
    await searchFiles('LIVE_NEG');
    const negativeFile = manifest.files.find(f => f.relative_path.includes('LIVE_NEG'));
    await page.locator(`[data-select="${negativeFile.id}"]`).check();
    await page.locator('#queue-mode').selectOption('fine');
    const nextResponse = page.waitForResponse(r => new URL(r.url()).pathname === '/api/queue' && r.request().method() === 'POST');
    await page.locator('#queue-selected').click();
    const nextId = (await (await nextResponse).json()).items[0].task_id;
    await page.locator('#toggle-pause').click();
    assert.notEqual((await request('/tasks/' + nextId)).status, 'completed');
    const cookieHeader = (await context.cookies()).map(c => c.name + '=' + c.value).join('; ');
    await browser.close();
    let completed;
    for (let attempt = 0; attempt < 120; attempt++) {
      const response = await fetch(base + '/api/tasks/' + nextId, { headers: { Cookie: cookieHeader } });
      const task = await response.json();
      if (task.status === 'completed') { completed = task; break; }
      await new Promise(resolve => setTimeout(resolve, 500));
    }
    browser = await launchBrowser();
    await newContext();
    await page.goto(base);
    await login();
    assert.ok(completed, 'task completes after the entire Chrome process is closed');
    assert.equal(completed.rules.mode, 'fine');
    assert.equal(completed.frames, completed.reviewed_frames);
    await request('/control', 'POST', { paused: true });
    return { realSmartTask: id, realFineTask: nextId, runningTaskCancelled: cancelId, browserClosedDuringProcessing: true };
  });
  assert.deepEqual(pageErrors, []);
  assert.deepEqual(serverErrors, []);
  report.passed = cases.every(c => c.passed);
  await page.screenshot({ path: output + '/final.png', fullPage: true });
  await writeFile(output + '/ui-result.json', JSON.stringify(report, null, 2));
  assert.ok(report.passed, `${cases.filter(c => !c.passed).length} browser flow cases failed`);
  console.log(`Browser flows passed: ${cases.length} cases`);
} finally {
  await context?.setOffline(false).catch(() => {});
  await browser.close();
}
