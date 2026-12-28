import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { expect as playwrightExpect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base=process.env.TEST_URL||'http://127.0.0.1:8093';
const screenshots=process.env.README_SCREENSHOTS;
const expect=playwrightExpect.configure({timeout:10000});
if(screenshots)await mkdir(screenshots,{recursive:true});
const browser=await launchBrowser();
const context=await browser.newContext({viewport:{width:1440,height:1000},colorScheme:'light'});
const page=await context.newPage(),errors=[];
page.on('pageerror',e=>errors.push(e.message));
const shot=async name=>{if(screenshots){await expect(page.locator('#toast')).toBeHidden();await page.screenshot({path:`${screenshots}/${name}.png`,fullPage:await page.locator('dialog[open]').count()===0})}};
async function keepDialogOnBackdrop(selector){
  const dialog=page.locator(selector);await expect(dialog).toBeVisible();
  await page.mouse.click(2,2);await expect(dialog).toBeVisible();
}
try{
  await page.goto(base+'/');await expect(page.locator('#login')).toBeVisible();await shot('login');
  await authenticateContext(context,base);await page.reload();await expect(page.locator('#app-shell')).toBeVisible();await page.locator('#file-query').waitFor();
  await shot('workbench');
  await page.locator('[data-task]').first().click();await expect(page.locator('#player-dialog')).toBeVisible();
  await keepDialogOnBackdrop('#player-dialog');
  await shot('task-detail');await page.locator('#close-player').click();
  await page.getByRole('button',{name:'目标片段',exact:true}).click();await page.locator('[data-play]').first().waitFor();
  await shot('clips');await page.locator('#toggle-clip-order').click();
  await expect(page.locator('#toggle-clip-order')).toContainText('最旧在前');await shot('clips-oldest-first');
  await page.locator('[data-play]').first().click();await expect(page.locator('#player-dialog')).toBeVisible();
  await page.waitForFunction(()=>document.querySelector('#player').readyState>=1);
  await page.locator('#player').evaluate(v=>{v.muted=true;return v.play()});
  await page.waitForFunction(()=>document.querySelector('#player').currentTime>.2);
  await keepDialogOnBackdrop('#player-dialog');
  assert.equal(await page.locator('#player').evaluate(v=>v.paused),false,'backdrop keeps video playing');
  await page.locator('#player').evaluate(v=>v.pause());await shot('player');
  const title=await page.locator('#player-title').textContent();await page.locator('#next-clip').click();
  await expect(page.locator('#player-title')).not.toHaveText(title);await page.locator('#close-player').click();
  await page.getByRole('button',{name:'录像设置',exact:true}).click();await page.locator('#settings-form').waitFor();
  await expect(page.locator('.mount-summary')).toContainText('/volume1/videos');await shot('settings');await page.locator('.advanced-rule').evaluate(n=>{n.open=true});await shot('settings-advanced');await page.locator('.advanced-rule').evaluate(n=>{n.open=false});
  await page.locator('[data-edit-source]').first().click();await expect(page.locator('#source-dialog')).toBeVisible();
  const sourceName=await page.getByLabel('来源名称',{exact:true}).inputValue();
  await page.getByLabel('来源名称',{exact:true}).fill('未保存的来源草稿');
  await keepDialogOnBackdrop('#source-dialog');
  await expect(page.getByLabel('来源名称',{exact:true})).toHaveValue('未保存的来源草稿');
  await page.getByLabel('来源名称',{exact:true}).fill(sourceName);
  assert.ok((await page.getByLabel('原片目录',{exact:true}).inputValue()).startsWith('/camera/'));
  await expect(page.getByLabel('生成目录',{exact:true})).toHaveValue('/clips');await shot('source-edit');
  await page.getByRole('button',{name:'浏览原片目录',exact:true}).click();
  await expect(page.locator('.browse-path')).toHaveText('/');await shot('directory-browser');
  await keepDialogOnBackdrop('#browse-dialog');await expect(page.locator('#source-dialog')).toBeVisible();
  await page.locator('[data-browse="/camera"]').click();await expect(page.locator('.browse-path')).toHaveText('/camera');
  await page.locator('#browse-up').click();await expect(page.locator('.browse-path')).toHaveText('/');
  await page.locator('#browse-dialog [data-close]').click();
  await page.getByRole('button',{name:'浏览生成目录',exact:true}).click();
  await page.locator('[data-browse="/clips"]').click();await page.locator('#choose-directory').click();
  await expect(page.getByLabel('生成目录',{exact:true})).toHaveValue('/clips');
  await page.locator('#source-dialog [data-close]').first().click();
  await page.locator('#add-source').click();
  await page.getByLabel('来源名称',{exact:true}).fill('路径验证来源');
  await page.getByLabel('摄像头前缀',{exact:true}).fill('TEST');
  await page.getByLabel('原片目录',{exact:true}).fill('/empty');
  await page.getByLabel('生成目录',{exact:true}).fill('/new-output');
  await keepDialogOnBackdrop('#source-dialog');
  await expect(page.getByLabel('来源名称',{exact:true})).toHaveValue('路径验证来源');
  await page.getByRole('button',{name:'保存来源',exact:true}).click();await expect(page.locator('#source-dialog')).toBeHidden();
  const list=await (await context.request.get(base+'/api/sources')).json();
  const source=list.find(x=>x.name==='路径验证来源');assert.equal(source.path,'/empty');assert.equal(source.output_path,'/new-output');
  await page.locator(`[data-edit-source="${source.id}"]`).click();
  await expect(page.getByLabel('生成目录',{exact:true})).toHaveValue('/new-output');
  await page.getByLabel('生成目录',{exact:true}).fill('/empty');
  await page.getByRole('button',{name:'保存来源',exact:true}).click();
  await expect(page.locator('#toast')).toContainText('重叠');await expect(page.locator('#source-dialog')).toBeVisible();
  await page.locator('#source-dialog [data-close]').first().click();
  await page.locator(`[data-remove-source="${source.id}"]`).click();await expect(page.locator('#confirm-dialog')).toBeVisible();
  await keepDialogOnBackdrop('#confirm-dialog');
  await shot('source-remove-confirm');await page.locator('#confirm-accept').click();await expect(page.locator('#confirm-dialog')).toBeHidden();
  await page.getByRole('checkbox',{name:'成功处理后清理原片',exact:true}).click();
  await expect(page.locator('#cleanup-confirm-dialog')).toBeVisible();await expect(page.locator('#cleanup-confirm-accept')).toBeDisabled();
  await page.locator('#cleanup-confirm-ack').check();await keepDialogOnBackdrop('#cleanup-confirm-dialog');
  await expect(page.locator('#cleanup-confirm-ack')).toBeChecked();await expect(page.locator('#cleanup-confirm-accept')).toBeEnabled();
  await shot('cleanup-confirm');await page.locator('#cleanup-confirm-cancel').click();
  assert.equal((await (await context.request.get(base+'/api/settings')).json()).delete_originals,false);
  await page.locator('#theme').click();await expect(page.locator('#theme-menu')).toBeVisible();await shot('theme-menu');await page.locator('#theme').click();
  await selectTheme(page,'dark');await shot('settings-dark');
  await page.getByRole('button',{name:'目标片段',exact:true}).click();await shot('clips-dark');
  await page.getByRole('button',{name:'工作台',exact:true}).click();await shot('workbench-dark');
  for(const width of [390,320]){
    await page.setViewportSize({width,height:844});await selectTheme(page,'light');
    for(const [name,id] of [['工作台','workbench'],['目标片段','clips'],['录像设置','settings']]){
      await page.getByRole('button',{name,exact:true}).click();await expect(page.locator('#'+id)).toBeVisible();
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`${id} fits ${width}px`);
      if(width===390)await shot('mobile-'+id);
    }
    await page.locator('[data-edit-source]').first().click();
    const box=await page.locator('#source-dialog').boundingBox();assert.ok(box.x>=0&&box.x+box.width<=width);
    if(width===390)await shot('mobile-source-edit');await page.locator('#source-dialog [data-close]').first().click();
    if(width===390){await page.getByRole('checkbox',{name:'成功处理后清理原片',exact:true}).click();await shot('mobile-cleanup-confirm');await page.locator('#cleanup-confirm-cancel').click();}
  }
  assert.deepEqual(errors,[]);console.log('PASS mount-relative directory save, browse, overlap, media, cleanup warning, themes and mobile layouts');
}finally{await context.close();await browser.close()}
