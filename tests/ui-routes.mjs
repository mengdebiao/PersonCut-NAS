import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { launchBrowser, authenticateContext } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/path-routes';
await mkdir(output, { recursive: true });
const browser = await launchBrowser();
const context = await browser.newContext();
context.setDefaultTimeout(10000);
await authenticateContext(context, base);
const page = await context.newPage();
const errors = [], cases = [];
page.on('pageerror', error => errors.push(error.message));

async function visiblePage(path, name) {
  await page.locator('#app-shell').waitFor({ state: 'visible' });
  await page.locator(name === 'clips' ? '#clip-query' : name === 'settings' ? '#settings-form' : '#file-query').waitFor();
  const url = new URL(page.url());
  assert.equal(url.pathname, path);
  assert.equal(url.hash, '', 'the address must contain no fragment');
  assert.equal(await page.locator(`[data-page=${name}]`).getAttribute('aria-current'), 'page');
  assert.equal(await page.locator('#' + name).isVisible(), true);
}

async function test(name, fn) {
  if (process.env.TEST_CASE_FILTER && !new RegExp(process.env.TEST_CASE_FILTER).test(name)) return;
  try {
    await fn();
    cases.push({ name, passed: true });
    console.log('PASS', name);
  } catch (error) {
    cases.push({ name, passed: false, error: error.stack });
    console.log('FAIL', name, error.message);
  }
}

try {
  for (const [path, name] of [['/', 'workbench'], ['/clips', 'clips'], ['/settings', 'settings']]) {
    await test(`direct ${path} access and refresh preserve the selected page`, async () => {
      const response = await page.goto(base + path);
      assert.equal(response.status(), 200);
      await visiblePage(path, name);
      const reload = await page.reload();
      assert.equal(reload.status(), 200);
      await visiblePage(path, name);
    });
  }
  await test('navigation uses clean paths and back/forward without duplicate history entries', async () => {
    await page.goto(base + '/');
    await visiblePage('/', 'workbench');
    await page.locator('[data-page=clips]').click();
    await visiblePage('/clips', 'clips');
    await page.locator('[data-page=settings]').click();
    await visiblePage('/settings', 'settings');
    await page.locator('[data-page=settings]').click();
    await page.goBack();
    await visiblePage('/clips', 'clips');
    await page.goBack();
    await visiblePage('/', 'workbench');
    await page.goForward();
    await visiblePage('/clips', 'clips');
    await page.goForward();
    await visiblePage('/settings', 'settings');
  });
  for (const [hash, path] of [['workbench', '/'], ['clips', '/clips'], ['settings', '/settings']]) {
    await test(`legacy ${hash} bookmarks convert to a clean address`, async () => {
      await page.goto('about:blank');
      await page.goto(base + '/#' + hash);
      await visiblePage(path, hash);
      await page.reload();
      await visiblePage(path, hash);
    });
  }
  await test('legacy conversion retains query parameters', async () => {
    await page.goto(base + '/?source=bookmark#clips');
    await visiblePage('/clips', 'clips');
    assert.equal(new URL(page.url()).search, '?source=bookmark');
  });
  await test('unsaved rule edits survive history navigation without changing the database', async () => {
    await page.goto(base + '/settings');
    await visiblePage('/settings', 'settings');
    const before = await context.request.get(base + '/api/settings').then(r => r.json());
    const value = before.confidence === .35 ? '0.4' : '0.35';
    await page.locator('#settings-form [name=confidence]').fill(value);
    await page.locator('[data-page=clips]').click();
    await visiblePage('/clips', 'clips');
    await page.goBack();
    await visiblePage('/settings', 'settings');
    assert.equal(await page.locator('#settings-form [name=confidence]').inputValue(), value);
    const after = await context.request.get(base + '/api/settings').then(r => r.json());
    assert.equal(after.confidence, before.confidence);
  });
  if (process.env.TEST_PASSWORD) {
    await test('login and session recovery preserve the bookmarked path', async () => {
      const privateContext = await browser.newContext();
      try {
        const privatePage = await privateContext.newPage();
        await privatePage.goto(base + '/#clips');
        await privatePage.locator('#login').waitFor({ state: 'visible' });
        assert.equal(new URL(privatePage.url()).pathname, '/clips');
        assert.equal(new URL(privatePage.url()).hash, '');
        const login = async () => {
          await privatePage.locator('#login [name=password]').fill(process.env.TEST_PASSWORD);
          await privatePage.getByRole('button', { name: '进入工作空间', exact: true }).click();
          await privatePage.locator('#clip-query').waitFor();
          assert.equal(new URL(privatePage.url()).pathname, '/clips');
          assert.equal(new URL(privatePage.url()).hash, '');
        };
        await login();
        await privateContext.clearCookies();
        await privatePage.locator('#login').waitFor({ state: 'visible' });
        assert.equal((await privateContext.request.get(base + '/api/status')).status(), 401);
        await login();
      } finally {
        await privateContext.close();
      }
    });
  }
  assert.deepEqual(errors, []);
  const result = { browser: process.env.TEST_BROWSER || 'webkit', version: browser.version(),
    selection: process.env.TEST_CASE_FILTER || null, passed: cases.length > 0 && cases.every(c => c.passed), cases, errors };
  await writeFile(output + '/ui-result.json', JSON.stringify(result, null, 2) + '\n');
  assert.ok(result.passed, 'path routing regression failed');
} finally {
  await browser.close();
}
