import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { expect } from '@playwright/test';
import { launchBrowser, authenticateContext, selectTheme } from './browser.mjs';

const base=process.env.TEST_URL||'http://127.0.0.1:8090';
const screenshots=process.env.DURATION_SCREENSHOTS;
if(screenshots)await mkdir(screenshots,{recursive:true});
const browser=await launchBrowser();
const context=await browser.newContext({viewport:{width:1440,height:900}});
const page=await context.newPage(),errors=[];
page.on('pageerror',error=>errors.push(error.message));
let current={pending_files:5,pending_bytes:671088640,pending_seconds:5001,pending_duration_known:5,pending_duration_pending:0,processed_files:12,processed_bytes:2147483648,analyzed_seconds:9000,processed_duration_known:12,processed_duration_pending:0};
const active={stage:'analyzing',progress:.37,frames:42,snapshot:{relative_path:'儿童房_人物检测中的长录像文件名_20261028120000_20261028130000.mp4'}};
await page.route('**/api/status',async route=>{
  const response=await route.fetch();const data=await response.json();
  await route.fulfill({response,json:{...data,paused:false,active,stats:{...data.stats,...current}}});
});
try{
  await authenticateContext(context,base);await page.goto(base+'/');
  await expect(page.locator('#app-shell')).toBeVisible();
  const duration=page.locator('[data-source-duration]'),history=page.locator('[data-history-stat]');
  await expect(page.locator('[data-pending-stat] .stat-label')).toHaveText('待处理原片');
  await expect(history).toContainText('累计处理');await expect(history).toContainText('原片累计 2.0 GiB');
  await expect(page.locator('[data-history-duration]')).toHaveText('累计时长 2 小时 30 分 0 秒');
  await expect(duration).toContainText('总时长 1 小时 23 分 21 秒');
  await expect(page.locator('.overview .stat').first()).toContainText('原片合计 640.0 MiB');
  await expect(page.locator('.current-task')).toContainText('检测人物');
  await expect(page.locator('.current-task')).toContainText('37% · 42 个采样帧');
  await expect(page.locator('.current-task .progress span')).toHaveAttribute('style','width:37.0%');
  for(const [stats,want] of [
    [{pending_seconds:169,pending_duration_known:2,pending_duration_pending:3},'已知时长 2 分 49 秒 · 3 个待统计'],
    [{pending_seconds:0,pending_duration_known:0,pending_duration_pending:5},'时长待统计 · 5 个'],
    [{pending_files:0,pending_bytes:0,pending_seconds:0,pending_duration_known:0,pending_duration_pending:0},'总时长 0 秒'],
  ]){
    current={...current,...stats};await page.getByRole('button',{name:'工作台',exact:true}).click();
    await expect(duration).toHaveText(want);
    await expect(history).toContainText('原片累计 2.0 GiB');await expect(page.locator('[data-history-duration]')).toHaveText('累计时长 2 小时 30 分 0 秒');
  }
  current={...current,pending_files:5,pending_bytes:671088640,pending_seconds:169,pending_duration_known:2,pending_duration_pending:3};
  await page.getByRole('button',{name:'工作台',exact:true}).click();await expect(duration).toContainText('3 个待统计');
  for(const theme of ['light','dark']){
    await selectTheme(page,theme);
    for(const width of [1440,1024,390,320]){
      await page.setViewportSize({width,height:900});
      await expect(duration).toBeVisible();await expect(history).toBeVisible();await expect(page.locator('.current-task')).toBeVisible();
      const cells=await page.locator('.overview .stat').evaluateAll(elements=>elements.map(element=>({width:element.clientWidth,scroll:element.scrollWidth})));assert.ok(cells.every(cell=>cell.scroll<=cell.width));
      const fits=await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth);
      assert.ok(fits,`${theme} ${width}px has no horizontal overflow`);
      const bounds=await duration.boundingBox();assert.ok(bounds.x>=0&&bounds.x+bounds.width<=width);
      if(screenshots&&(width===1440||width===390))await page.screenshot({path:`${screenshots}/${theme}-${width}.png`});
    }
  }
  assert.deepEqual(errors,[]);
  console.log('PASS pending/partial/empty totals, persistent cumulative size/duration, current task and 8 theme/layout combinations');
}finally{await context.close();await browser.close()}
