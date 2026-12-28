import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { expect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base=process.env.TEST_URL||'http://127.0.0.1:8095';
const screenshots=process.env.README_SCREENSHOTS;
if(screenshots)await mkdir(screenshots,{recursive:true});
const browser=await launchBrowser();
const context=await browser.newContext({viewport:{width:1440,height:1000}});
const page=await context.newPage(),errors=[];
page.on('pageerror',error=>errors.push(error.message));
async function shot(name){if(screenshots){await expect(page.locator('#toast')).toBeHidden();await page.screenshot({path:`${screenshots}/${name}.png`,fullPage:!(await page.locator('dialog[open]').count())})}}
try{
  await authenticateContext(context,base);await page.goto(base+'/settings');
  await page.locator('#add-source').click();
  const form=page.locator('#source-form');
  await expect(form.getByRole('checkbox',{name:'人物',exact:true})).toBeChecked();
  await expect(form.getByRole('checkbox',{name:'交通工具',exact:true})).not.toBeChecked();
  await expect(form.getByRole('checkbox',{name:'动物',exact:true})).not.toBeChecked();
  await form.getByLabel('来源名称',{exact:true}).fill('识别范围验证');
  await form.getByLabel('摄像头前缀',{exact:true}).fill('测试');
  await form.getByLabel('原片目录',{exact:true}).fill('/empty');
  await form.getByLabel('生成目录',{exact:true}).fill('/clips');
  await form.getByRole('checkbox',{name:'人物',exact:true}).uncheck();
  await form.getByRole('button',{name:'保存来源',exact:true}).click();
  await expect(page.locator('#target-error')).toBeVisible();
  await expect(page.locator('#source-dialog')).toBeVisible();
  await form.getByRole('checkbox',{name:'交通工具',exact:true}).check();
  await form.getByRole('checkbox',{name:'动物',exact:true}).check();
  await page.mouse.click(2,2);await expect(page.locator('#source-dialog')).toBeVisible();
  await shot('source-targets');
  await form.getByRole('button',{name:'保存来源',exact:true}).click();
  await expect(page.locator('#source-dialog')).toBeHidden();
  const sources=await (await context.request.get(base+'/api/sources')).json();
  const saved=sources.find(source=>source.name==='识别范围验证');
  assert.deepEqual(saved.targets,['vehicle','animal']);
  const card=page.locator('.source-item').filter({hasText:'识别范围验证'});
  await expect(card.locator('[data-target="vehicle"]')).toHaveText('交通工具');
  await expect(card.locator('[data-target="animal"]')).toHaveText('动物');
  await card.locator('[data-edit-source]').click();
  await expect(form.getByRole('checkbox',{name:'人物',exact:true})).not.toBeChecked();
  await expect(form.getByRole('checkbox',{name:'交通工具',exact:true})).toBeChecked();
  await expect(form.getByRole('checkbox',{name:'动物',exact:true})).toBeChecked();
  await form.getByRole('checkbox',{name:'人物',exact:true}).check();
  await form.getByRole('button',{name:'保存来源',exact:true}).click();
  await expect(page.locator('#source-dialog')).toBeHidden();
  // Hold the first clip response: background refresh must preserve an unsubmitted filter draft.
  let release,requested;
  const gate=new Promise(resolve=>release=resolve),started=new Promise(resolve=>requested=resolve);
  let hold=true;
  await page.route('**/api/clips?*',async route=>{if(hold){hold=false;requested();await gate}await route.continue()});
  await page.getByRole('button',{name:'目标片段',exact:true}).click();
  await started;await page.locator('#clip-target').selectOption('animal');await page.locator('#clip-camera').selectOption('门口');await page.locator('#clip-day').fill('2026-12-28');await page.locator('#clip-query').fill('门口');release();
  await expect(page.locator('.clip-card')).toHaveCount(4);
  await expect(page.locator('#clip-target')).toHaveValue('animal');
  await expect(page.locator('#clip-camera')).toHaveValue('门口');
  await expect(page.locator('#clip-day')).toHaveValue('2026-12-28');
  await expect(page.locator('#clip-query')).toHaveValue('门口');
  await page.locator('#search-clips').click();await expect(page.locator('.clip-card')).toHaveCount(2);
  await page.locator('#clear-clips').click();await expect(page.locator('.clip-card')).toHaveCount(4);
  await page.unroute('**/api/clips?*');
  await expect(page.locator('.clip-card [data-target="vehicle"]')).toHaveCount(2);
  await page.getByLabel('筛选识别目标',{exact:true}).selectOption('vehicle');
  await page.locator('#search-clips').click();
  await expect(page.locator('.clip-card')).toHaveCount(2);
  await expect(page.locator('#clip-target')).toHaveValue('vehicle');
  await shot('clips-targets');
  await page.locator('#toggle-clip-order').click();
  await expect(page.locator('#toggle-clip-order')).toContainText('最旧在前');
  await page.locator('[data-play]').first().click();
  await expect(page.locator('#player-position')).toHaveText('第 1 / 2 个');
  await expect(page.locator('#player-detail [data-target="vehicle"]')).toHaveText('交通工具');
  await expect(page.locator('#previous-clip')).toBeDisabled();
  await page.locator('#next-clip').click();
  await expect(page.locator('#player-position')).toHaveText('第 2 / 2 个');
  await expect(page.locator('#player-detail [data-target="animal"]')).toHaveText('动物');
  await expect(page.locator('#next-clip')).toBeDisabled();
  await page.mouse.click(2,2);await expect(page.locator('#player-dialog')).toBeVisible();
  await page.locator('#close-player').click();
  await page.locator('#clear-clips').click();await expect(page.locator('.clip-card')).toHaveCount(4);
  await expect(page.locator('#clip-target')).toHaveValue('');
  for(const theme of ['light','dark']){
    await selectTheme(page,theme);
    for(const width of [1440,1024,390,320]){
      await page.setViewportSize({width,height:1000});
      await page.getByRole('button',{name:'目标片段',exact:true}).click();
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`clips ${theme} ${width}`);
      if(width===1440){await page.locator('#clip-target').selectOption('animal');await page.locator('#search-clips').click();await expect(page.locator('.clip-card')).toHaveCount(2);await shot(`clips-targets-${theme}`);await page.locator('#clear-clips').click();await expect(page.locator('.clip-card')).toHaveCount(4)}
      await page.getByRole('button',{name:'录像设置',exact:true}).click();
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`settings ${theme} ${width}`);
      await page.locator(`[data-edit-source="${saved.id}"]`).click();
      const box=await page.locator('#source-dialog').boundingBox();assert.ok(box.x>=0&&box.x+box.width<=width);
      assert.ok(await page.locator('#source-dialog').evaluate(el=>el.scrollWidth<=el.clientWidth),`source form ${theme} ${width}`);
      if(width===1440||width===390)await shot(`source-targets-${theme}${width===390?'-mobile':''}`);
      await page.locator('#source-dialog [data-close]').first().click();
    }
  }
  assert.deepEqual(errors,[]);console.log('PASS camera targets: defaults, empty validation, persistence, real labels, filter/navigation, themes and mobile');
}finally{await context.close();await browser.close()}
