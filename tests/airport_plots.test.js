"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
const viewer=require("./metro_viewer");
const context={window:{}};
for(const name of ["metar-model","airport-plots"])vm.runInNewContext(fs.readFileSync("static/"+name+".js","utf8"),context);
const {plot,symbol,describeWx}=context.window.WeatherAirportPlots;
const site={lat:44.945,lon:-93.343,station:"KMSP",tempF:31.8,dewpointF:19.4,wind:{speedMph:9.2,direction:270},
  wxString:"-SN BR",visibilityMi:"1.75",layers:[{cover:"SCT",baseFtAGL:300},{cover:"OVC",baseFtAGL:26000}]};
const expected={temperature:"32",dewpoint:"19",speed:"9",direction:90,weather:"-SN BR",visibility:"1.75",ceiling:"26"};
for(const [mode,mark] of Object.entries(expected)){
  assert.equal(symbol(site,mode),mark);
  const icon=plot(site,mode);
  assert.equal(icon.anchor[0],icon.size[0]/2);
  assert.equal(icon.anchor[1],icon.size[1]/2);
  assert.doesNotMatch(icon.html,/circle/);
  if(mode==="direction")assert.doesNotMatch(icon.html,/<text/);
  assert.equal(symbol({},mode),"?");
}
assert.equal(describeWx("-SN BR"),"light snow, mist");
assert.equal(symbol({wind:{speedMph:0}},"direction"),"○");
assert.equal(symbol({wind:{variable:true,speedMph:6}},"direction"),"VRB");
assert.equal(symbol({wind:{speedMph:0}},"speed"),"0");
assert.equal(symbol({layers:[...site.layers,{cover:"BKN",baseFtAGL:1000}]},"ceiling"),"1");
assert.equal(symbol({layers:[{cover:"BKN",baseFtAGL:300}]},"ceiling"),"0.3");
assert.equal(symbol({layers:[{cover:"BKN",baseFtAGL:null}]},"ceiling"),"?");
for(const cover of ["SCT","FEW","CLR"])assert.match(plot({layers:[{cover}]},"ceiling").html,/<circle/);
assert.doesNotMatch(plot({wxString:"<script>"},"weather").html,/<script>/);
(async()=>{
 const stations=[site,{...site,station:"KCFE",lat:44.9451,layers:[]},{...site,station:"KFCM",lon:-93.3431},
                 {...site,station:"KMIC"},{...site,station:"METRO",isMetro:true}];
 const data={history:Array.from({length:4},(_,i)=>({hour:new Date(Date.UTC(2026,11,16,12+i)).toISOString(),
     stations:stations.map(s=>({...s,tempF:i}))}))};
 const v=viewer(data);
 await v.mode("plots");
 const field=v.get("plots-field");
 for(let z=5;z<=13;z+=.25){
   v.zoom(z);
   for(const mode of Object.keys(expected)){
     field.value=mode;field.events.change();
     assert.deepEqual(v.ids(),["KCFE","KFCM","KMIC","KMSP"]);
     assert.equal(v.marker("KMSP").icon.html,plot(data.history[3].stations[0],mode).html);
   }
 }
 field.value="temperature";field.events.change();
 v.get("plots-timeline").events.input({target:{value:"0"}});
 assert.match(v.marker("KMSP").icon.html,/>0<\/text>/);
 assert.equal(v.reads.length,1);
 console.log("All seven airport layers retain individual reports at every zoom.");
})().catch(error=>{console.error(error);process.exitCode=1;});
