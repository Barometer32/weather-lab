'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const code=fs.readFileSync('static/prepared-data.js','utf8');
const cacheRows=new Map(),deleted=[];const cache={async put(url,response){cacheRows.set(url,response.clone());},async match(url){return cacheRows.get(url)?.clone();},async delete(url){deleted.push(url);return cacheRows.delete(url);}};
function setup(fetcher,cacheFail=false){const requests=[],imageReads=[],idle=[];const context={window:{caches:{open:async()=>{if(cacheFail)throw Error('Storage disabled');return cache;}},requestIdleCallback(callback){idle.push(callback);},NativeRadar:{decode(buffer){return JSON.parse(new TextDecoder().decode(buffer));}}},document:{hidden:false},Date,Number,Map,Set,JSON,Promise,Response,Error,Image:class{set src(v){this._src=v;imageReads.push(v);}get src(){return this._src;}decode(){return Promise.resolve();}},fetch:async(url,options)=>{requests.push(url);return fetcher(url,options);}};vm.runInNewContext(code,context);return{api:context.window.WeatherPrepared,requests,imageReads,idle,context};}
const flush=()=>new Promise(r=>setImmediate(r));
(async()=>{
 cacheRows.clear();let release;const blocked=new Promise(r=>release=r);const a=setup(()=>blocked);
 const first=a.api.read('/api/station-plots?view=loop'),second=a.api.read('/api/station-plots?view=loop');assert.equal(a.requests.length,1,'in-flight API reads deduplicate');release(new Response(JSON.stringify({history:[{hour:'current'}],serverTime:'2026-11-21T14:00:00Z'})));await Promise.all([first,second]);await a.api.read('/api/station-plots?view=loop');assert.equal(a.requests.length,1,'prefetched manifest is reused');await flush();
 let fresh;const pending=new Promise(r=>fresh=r);const b=setup(()=>pending);let received;const clockSyncs=[];
 b.context.window.WeatherSun={sync:(...args)=>clockSyncs.push(args)};
 b.api.subscribe('/api/station-plots?view=loop',d=>received=d);
 const saved=await b.api.read('/api/station-plots?view=loop');assert.equal(saved._savedCopy,true,'repeat visit can paint a saved copy before network completes');assert.equal(received,undefined);
 assert.equal(clockSyncs.length,0,'a cached manifest cannot reset the sun clock');
 fresh(new Response(JSON.stringify({history:[{hour:'new'}],serverTime:'2026-11-21T14:01:00Z'})));await flush();assert.equal(received.history[0].hour,'new');assert.equal(received._savedCopy,undefined,'network update is no longer marked saved');
 assert.equal(clockSyncs.length,1);assert.equal(clockSyncs[0][0],'2026-11-21T14:01:00Z');assert.equal(typeof clockSyncs[0][1],'number');
 const c=setup(()=>Promise.reject(Error('Offline')));const retained=await c.api.read('/api/station-plots?view=loop');assert.equal(retained._savedCopy,true);await flush();
 await assert.rejects(c.api.read('/api/unknown'),/Unknown prepared/);
 await assert.rejects(c.api.read('/api/observations/current'),/Unknown prepared/);
 await assert.rejects(c.api.read('/api/observations/rtma'),/Unknown prepared/);
 assert.ok(deleted.includes('/api/observations/rtma'),'retired RTMA snapshot is cleared');
 assert.ok(deleted.includes('/api/observations/current'),'retired observation cache is cleared');
 assert.ok(deleted.includes('/api/mesonet')&&deleted.includes('/api/rtmetar'),'retired station snapshots are cleared');
 await assert.rejects(c.api.read('/api/rtmetar'),/Unknown prepared/);
 await assert.rejects(c.api.read('/api/mesonet'),/Unknown prepared/);
 let clock=Date.parse("2026-12-12T23:46:00Z");
 const scheduled=setup(()=>Promise.resolve(new Response('{"periods":["Tonight"]}')));
 scheduled.context.Date=class extends Date { static now(){return clock;} };
 await scheduled.api.read("/api/forecast");
 for(let minute=1;minute<15;minute++){
  clock+=60000;
  await scheduled.api.read("/api/forecast");
 }
 assert.equal(scheduled.requests.length,1,"reuse forecast on focus until the next cycle");
 clock+=60000;
 await scheduled.api.read("/api/forecast");
 assert.equal(scheduled.requests.length,2,"forecast refreshes every 15 minutes");
 await flush();
 await scheduled.api.read("/api/forecast",{force:true});
 assert.equal(scheduled.requests.length,3,"manual refresh remains available");
 let attempts=0;
 const timeout=setup(async(url,options)=>{
  assert.equal(options.signal.timeout,15000);
  if(!attempts++)throw Error('timeout');
  return new Response('{"periods":["Tonight"]}');
 });
 timeout.context.window.AbortSignal={timeout:ms=>({timeout:ms})};
 await assert.rejects(timeout.api.read("/api/forecast",{force:true}),/timeout/);
 assert.equal((await timeout.api.read("/api/forecast",{force:true})).periods[0],"Tonight");
 const noStorage=setup(()=>Promise.resolve(new Response(JSON.stringify({periods:['forecast']}))),true);assert.equal((await noStorage.api.read('/api/forecast')).periods[0],'forecast');
 cacheRows.clear();
 const hour=3600000;
 const radarUrl='/api/radar?site=KMPX';
 for(const url of ['/api/current','/api/station-plots?view=loop',radarUrl,'/api/satellite/truecolor','/api/forecast','/api/air-quality']){
  await cache.put(url,new Response('{"saved":true}',{headers:{'X-Weather-Saved-At':String(Date.now()-3*hour)}}));
 }
 const expired=radarUrl+'&product=composite';
 await cache.put(expired,new Response('{"expired":true}',{headers:{'X-Weather-Saved-At':String(Date.now()-7*hour)}}));
 const returning=setup(()=>Promise.resolve(new Response('{"fresh":true}')));
 const savedVisit=setup(()=>Promise.reject(Error('Slow connection')));
 for(const url of [...cacheRows.keys()].filter(url=>url!==expired)){
  const data=await savedVisit.api.read(url);
  assert.equal(data.saved,true,`${url} can paint after three hours away`);
  assert.equal(data._savedCopy,true);
 }
 assert.equal((await returning.api.read(expired)).fresh,true,'expired imagery waits for a new snapshot');
 await flush();
 cacheRows.clear();
 await assert.rejects(c.api.read('/api/observation-stations?view=mesonet'),/Unknown prepared/);
 const manifests={frames:[{id:'one',url:'/api/prepared/old.bin'},{id:'two',url:'/api/prepared/new.bin'}],site:'KMPX'};
 let releaseForecast;
 const slowForecast=new Promise(resolve=>{releaseForecast=resolve;});
 const warm=setup(async url=>{
  if(url==='/api/forecast')return slowForecast;
  if(url.startsWith('/api/prepared/'))return new Response(JSON.stringify({meta:{site:'KMPX',id:url.includes('new')?'two':'one'}}));
  return new Response(JSON.stringify(url.includes('radar')?manifests:url.includes('satellite')?{frames:[{url:'/api/prepared/old-sat.jpg'},{url:url.endsWith('/truecolor')?'/api/prepared/sat.jpg':'/api/prepared/alternate.jpg'}]}:url==='/api/air-quality'?{frames:[{url:'/api/prepared/airq.png'}]}:{history:[],frames:[]}));
 });
 const priming=warm.api.prime();
 for(let i=0;i<8;i++)await flush();
 assert.equal(warm.idle.length,3,'a slow forecast does not delay warming the default radar, satellite, and Air Q frames');
 await assert.rejects(warm.api.read('/api/observations'),/Unknown prepared/);
 assert.ok(!warm.requests.includes('/api/observations')&&deleted.includes('/api/observations'),'the retired hourly summary is cleared and never requested');
 assert.ok(!warm.requests.includes('/api/metar-usa')&&deleted.includes('/api/metar-usa'),'the retired national product is cleared and never requested');
 assert.ok(!warm.requests.includes('/api/observations/rtma'),'startup never fetches the retired RTMA trial');
 assert.ok(deleted.includes('/api/expmetar'),'retired experimental map cache is cleared');
 assert.ok(!warm.requests.some(url=>url.startsWith('/api/nws/')),'travel weather is fetched only on demand');
 for(const url of ['/api/hrmetar','/api/hourly','/api/lamp','/api/satellite/ntmicro']){
  await assert.rejects(warm.api.read(url),/Unknown prepared/);
  assert.ok(!warm.requests.includes(url)&&deleted.includes(url),'retired data is cleared');
 }
 assert.ok(!warm.requests.includes('/api/rtmetar')&&!warm.requests.includes('/api/mesonet'),'startup never requests retired station products');
 assert.ok(['/api/station-plots?view=loop','/api/forecast','/api/air-quality','/api/radar?site=KMPX','/api/satellite/truecolor'].every(url=>warm.requests.includes(url)),'default and retained views prime their prepared manifests');
 assert.ok(!warm.requests.includes('/api/satellite/02')&&deleted.includes('/api/satellite/02'),'the retired Visible Red manifest is cleared and never requested');
 assert.equal(warm.requests[0],'/api/current','the default tab starts its prepared read first');
 assert.ok(!warm.requests.includes('/api/airport-observations')&&!warm.requests.includes('/api/rapmet'),'removed observations and RAPMET do not preload');
 assert.ok(!warm.requests.some(url=>url.startsWith('/api/prepared/')) && warm.imageReads.length===0,'no image transfers before the browser is idle');
 assert.ok(warm.requests.includes(radarUrl+'&product=composite'),'composite radar manifest is ready before selecting the product');
 const dayCloudPhase='/api/satellite/dcphase';
 await assert.rejects(warm.api.read(dayCloudPhase),/Unknown prepared/);
 assert.ok(!warm.requests.includes(dayCloudPhase)&&deleted.includes(dayCloudPhase),'Day Cloud Phase is cleared and never requested');
 assert.ok(warm.requests.indexOf('/api/station-plots?view=loop')<warm.requests.indexOf('/api/radar?site=KMPX'),'hourly maps are not queued behind imagery');
 warm.context.window.navigator={connection:{saveData:true}};
 for(const callback of warm.idle)callback();
 await flush();
 assert.equal(warm.imageReads.length,0,'Data Saver skips image warming');
 assert.ok(!warm.requests.includes('/api/prepared/new.bin'),'Data Saver also skips radar binaries');
 warm.context.window.navigator.connection.saveData=false;
 const before=warm.requests.length;
 for(const callback of warm.idle)callback();
 await warm.api.radar(manifests.frames[1],manifests);
 assert.equal(warm.requests.length,before+1,'the latest radar scan is warmed and reused');
 assert.deepEqual(new Set(warm.imageReads),new Set(['/api/prepared/sat.jpg','/api/prepared/airq.png']),'only the default satellite and Air Q frames are warmed');
 releaseForecast(new Response('{"periods":[]}'));
 await priming;
 console.log('Prepared data checks passed: shared requests, persistent saved snapshots, fresh subscriptions, failure retention, disabled storage fallback, preloading and decoded radar reuse.');
})().catch(e=>{console.error(e);process.exitCode=1;});
