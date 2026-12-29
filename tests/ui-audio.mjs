import { chromium } from 'playwright';
import { expect } from '@playwright/test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
const base=process.env.TEST_BASE||'http://127.0.0.1:8091';
const browser=await chromium.launch({channel:'chrome',headless:true});
const context=await browser.newContext({viewport:{width:1440,height:1000}});
const page=await context.newPage();
const errors=[];page.on('pageerror',e=>errors.push(e.message));
await page.goto(base+'/settings');
const oldSources=await (await context.request.get(base+'/api/sources')).json();for(const source of oldSources.filter(s=>s.name==='哭声验证'))await context.request.delete(base+'/api/sources/'+source.id);await page.reload();
await page.locator('#add-source').click();
const form=page.locator('#source-form');
await expect(form.getByRole('checkbox',{name:'婴儿哭声',exact:true})).not.toBeChecked();
await form.getByRole('checkbox',{name:'婴儿哭声',exact:true}).check();
await expect(form.getByRole('spinbutton',{name:'哭声置信度',exact:true})).toBeVisible();
const defaults=await (await context.request.get(base+'/api/settings')).json();
await expect(form.getByRole('spinbutton',{name:'哭声置信度',exact:true})).toHaveValue(String(defaults.cry_confidence));
await expect(form.getByRole('spinbutton',{name:'最短持续时间',exact:true})).toHaveValue(String(defaults.cry_min_seconds));
await expect(form).toContainText('重叠时间不重复计算');
await form.getByRole('spinbutton',{name:'哭声置信度',exact:true}).fill('0.65');
await form.getByRole('spinbutton',{name:'最短持续时间',exact:true}).fill('2');
await form.getByRole('button',{name:'增加最短持续时间',exact:true}).click();
await expect(form.getByRole('spinbutton',{name:'最短持续时间',exact:true})).toHaveValue('2.5');
await form.getByLabel('来源名称',{exact:true}).fill('哭声验证');
await form.getByLabel('摄像头前缀',{exact:true}).fill('测试房间');
await form.getByLabel('原片目录',{exact:true}).fill('/recordings');
await form.getByLabel('生成目录',{exact:true}).fill('/out');
await form.getByRole('button',{name:'保存来源',exact:true}).click();
await expect(page.locator('#source-dialog')).toBeHidden();
const sources=await (await context.request.get(base+'/api/sources')).json();
const saved=sources.find(s=>s.name==='哭声验证');assert.ok(saved);
assert.deepEqual(saved.targets,['person','baby_cry']);assert.equal(saved.rules.cry_confidence,.65);assert.equal(saved.rules.cry_min_seconds,2.5);
const card=page.locator('.source-item').filter({hasText:'哭声验证'});
await expect(card.locator('[data-target="baby_cry"]')).toHaveText('婴儿哭声');
await card.locator('[data-edit-source]').click();
await expect(form.getByRole('spinbutton',{name:'哭声置信度',exact:true})).toHaveValue('0.65');
await expect(form.getByRole('spinbutton',{name:'最短持续时间',exact:true})).toHaveValue('2.5');
await page.mouse.click(2,2);await expect(page.locator('#source-dialog')).toBeVisible();
await form.getByRole('checkbox',{name:'人物',exact:true}).uncheck();
await form.getByRole('checkbox',{name:'婴儿哭声',exact:true}).uncheck();
await form.getByRole('button',{name:'保存来源',exact:true}).click();
await expect(page.locator('#target-error')).toBeVisible();
await form.getByRole('checkbox',{name:'婴儿哭声',exact:true}).check();
await form.getByRole('button',{name:'保存来源',exact:true}).click();await expect(page.locator('#source-dialog')).toBeHidden();
for(const theme of ['light','dark']){
 await page.evaluate(t=>localStorage.setItem('personcut-theme',t),theme);await page.reload();
 for(const width of [1440,1024,390,320]){
  await page.setViewportSize({width,height:1000});await page.locator(`[data-edit-source="${saved.id}"]`).click();
  await expect(form.getByRole('checkbox',{name:'婴儿哭声',exact:true})).toBeChecked();
  assert.ok(await page.locator('#source-dialog').evaluate(e=>e.scrollWidth<=e.clientWidth),`dialog ${theme} ${width}`);
  if(width===1440||width===390){await fs.mkdir('validation/private/audio-ui/screenshots',{recursive:true});await form.locator('#cry-help').scrollIntoViewIfNeeded();await page.screenshot({path:`validation/private/audio-ui/screenshots/source-audio-${theme}-${width}.png`})}
  await page.locator('#source-dialog [data-close]').first().click();
 }
}
await page.setViewportSize({width:1440,height:1000});await page.goto(base+'/clips');await expect(page.locator('#clip-target option[value="baby_cry"]')).toHaveText('婴儿哭声');
await expect(page.locator('.clip-card')).toHaveCount(3);
await page.locator('#clip-target').selectOption('baby_cry');await page.locator('#search-clips').click();
await expect(page.locator('.clip-card')).toHaveCount(2);await expect(page.locator('.clip-card [data-target="baby_cry"]')).toHaveCount(2);
await page.locator('.clip-preview').first().click();await expect(page.locator('#player-detail [data-target="baby_cry"]')).toHaveText('婴儿哭声');
await page.locator('#next-clip').click();await expect(page.locator('#player-detail [data-target="baby_cry"]')).toHaveText('婴儿哭声');await expect(page.locator('#next-clip')).toBeDisabled();
await page.locator('#close-player').click();
for(const theme of ['light','dark']){await page.evaluate(t=>localStorage.setItem('personcut-theme',t),theme);await page.reload();await expect(page.locator('.clip-card')).toHaveCount(3);await page.locator('#clip-target').selectOption('baby_cry');await page.locator('#search-clips').click();await expect(page.locator('.clip-card')).toHaveCount(2);await page.screenshot({path:`validation/private/audio-ui/screenshots/clips-audio-${theme}.png`})}

assert.deepEqual(errors,[]);await browser.close();console.log('audio UI: defaults, validation, persistence, number controls, themes and four widths passed');
