import { webkit, chromium } from '@playwright/test';
import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { authenticateContext, selectTheme } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/screenshots-assets';
const localAssets = !!process.env.TEST_LOCAL_ASSETS;
const stylesheet = localAssets
  ? await readFile('personcut/static/style.css', 'utf8')
  : await fetch(base + '/assets/style.css').then(response => response.text());
// Reproduce the previous release's text-field rule in a browser with stale CSS.
const legacyStylesheet = stylesheet.replaceAll(':not([type=radio])', '');
const layouts = [];
const failures = [];
await mkdir(output, { recursive: true });

for (const engine of (process.env.TEST_BROWSERS || 'webkit').split(',')) {
  const browser = await (engine === 'chromium'
    ? chromium.launch({ channel: 'chrome', headless: true })
    : webkit.launch({ headless: true }));
  try {
    for (const cache of ['old-unversioned', 'mixed-stylesheets']) {
      const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
      await authenticateContext(context, base);
      const errors = [];
      await context.route('**/assets/*', async route => {
        const url = new URL(route.request().url());
        const name = url.pathname.split('/').at(-1);
        if (name === 'style.css' && (cache === 'mixed-stylesheets' || !url.search)) {
          return route.fulfill({ body: legacyStylesheet, contentType: 'text/css' });
        }
        if (!localAssets) return route.continue();
        const types = { css: 'text/css', js: 'text/javascript', svg: 'image/svg+xml' };
        return route.fulfill({ body: await readFile('personcut/static/' + name), contentType: types[name.split('.').at(-1)] });
      });
      const page = await context.newPage();
      page.on('pageerror', error => errors.push(error.message));
      await page.goto(base + '/settings');
      await page.locator('#settings-form').waitFor();
      const savedMode = await page.locator('[name=mode]:checked').inputValue();
      for (const width of [1440, 390, 320]) {
        await page.setViewportSize({ width, height: 1000 });
        for (const theme of ['light', 'dark']) {
          await selectTheme(page, theme);
          for (const mode of ['smart', 'fine']) {
            await page.locator('.mode-option').filter({ has: page.locator(`[value=${mode}]`) }).click();
            assert.equal(await page.locator(`[name=mode][value=${mode}]`).isChecked(), true);
            const controls = await page.locator('.mode-option input').evaluateAll(inputs => inputs.map(input => {
              const radio = input.getBoundingClientRect();
              const card = input.closest('label').getBoundingClientRect();
              const title = input.closest('label').querySelector('.mode-heading').getBoundingClientRect();
              return { mode: input.value, width: radio.width, height: radio.height,
                inside: radio.x >= card.x && radio.right <= card.right && radio.y >= card.y && radio.bottom <= card.bottom,
                overlapsTitle: radio.x < title.right - 20 && radio.right > title.x && radio.y < title.bottom && radio.bottom > title.y };
            }));
            const result = { engine, cache, width, theme, selected: mode, controls };
            layouts.push(result);
            for (const radio of controls) {
              if (radio.width < 14 || radio.width > 24 || radio.width !== radio.height || !radio.inside || radio.overlapsTitle) {
                failures.push(result);
                break;
              }
            }
          }
          await page.locator('.mode-option').filter({ has: page.locator(`[value=${savedMode}]`) }).click();
          await page.locator('.rule-section').first().screenshot({ path: `${output}/${engine}-${cache}-${width}-${theme}.png` });
        }
      }
      assert.deepEqual(errors, []);
      await context.close();
    }
  } finally {
    await browser.close();
  }
}
await writeFile(output + '/ui-result.json', JSON.stringify({ passed: !failures.length, layouts, failures }, null, 2));
assert.equal(failures.length, 0, `stale CSS stretched or obscured mode controls in ${failures.length} layouts; first: ${JSON.stringify(failures[0])}`);
console.log(`Asset regression passed: ${layouts.length} mode layouts across stale-cache and mixed-stylesheet cases`);
