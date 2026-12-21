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
const first=()=>get("nbm-periods").children[0].children[0].children[0].textContent;
const forecast={initializedAt:"2026-12-12T22:00:00Z",staleAt:"2026-12-13T02:00:00Z",checkedAt:"2026-12-12T23:55:00Z",periods:[
  {name:"This Afternoon",endTime:"2026-12-12T18:00:00-06:00"},
  {name:"Tonight",endTime:"2026-12-13T06:00:00-06:00"},
  {name:"Sunday",endTime:"2026-12-13T18:00:00-06:00"}
]};
listeners["/api/nbm"](forecast);
vm.runInNewContext('selectTab("nbm")',context);
assert.equal(first(),"This Afternoon");
listeners["/api/nbm"]({...forecast,initializedAt:"2026-12-12T23:00:00Z", staleAt:undefined, _savedCopy:true});
assert.equal(get("nbm-updated").textContent,"Initialized Dec 12, 4:00 PM CST");
now=Date.parse("2026-12-12T19:12:00-06:00");
events.visibilitychange();
assert.equal(get("nbm-status").hidden,true,"late 6 PM model can still publish after 7 PM");
const pending=requests.length;
now=Date.parse("2026-12-12T20:55:00-06:00");
events.visibilitychange();
assert.equal(first(),"Tonight","resume must discard expired periods before even a hung request finishes");
assert.equal(requests.length,pending,"no duplicate in-flight requests");
assert.equal(get("nbm-updated").textContent,"Initialized Dec 12, 4:00 PM CST");
assert.equal(get("nbm-status").hidden,false);
delay=3600000;
now=Date.parse("2026-12-13T05:59:59-06:00");
listeners["/api/nbm"]({...forecast,initializedAt:"2026-12-13T10:00:00Z",staleAt:"2026-12-13T14:00:00Z"});
assert.equal(first(),"Tonight");
assert.equal(get("nbm-status").hidden,true);
now+=1000;
events.visibilitychange();
assert.equal(first(),"Sunday");
assert.equal(requests.length,pending,"expiry never duplicates a pending request");
console.log("NBM foreground, expiry, stalled refresh and Central time checks passed.");
