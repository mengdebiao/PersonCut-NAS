import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const base=process.env.TEST_BASE||'http://127.0.0.1:8097';
const output=process.env.SCREENSHOT_DIR||'validation/private/runtime-versions';
const labels={python:'Python',fastapi:'FastAPI',uvicorn:'Uvicorn',starlette:'Starlette',pydantic:'Pydantic',
  sqlite:'SQLite',ffmpeg:'FFmpeg',ffprobe:'FFprobe',onnxruntime:'ONNX Runtime',litert:'LiteRT',numpy:'NumPy'};
const browser=await chromium.launch({channel:'chrome',headless:true});
try{
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  let ready=false;
  for(let attempt=0;attempt<50;attempt++){
    try{ready=(await context.request.get(base+'/health')).ok();if(ready)break}catch{}
    await new Promise(resolve=>setTimeout(resolve,200));
  }
  assert.ok(ready,'isolated service is ready');
  if(process.env.TEST_PASSWORD){const login=await context.request.post(base+'/api/login',{data:{password:process.env.TEST_PASSWORD}});assert.ok(login.ok())}
  const page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base+'/settings');await page.locator('#settings-form').waitFor();
  const card=page.locator('.settings-aside .card').filter({has:page.getByRole('heading',{name:'本地运行环境',exact:true})});
  const status=await(await context.request.get(base+'/api/status')).json();
  assert.deepEqual(Object.keys(status.runtime).sort(),Object.keys(labels).sort());
  assert.equal(await card.locator('.help-item').count(),11);
  for(const [key,label] of Object.entries(labels)){
    // Match the visible label exactly so FFmpeg and FFprobe cannot silently share a row.
    const actual=await card.locator('.help-item').evaluateAll((rows,label)=>rows.filter(row=>row.querySelector('span')?.textContent===label).map(row=>row.querySelector('span:last-child')?.textContent),label);
    assert.deepEqual(actual,[status.runtime[key]],label);
  }
  await page.locator('#settings-form [name="confidence"]').fill('0.35');
  await page.waitForFunction(()=>document.querySelector('#settings-save-state')?.textContent==='有未保存的更改');
  await page.waitForTimeout(2900);
  assert.equal(await page.locator('#settings-form [name="confidence"]').inputValue(),'0.35');
  await fs.mkdir(output,{recursive:true});
  for(const theme of ['light','dark']){
    await page.locator('#theme').click();await page.locator(`#theme-menu [data-theme="${theme}"]`).click();
    for(const width of [1440,1024,390,320]){
      await page.setViewportSize({width,height:1000});await card.scrollIntoViewIfNeeded();
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`${theme} ${width}`);
      for(const row of await card.locator('.help-item').all())assert.ok(await row.evaluate(e=>e.scrollWidth<=e.clientWidth),`row ${theme} ${width}`);
      if(width===1440||width===390)await card.screenshot({path:`${output}/runtime-${theme}-${width}.png`});
    }
  }
  assert.deepEqual(errors,[]);
  await fs.writeFile(`${output}/result.json`,JSON.stringify({passed:true,components:status.runtime,themes:['light','dark'],widths:[1440,1024,390,320],draft_preserved:true,errors},null,2)+'\n');
  console.log('Runtime versions UI: 11 actual versions, light/dark, four widths and draft preservation passed');
}finally{await browser.close()}
