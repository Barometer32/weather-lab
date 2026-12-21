"use strict";
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const nodes=new Map(),selected=[],windowEvents={};let sourceFetches=0;const cloudSelections=[],airSelections=[];
function node(){return{hidden:false,tabIndex:0,events:{},textContent:'',writes:[],classList:{contains(){return false;},add(){},remove(){}},setAttribute(k,v){this[k]=v;this.writes.push([k,v]);},getAttribute(k){return this[k]||null;},addEventListener(k,f){this.events[k]=f;},focus(){this.focused=true;}};}
function get(id){assert.ok(!['metar','tab-metar','cont','tab-cont','exp','tab-exp','metar-clouds','tab-metar-clouds','mesonet','tab-mesonet','observations','tab-observations','nws','tab-nws','forecast','tab-forecast'].includes(id),'Removed UI accessed');if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);}
const context={document:{getElementById:get,addEventListener(){},hidden:false,body:{classList:{toggle(){}}}},Intl,Date,Math,Map,Set,window:{addEventListener(name,callback){windowEvents[name]=callback;},WeatherAirQuality:{select(id){airSelections.push(id);}},WeatherCloudHeights:{select(id){cloudSelections.push(id);}},WeatherFullscreen:{attach(){}},WeatherCurrent:{refresh(){selected.push('current');}},WeatherMetars:{select(id){if(id==="clouds")selected.push(id);}},WeatherPrepared:{subscribe(){},prime(){}}},WeatherCloudViews:{select(id){selected.push(id);}},fetch(){sourceFetches++;throw Error('Unexpected startup fetch');},setTimeout(){},setInterval(){},clearTimeout(){}};
const intervals=new Map(),subscriptions=new Map();
context.setInterval=(cb,ms)=>intervals.set(ms,cb);
context.window.WeatherPrepared.subscribe=(path,cb)=>subscriptions.set(path,cb);
vm.runInNewContext(fs.readFileSync('static/app.js','utf8'),context);
assert.equal(selected[0],'current');assert.equal(get('current').hidden,false);
for(const id of ['clouds','radar','satellite','nbm','air-quality'])assert.equal(get(id).hidden,true);
get('tab-current').events.keydown({key:'ArrowRight',preventDefault(){}});
assert.equal(get('clouds').hidden,false);assert.equal(get('current').hidden,true);
assert.equal(selected.at(-1),'clouds');assert.equal(get('tab-clouds').focused,true);
assert.equal(sourceFetches,0);
get('tab-clouds').events.keydown({key:'End',preventDefault(){}});
assert.equal(get('air-quality').hidden,false);assert.equal(get('tab-air-quality').focused,true);
get('tab-air-quality').events.click();assert.equal(get('air-quality').hidden,false);
windowEvents.pageshow({persisted:true});
assert.equal(get('current').hidden,false);
assert.equal(get('air-quality').hidden,true);
get('tab-air-quality').events.click();assert.equal(get('air-quality').hidden,false);assert.equal(airSelections.at(-1),'air-quality');
assert.equal(sourceFetches,0);
get('tab-satellite').events.keydown({key:'Home',preventDefault(){}});
assert.equal(selected.at(-1),'current');assert.equal(get('tab-current').focused,true);
console.log('Weather tab checks passed: CURRENT first on load and restore, with keyboard navigation.');

// Keep a selected earlier True Color frame across a manifest refresh.
(async()=>{
  get('satellite-timeline').style={setProperty(){}};
  get('satellite').hidden=false;
  const manifest={frames:[0,1,2].map(i=>({time:new Date(1760000000000+i*300000).toISOString(),url:String(i)})),
    boundaries:[],width:1600,height:900,label:'True Color',sourceUrl:'test'};
  context.window.WeatherPrepared.read=async endpoint=>{
    assert.equal(endpoint,'/api/satellite/truecolor');
    return manifest;
  };
  context.window.WeatherPrepared.image=async()=>({naturalWidth:1600,naturalHeight:900});
  context.L={imageOverlay:()=>({addTo(){return this;},setOpacity(){}})};
  await vm.runInNewContext('satelliteMap={}; loadSatellite()',context);
  assert.equal(get('satellite-timeline').value,'2');
  get('satellite-timeline').events.input({target:{value:'0'}});
  await vm.runInNewContext('loadSatellite(true)',context);
  assert.equal(get('satellite-timeline').value,'0');
  assert.match(get('satellite-status').textContent,/True Color/);
  let checked=0;
  const path='/api/satellite/truecolor';
  context.window.WeatherPrepared.read=async(endpoint,{force})=>{
    if(force){checked++;subscriptions.get(endpoint)(manifest);}
    return manifest;
  };
  context.document.hidden=true;
  intervals.get(15000)();
  assert.equal(checked,0);
  context.document.hidden=false;
  function addFrame(i){
    manifest.frames.push({time:new Date(1760000000000+i*300000).toISOString(),url:String(i)});
    intervals.get(15000)();
  }
  addFrame(3);
  await new Promise(r=>setImmediate(r));
  assert.equal(checked,1);
  assert.equal(get('satellite-timeline').value,'0');
  assert.equal(get('satellite-timeline').max,'3');
  get('satellite-timeline').events.input({target:{value:'3'}});
  addFrame(4);
  await new Promise(r=>setImmediate(r));
  assert.equal(get('satellite-timeline').value,'4');
})().catch(error=>{console.error(error);process.exitCode=1;});
