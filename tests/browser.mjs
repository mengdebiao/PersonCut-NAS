import { chromium, webkit } from '@playwright/test';
import assert from 'node:assert/strict';

export async function launchBrowser() {
  return process.env.TEST_BROWSER === 'chrome'
    ? chromium.launch({ channel: 'chrome', headless: true })
    : webkit.launch({ headless: true });
}

export async function authenticateContext(context, base) {
  if (!process.env.TEST_PASSWORD) return;
  const response = await context.request.post(base + '/api/login', { data: { password: process.env.TEST_PASSWORD } });
  assert.ok(response.ok(), 'fixture login succeeds');
}

export async function selectTheme(page, value) {
  assert.ok(['light', 'dark', 'system'].includes(value), 'valid theme preference');
  await page.locator('#theme').click();
  await page.locator(`#theme-menu [data-theme="${value}"]`).click();
}

export async function confirmSourceRemoval(page) {
  await page.locator('#confirm-dialog').waitFor({ state: 'visible' });
  await page.locator('#confirm-accept').click();
  await page.locator('#confirm-dialog').waitFor({ state: 'hidden' });
}

export async function enableOriginalCleanup(page) {
  await page.getByRole('checkbox', { name: '成功处理后清理原片', exact: true }).click();
  await page.locator('#cleanup-confirm-dialog').waitFor({ state: 'visible' });
  await page.locator('#cleanup-confirm-ack').check();
  await page.locator('#cleanup-confirm-accept').click();
  await page.locator('#cleanup-confirm-dialog').waitFor({ state: 'hidden' });
}
