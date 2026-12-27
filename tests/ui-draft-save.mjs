import { launchBrowser, authenticateContext } from './browser.mjs';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const browser = await launchBrowser();
let releaseResponse;
try {
  const context = await browser.newContext();
  await authenticateContext(context, base);
  if (process.env.TEST_LOCAL_ASSETS) {
    await context.route('**/assets/app.js', async route => route.fulfill({ body: await readFile('personcut/static/app.js'), contentType: 'text/javascript' }));
  }
  let acceptRequest;
  const accepted = new Promise(resolve => { acceptRequest = resolve; });
  const release = new Promise(resolve => { releaseResponse = resolve; });
  await context.route('**/api/settings', async route => {
    if (route.request().method() !== 'PUT') return route.continue();
    const response = await route.fetch();
    assert.ok(response.ok());
    acceptRequest();
    await release;
    await route.fulfill({ response });
  });
  const page = await context.newPage();
  const saved = await context.request.get(base + '/api/status').then(r => r.json());
  await page.goto(base + '/settings');
  await page.locator('#settings-form').waitFor();
  console.log('Draft regression: form ready');
  await page.getByRole('button', { name: '保存规则', exact: true }).click();
  let deadline;
  try {
    await Promise.race([accepted, new Promise((_, reject) => { deadline = setTimeout(() => reject(Error('The rule save did not reach the backend')), 10000); })]);
  } finally { clearTimeout(deadline); }
  console.log('Draft regression: save accepted by backend');
  const next = saved.settings.confidence === .35 ? '0.4' : '0.35';
  await page.locator('#settings-form [name=confidence]').fill(next);
  releaseResponse();
  await page.getByRole('status').filter({ hasText: '处理规则已保存' }).waitFor();
  console.log('Draft regression: save response displayed');
  await page.waitForLoadState('networkidle', { timeout: 10000 });
  assert.equal(await page.locator('#settings-form [name=confidence]').inputValue(), next, 'an edit made while saving survives the save response');
  await page.getByRole('button', { name: '工作台', exact: true }).click();
  await page.locator('#workbench .overview').waitFor();
  await page.getByRole('button', { name: '录像设置', exact: true }).click();
  await page.locator('#settings-form').waitFor();
  assert.equal(await page.locator('#settings-form [name=confidence]').inputValue(), next, 'the newer draft survives navigation');
  const after = await context.request.get(base + '/api/status').then(r => r.json());
  assert.equal(after.settings.confidence, saved.settings.confidence, 'the newer edit remains unsaved');
  console.log('Draft save regression passed: newer edits survive save responses and navigation');
} finally {
  releaseResponse?.();
  await browser.close();
}
