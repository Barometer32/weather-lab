"use strict";
const assert=require("node:assert/strict"),fs=require("fs"),vm=require("vm");
const app=fs.readFileSync("static/app.js","utf8");
const nodes=new Map();
const element=()=>({hidden:false,children:[],append(...args){this.children.push(...args);},
  replaceChildren(){this.children=[];},addEventListener(){},setAttribute(){}});
function get(id){if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);}
const events={},listeners={},timers=new Map(),requests=[];
let now=Date.parse("2026-12-12T17:59:59-06:00"),delay=0;
const context={
  Date:class extends Date{static now(){return now-delay;}},Intl,console,
  document:{hidden:false,createElement:element,getElementById:get,addEventListener(k,f){events[k]=f;}},
  window:{WeatherFullscreen:{attach(){}}, WeatherSun:{now:()=>now},
    addEventListener(k,f){events[k]=f;},WeatherPrepared:{
      subscribe(k,f){listeners[k]=f;},prime(){},
      read(url,options){requests.push({url,options});return new Promise(()=>{});}
    }},
  setTimeout(f,ms){timers.set(f,ms);return f;},clearTimeout(f){timers.delete(f);},setInterval(){}
};
vm.runInNewContext(app,context);
const first=()=>get("forecast-periods").children[0].children[0].children[0].textContent;
const forecast={updatedAt:"2026-12-12T23:16:00Z",checkedAt:"2026-12-12T23:55:00Z",periods:[
  {name:"This Afternoon",endTime:"2026-12-12T18:00:00-06:00"},
  {name:"Tonight",endTime:"2026-12-13T06:00:00-06:00"},
  {name:"Sunday",endTime:"2026-12-13T18:00:00-06:00"}
]};
listeners["/api/forecast"](forecast);
vm.runInNewContext('selectTab("forecast")',context);
assert.equal(first(),"This Afternoon");
assert.ok([...timers.values()].includes(61000),"next forecast read at 6:01 PM CT");
const pending=requests.length;
now=Date.parse("2026-12-12T20:55:00-06:00");
events.visibilitychange();
assert.equal(first(),"Tonight","resume must discard expired periods before even a hung request finishes");
assert.equal(requests.length,pending,"no duplicate in-flight requests");
assert.equal(get("forecast-updated").textContent,"NWS issued Dec 12, 5:16 PM CST");
assert.equal(get("forecast-status").hidden,false);
delay=3600000;
now=Date.parse("2026-12-13T05:59:59-06:00");
listeners["/api/forecast"]({...forecast,checkedAt:"2026-12-13T11:55:00Z"});
assert.equal(first(),"Tonight");
assert.equal(get("forecast-status").hidden,true);
const timer=[...timers].find(([,ms])=>ms===1000);
assert.ok(timer,"schedule the expiration even when the phone clock is slow");
now+=1000;
vm.runInNewContext("forecastBusy=false",context);
timer[0]();
assert.equal(requests.length,pending,"expiration by itself makes no request");
assert.equal(first(),"Sunday");
console.log("Foreground, expiry, stalled refresh and Central time checks passed.");
