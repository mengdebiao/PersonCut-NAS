import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base=process.env.TEST_URL||'http://127.0.0.1:8098';
assert.notEqual(new URL(base).port,'8090','Processing-time fixtures use an isolated server');
const browser=await launchBrowser();
const context=await browser.newContext({viewport:{width:1440,height:900}});
const page=await context.newPage(),errors=[];
page.on('pageerror',error=>errors.push(error.message));
let currentStatus='running',currentSeconds=138;
const task=(id,status,seconds)=>({
  id,file_id:'file-'+id,status,stage:status==='running'?'analyzing':'done',progress:status==='running'?.65:1,
  relative_path:'儿童房_'+id+'.mp4',created_at:1000,started_at:status==='queued'?null:1001,
  finished_at:status==='completed'?1200:null,processing_seconds:seconds,frames:50,reviewed_frames:5,
  attempts:1,error:null,snapshot:{relative_path:'儿童房_'+id+'.mp4',targets:['person']},
  rules:{mode:'smart'},analysis:status==='completed'?{visual_seconds:105,export_seconds:8,target_times:{person:[]}}:null,
});
const tasks=()=>[task('running',currentStatus,currentSeconds),task('completed','completed',3661),task('queued','queued',0)];
await page.route('**/api/status',async route=>{
  const response=await route.fetch(),data=await response.json();
  await route.fulfill({response,json:{...data,paused:false,active:currentStatus==='running'?tasks()[0]:null}});
});
await page.route('**/api/files?*',async route=>route.fulfill({json:{total:3,items:tasks().map(t=>({
  id:t.file_id,task_id:t.id,status:t.status,progress:t.progress,started_at:t.started_at,processing_seconds:t.processing_seconds,
  source_name:'小米摄像头',camera:'儿童房',relative_path:t.relative_path,size:1024,duration:180,mtime_ns:1000000000000,
}))}}));
await page.route('**/api/tasks?*',async route=>route.fulfill({json:{total:3,items:tasks()}}));
await page.route('**/api/tasks/running',async route=>route.fulfill({json:tasks()[0]}));
await page.route('**/api/tasks/completed',async route=>route.fulfill({json:tasks()[1]}));
const fileRow=id=>page.locator('#workbench tr').filter({has:page.locator(`[data-queue="file-${id}"]`)});
const taskRow=id=>page.locator('#workbench tr').filter({has:page.locator(`[data-task="${id}"]`)});
try{
  await authenticateContext(context,base);await page.goto(base+'/');
  await expect(page.locator('#app-shell')).toBeVisible();
  await expect(page.locator('.current-task [data-task-timing]')).toHaveText('已用时 2 分 18 秒');
  await expect(fileRow('running')).toContainText('处理中 65%');
  await expect(fileRow('running').locator('[data-task-timing]')).toHaveText('已用时 2 分 18 秒');
  await expect(taskRow('running').locator('[data-task-timing]')).toHaveText('已用时 2 分 18 秒');
  await expect(fileRow('completed').locator('[data-task-timing]')).toHaveText('处理耗时 1 小时 1 分 1 秒');
  await expect(taskRow('queued').locator('[data-task-timing]')).toHaveCount(0);
  await expect(fileRow('queued').locator('[data-task-timing]')).toHaveCount(0);

  await page.locator('[data-task="running"]').click();
  await expect(page.locator('#player-dialog')).toBeVisible();
  await expect(page.locator('#player-detail [data-task-timing]')).toHaveText('已用时 2 分 18 秒');
  await expect(page.locator('#player-detail')).toContainText('不含排队、暂停、重试等待和原片清理');
  currentSeconds=145;
  await expect(page.locator('#player-detail [data-task-timing]')).toHaveText('已用时 2 分 25 秒');
  currentStatus='queued';
  // A paused/interrupted task has started before and retains its accumulated time.
  const initialTask=tasks;
  await page.unroute('**/api/tasks?*');await page.unroute('**/api/tasks/running');
  const paused=()=>({...initialTask()[0],started_at:1001});
  await page.route('**/api/tasks?*',async route=>route.fulfill({json:{total:3,items:[paused(),...initialTask().slice(1)]}}));
  await page.route('**/api/tasks/running',async route=>route.fulfill({json:paused()}));
  await expect(page.locator('#player-detail [data-task-timing]')).toHaveText('累计已用时 2 分 25 秒');
  await page.waitForResponse(response=>new URL(response.url()).pathname==='/api/status');
  await expect(page.locator('#player-detail [data-task-timing]')).toHaveText('累计已用时 2 分 25 秒');
  currentStatus='completed';currentSeconds=160;
  await expect(page.locator('#player-detail [data-task-timing]')).toHaveText('处理耗时 2 分 40 秒');
  await page.locator('#close-player').click();
  await page.locator('[data-task="completed"]').click();
  await expect(page.locator('#player-detail [data-task-timing]')).toHaveText('处理耗时 1 小时 1 分 1 秒');
  await expect(page.locator('#player-detail')).toContainText('画面检测：1 分 45 秒');
  await expect(page.locator('#player-detail')).toContainText('片段导出：8 秒');
  await expect(page.locator('#player-detail')).toContainText('不累计之前的尝试');
  await page.locator('#close-player').click();
  currentStatus='running';currentSeconds=138;
  for(const theme of ['light','dark']){
    await selectTheme(page,theme);
    for(const width of [1440,1024,390,320]){
      await page.setViewportSize({width,height:900});
      await expect(page.locator('.current-task [data-task-timing]')).toHaveText('已用时 2 分 18 秒');
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`${theme} ${width}px fits`);
      const timing=await page.locator('.current-task [data-task-timing]').boundingBox();
      assert.ok(timing.x>=0&&timing.x+timing.width<=width,`${theme} ${width}px timer fits`);
    }
  }
  assert.deepEqual(errors,[]);
  console.log('PASS queue/task/current/detail time, live detail refresh, paused/completed transitions, phase breakdown, and 8 theme/layout combinations');
}finally{await context.close();await browser.close()}
