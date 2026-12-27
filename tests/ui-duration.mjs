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
let current={files:5,source_bytes:671088640,source_seconds:5001,source_duration_known:5,source_duration_pending:0};
await page.route('**/api/status',async route=>{
  const response=await route.fetch();const data=await response.json();
  await route.fulfill({response,json:{...data,stats:{...data.stats,...current}}});
});
try{
  await authenticateContext(context,base);await page.goto(base+'/');
  await expect(page.locator('#app-shell')).toBeVisible();
  const duration=page.locator('[data-source-duration]');
  await expect(duration).toContainText('总时长 1 小时 23 分 21 秒');
  await expect(page.locator('.overview .stat').first()).toContainText('原片合计 640.0 MiB');
  for(const [stats,want] of [
    [{source_seconds:169,source_duration_known:2,source_duration_pending:3},'已知时长 2 分 49 秒 · 3 个待统计'],
    [{source_seconds:0,source_duration_known:0,source_duration_pending:5},'时长待统计 · 5 个'],
    [{files:0,source_bytes:0,source_seconds:0,source_duration_known:0,source_duration_pending:0},'总时长 0 秒'],
  ]){
    current={...current,...stats};await page.getByRole('button',{name:'工作台',exact:true}).click();
    await expect(duration).toHaveText(want);
  }
  current={files:5,source_bytes:671088640,source_seconds:169,source_duration_known:2,source_duration_pending:3};
  await page.getByRole('button',{name:'工作台',exact:true}).click();await expect(duration).toContainText('3 个待统计');
  for(const theme of ['light','dark']){
    await selectTheme(page,theme);
    for(const width of [1440,1024,390,320]){
      await page.setViewportSize({width,height:900});
      await expect(duration).toBeVisible();
      const fits=await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth);
      assert.ok(fits,`${theme} ${width}px has no horizontal overflow`);
      const bounds=await duration.boundingBox();assert.ok(bounds.x>=0&&bounds.x+bounds.width<=width);
      if(screenshots&&(width===1440||width===390))await page.screenshot({path:`${screenshots}/${theme}-${width}.png`});
    }
  }
  assert.deepEqual(errors,[]);
  console.log('PASS complete, partial, pending and empty duration totals; 8 theme/layout combinations');
}finally{await context.close();await browser.close()}
