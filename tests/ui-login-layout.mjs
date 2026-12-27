import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { expect as playwrightExpect } from '@playwright/test';
import { launchBrowser } from './browser.mjs';

const base = process.env.TEST_URL || 'http://127.0.0.1:8090';
const output = process.env.SCREENSHOT_DIR || 'validation/private/login-layout';
await mkdir(output, { recursive: true });
const expect = playwrightExpect.configure({ timeout: 10000 });
const browser = await launchBrowser();
const result = { browser: process.env.TEST_BROWSER || 'webkit', layouts: [], errors: [] };
try {
  for (const [width, height] of [[1440, 900], [390, 844], [320, 568], [568, 320]]) {
    for (const theme of ['light', 'dark']) {
      const context = await browser.newContext({ viewport: { width, height }, colorScheme: theme,
        isMobile: width < 720, hasTouch: width < 720 });
      try {
        const auth = await context.request.get(base + '/api/auth');
        assert.deepEqual(await auth.json(), { required: true, authenticated: false }, 'use a password-protected server');
        const page = await context.newPage();
        page.on('pageerror', error => result.errors.push(error.message));
        await page.goto(base + '/clips');
        await expect(page.locator('#login')).toBeVisible();
        await expect(page.locator('#app-shell')).toBeHidden();
        const input = page.getByLabel('访问密码', { exact: true });
        await expect(input).toBeFocused();
        const form = await page.locator('#login-form').boundingBox();
        assert.ok(form.x >= 0 && form.x + form.width <= width,
          `login form exceeds ${width}px viewport: x=${form.x}, width=${form.width}`);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'login has no horizontal scroll');
        await page.getByRole('button', { name: '进入工作空间', exact: true }).click();
        assert.ok(await input.evaluate(n => n.validity.valueMissing), 'empty password uses required validation');
        await expect(page.locator('#login')).toBeVisible();
        assert.equal(new URL(page.url()).pathname, '/clips');
        assert.equal(new URL(page.url()).hash, '');
        result.layouts.push({ width, height, theme, form });
        if (width === 1440 && theme === 'dark' || width === 390 && theme === 'light') {
          await page.screenshot({ path: `${output}/login-${width}-${theme}.png` });
        }
      } finally { await context.close(); }
    }
  }
  assert.deepEqual(result.errors, []);
  result.passed = true;
  console.log(`PASS login layout: ${result.layouts.length} desktop, phone and landscape combinations`);
} finally {
  await writeFile(output + '/result.json', JSON.stringify(result, null, 2) + '\n');
  await browser.close();
}
