import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base=process.env.TEST_URL||'http://127.0.0.1:8098';
assert.notEqual(new URL(base).port,'8090','Concurrency fixtures use an isolated server');
const browser=await launchBrowser();
const context=await browser.newContext({viewport:{width:1440,height:1000}});
const page=await context.newPage(),errors=[],cancelled=[];
page.on('pageerror',error=>errors.push(error.message));
const tasks=Array.from({length:4},(_,i)=>({
  id:'parallel-'+i,file_id:'file-'+i,status:'running',stage:['loading','analyzing','audio_analyzing','exporting'][i],
  progress:[0,.35,.65,.9][i],relative_path:'摄像头_'+i+'.mp4',created_at:1000,started_at:1001,
  processing_seconds:61+i,frames:12*i,reviewed_frames:i,attempts:1,error:null,
  snapshot:{relative_path:'摄像头_'+i+'.mp4',targets:['person','baby_cry']},rules:{mode:'smart'},
}));
await page.route('**/api/status',async route=>{
  const response=await route.fetch(),data=await response.json();
  const active=tasks.filter(task=>task.status==='running');
  await route.fulfill({response,json:{...data,active:active[0]||null,active_tasks:active}});
});
await page.route('**/api/tasks?*',async route=>route.fulfill({json:{total:4,items:tasks}}));
await page.route('**/api/tasks/*/cancel',async route=>{
  const id=new URL(route.request().url()).pathname.split('/').at(-2);
  cancelled.push(id);tasks.find(task=>task.id===id).status='cancelled';
  await route.fulfill({json:{ok:true}});
});
let saved;
try{
  await authenticateContext(context,base);
  saved=await context.request.get(base+'/api/settings').then(response=>response.json());
  await page.goto(base+'/settings');
  const select=page.getByLabel('同时处理视频数',{exact:true});
  await expect(select).toBeVisible({timeout:4000});
  assert.equal(await select.inputValue(),String(saved.task_concurrency));
  await select.selectOption('4');
  await expect(page.locator('#settings-save-state')).toContainText('有未保存');
  await page.getByRole('button',{name:'工作台',exact:true}).click();
  await expect(page.locator('[data-current-task]')).toHaveCount(4);
  await page.getByRole('button',{name:'录像设置',exact:true}).click();
  await expect(select).toHaveValue('4');
  await page.getByRole('button',{name:'保存规则',exact:true}).click();
  await expect(page.locator('#settings-save-state')).toHaveText('规则已保存');
  assert.equal((await context.request.get(base+'/api/settings').then(r=>r.json())).task_concurrency,4);
  await page.reload();await expect(select).toHaveValue('4');
  await page.getByRole('button',{name:'恢复默认',exact:true}).click();
  await expect(select).toHaveValue('1');
  await select.selectOption('4');
  await page.getByRole('button',{name:'保存规则',exact:true}).click();
  await expect(page.locator('#settings-save-state')).toHaveText('规则已保存');
  await page.getByRole('button',{name:'工作台',exact:true}).click();
  await expect(page.locator('[data-concurrency-status]')).toContainText('正在处理 4 个');
  for(const [i,task] of tasks.entries()){
    const card=page.locator(`[data-current-task="${task.id}"]`);
    await expect(card).toContainText(task.relative_path);
    await expect(card.locator('[data-task-timing]')).toHaveText(`已用时 1 分 ${i+1} 秒`);
    await expect(card).toContainText(`${Math.round(task.progress*100)}%`);
  }
  for(const theme of ['light','dark']){
    await selectTheme(page,theme);
    for(const width of [1440,1024,390,320]){
      await page.setViewportSize({width,height:1000});
      await expect(page.locator('[data-current-task]')).toHaveCount(4);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`${theme} ${width}px fits`);
    }
  }
  await page.locator('[data-cancel="parallel-1"]').click();
  await expect(page.locator('[data-current-task]')).toHaveCount(3);
  assert.deepEqual(cancelled,['parallel-1']);
  for(const id of ['parallel-0','parallel-2','parallel-3'])await expect(page.locator(`[data-current-task="${id}"]`)).toBeVisible();
  assert.deepEqual(errors,[]);
  console.log('PASS concurrency default/save/reset/draft, four independent progress cards, individual cancellation, and 8 theme/layout combinations');
}finally{
  if(saved)await context.request.put(base+'/api/settings',{data:saved});
  await context.close();await browser.close();
}
