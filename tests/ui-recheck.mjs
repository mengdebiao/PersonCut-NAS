import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base=process.env.TEST_URL||'http://127.0.0.1:8090';
const readOnly=process.env.TEST_READ_ONLY!=='0';
assert.ok(readOnly||new URL(base).port!=='8090','Submitting rechecks requires an isolated fixture');
const browser=await launchBrowser();
const context=await browser.newContext({viewport:{width:1440,height:900}});
const page=await context.newPage(),errors=[],requests=[],nativeDialogs=[];
page.on('pageerror',error=>errors.push(error.message));
page.on('dialog',async dialog=>{nativeDialogs.push(dialog.type());await dialog.dismiss()});
page.on('request',request=>{if(request.method()==='POST'&&new URL(request.url()).pathname==='/api/queue')requests.push(request.postDataJSON())});
try{
  await authenticateContext(context,base);await page.goto(base+'/');
  await expect(page.locator('#app-shell')).toBeVisible();
  const files=await (await context.request.get(base+'/api/files?limit=200')).json();
  const file=files.items.find(item=>item.status==='completed'&&!item.missing);
  assert.ok(file,'A completed recording is required');
  const dialog=page.locator('#recheck-dialog');
  const get=async path=>{const response=await context.request.get(base+'/api'+path);assert.ok(response.ok());return response.json()};
  const tasksBefore=await get('/tasks?limit=200');
  const row=id=>page.locator('#workbench tbody tr').filter({has:page.locator(`[data-queue="${id}"]`)});
  if(!readOnly){
    const messages={future:'最早清理：',due:'已到期，等待清理校验',error:'等待重试 · 下次检查：',removing:'正在校验并清理原片',deleted:'原片已清理',kept:'原片已保留',changed:'原片已变化，停止清理',blocked:'清理受阻，原片保留',superseded:'重新筛查已取消旧清理计划'};
    for(const [name,message] of Object.entries(messages)){
      const fixture=files.items.find(item=>item.relative_path.includes('_'+name+'.mp4'));assert.ok(fixture);
      await expect(row(fixture.id)).toContainText(message);
      if(name==='deleted')assert.ok(fixture.cleanup_deleted_at,'Actual cleanup timestamp is returned');
      if(name==='error')await expect(row(fixture.id)).toContainText(fixture.cleanup_error);
    }
    await expect(page.locator('#workbench .card-heading p').first()).toContainText('到期后独立校验');
    console.log('PASS cleanup schedule, due, retry, removal, actual deletion and retained statuses');
  }
  const open=async()=>{await page.locator(`[data-queue="${file.id}"]`).click();await expect(dialog).toBeVisible()};
  await open();await expect(page.locator('#recheck-files')).toContainText(file.relative_path);
  await expect(page.locator('#recheck-description')).toContainText('原有片段');
  await expect(page.locator('#recheck-cancel')).toBeFocused();
  if(!readOnly)await expect(page.locator('#recheck-cleanup')).toBeVisible();
  await page.waitForResponse(response=>new URL(response.url()).pathname==='/api/status');
  await expect(dialog).toBeVisible();await expect(page.locator('#recheck-files')).toContainText(file.relative_path);
  await page.mouse.click(2,2);await expect(dialog).toBeVisible();assert.equal(requests.length,0);
  await page.locator('#recheck-cancel').click();await expect(dialog).toBeHidden();assert.equal(requests.length,0);
  await open();await page.keyboard.press('Escape');await expect(dialog).toBeHidden();assert.equal(requests.length,0);
  await open();await page.locator('#recheck-close').click();await expect(dialog).toBeHidden();assert.equal(requests.length,0);
  await open();await page.keyboard.press('Enter');await expect(dialog).toBeHidden();assert.equal(requests.length,0);
  await expect(page.locator(`[data-queue="${file.id}"]`)).toBeFocused();
  assert.deepEqual(await get('/tasks?limit=200'),tasksBefore,'Dismissal never creates a task');
  console.log('PASS single confirmation, polling, backdrop, cancel, Escape, close and default Enter');
  for(const width of [1440,390,320])for(const theme of ['light','dark']){
    await page.setViewportSize({width,height:900});await selectTheme(page,theme);await open();
    const box=await dialog.boundingBox();assert.ok(box.x>=0&&box.x+box.width<=width&&box.y>=0&&box.y+box.height<=900);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    for(const key of ['Tab','Tab','Shift+Tab']){await page.keyboard.press(key);assert.ok(await dialog.evaluate(element=>element.contains(document.activeElement)))}
    if(process.env.SCREENSHOT_DIR&&width===1440)await dialog.screenshot({path:process.env.SCREENSHOT_DIR+`/recheck-${theme}.png`});
    await page.locator('#recheck-cancel').click();
  }
  await page.setViewportSize({width:1440,height:900});await selectTheme(page,'system');
  console.log('PASS keyboard focus and six light/dark desktop/mobile layouts');
  await page.locator(`[data-select="${file.id}"]`).check();
  await page.locator('#queue-selected').click();await expect(dialog).toBeVisible();assert.equal(requests.length,0);
  await page.locator('#recheck-cancel').click();await expect(dialog).toBeHidden();
  await expect(page.locator(`[data-select="${file.id}"]`)).toBeChecked();
  if(!readOnly){
    const other=files.items.find(item=>item.relative_path==='20_completed.mp4');assert.ok(other);
    await page.locator('[data-pager=file][data-delta="1"]').click();
    await page.locator(`[data-select="${other.id}"]`).check();
    await page.locator('#queue-selected').click();await expect(dialog).toBeVisible();
    await expect(page.locator('#recheck-files li')).toHaveCount(2);
    await expect(page.locator('#recheck-files')).toContainText(file.relative_path);await expect(page.locator('#recheck-files')).toContainText(other.relative_path);
    await page.mouse.click(2,2);await expect(dialog).toBeVisible();await page.locator('#recheck-cancel').click();
    await expect(page.locator(`[data-select="${other.id}"]`)).toBeChecked();await page.locator(`[data-select="${other.id}"]`).uncheck();
    await page.locator('[data-pager=file][data-delta="-1"]').click();await expect(page.locator(`[data-select="${file.id}"]`)).toBeChecked();
    assert.equal(requests.length,0);console.log('PASS cross-page batch warning and preserved selection');
    const before=await (await context.request.get(base+'/api/clips?limit=200')).json();
    let seen,release;const pending=new Promise(resolve=>seen=resolve),hold=new Promise(resolve=>release=resolve);
    await page.route('**/api/queue',async route=>{seen();await hold;await route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'测试：暂时无法入队，请重试'})})});
    try{
      await open();await page.locator('#recheck-accept').dblclick();await pending;
      await expect(dialog).toHaveAttribute('aria-busy','true');
      for(const id of ['accept','cancel','close'])await expect(page.locator('#recheck-'+id)).toBeDisabled();
      await page.keyboard.press('Escape');await page.mouse.click(2,2);await expect(dialog).toBeVisible();assert.equal(requests.length,1);
      release();await expect(page.locator('#recheck-error')).toHaveText('测试：暂时无法入队，请重试');
      await expect(page.locator('#recheck-accept')).toBeEnabled();await expect(page.locator(`[data-select="${file.id}"]`)).toBeChecked();
      assert.deepEqual(await get('/tasks?limit=200'),tasksBefore);
    }finally{release();await page.unroute('**/api/queue')}
    await page.locator('#recheck-accept').dblclick();await expect(dialog).toBeHidden();
    assert.equal(requests.length,2,'Each confirmation attempt submits exactly one queue request');
    assert.deepEqual(requests[1].file_ids,[file.id]);assert.equal(requests[1].force,true);
    const tasks=await (await context.request.get(base+'/api/tasks?limit=200')).json();
    assert.equal(tasks.items.filter(task=>task.file_id===file.id&&task.status==='queued').length,1);
    const after=await (await context.request.get(base+'/api/clips?limit=200')).json();
    assert.deepEqual(after,before,'Existing clips remain available during recheck');
    const batch=files.items.filter(item=>['10_completed.mp4','11_completed.mp4'].includes(item.relative_path));assert.equal(batch.length,2);
    for(const item of batch)await page.locator(`[data-select="${item.id}"]`).check();
    await page.locator('#queue-mode').selectOption('fine');await page.locator('#queue-selected').click();await expect(dialog).toBeVisible();
    await expect(page.locator('#recheck-files li')).toHaveCount(2);await page.locator('#recheck-accept').click();await expect(dialog).toBeHidden();
    assert.equal(requests.length,3);assert.deepEqual(requests[2].file_ids,batch.map(item=>item.id));assert.equal(requests[2].mode,'fine');
    const queued=(await get('/tasks?limit=200')).items.filter(task=>task.status==='queued');
    for(const item of batch)assert.equal(queued.filter(task=>task.file_id===item.id).length,1);
    assert.deepEqual(await get('/clips?limit=200'),before);console.log('PASS busy guard, retryable error, single and batch enqueue, selected rules and retained clips');
    await page.locator('#file-query').fill('24_fresh');await page.locator('#search-files').click();
    const fresh=files.items.find(item=>item.relative_path==='24_fresh.mp4');assert.ok(fresh);
    await page.locator(`[data-queue="${fresh.id}"]`).click();await expect(page.locator(`[data-queue="${fresh.id}"]`)).toBeDisabled();
    await expect(dialog).toBeHidden();assert.equal(requests.length,4);console.log('PASS first processing keeps direct enqueue');
  }
  assert.deepEqual(errors,[]);
  assert.deepEqual(nativeDialogs,[]);
  console.log('PASS no page errors or native confirmation dialogs');
}finally{await context.close();await browser.close()}
