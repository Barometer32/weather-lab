'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let saved=null,blocked=false;
const context={window:{localStorage:{getItem(){if(blocked)throw Error('Unavailable');return saved;},setItem(k,v){if(blocked)throw Error('Unavailable');assert.equal(k,'weather-radar-default-v1');saved=v;}}},Number,Math,JSON,Array};
vm.runInNewContext(fs.readFileSync('static/metar-model.js','utf8'),context);
vm.runInNewContext(fs.readFileSync('static/default-views.js','utf8'),context);
const model=context.window.WeatherStationModel,views=context.window.WeatherDefaultViews;
const airports=[{station:'KFCM',lat:44.8272,lon:-93.4571},{station:'KMIC',lat:45.0619,lon:-93.3539},{station:'KMSP',lat:44.8831,lon:-93.2289}];
const sites=airports.map(station=>{
 const feet=Array.from({length:12},(_,i)=>model.combinedFootprint({...station,tempF:i===0?-12:53,dewpointF:i===0?-20:38,layers:[{cover:'BKN',baseFtAGL:12000}],wind:{direction:i*30,speedKnots:20}}));
 return{station,f:{left:Math.min(...feet.map(f=>f.left)),right:Math.max(...feet.map(f=>f.right)),top:Math.min(...feet.map(f=>f.top)),bottom:Math.max(...feet.map(f=>f.bottom))}};
});
function project(lat,lon,z){const world=256*2**z,s=Math.sin(lat*Math.PI/180);return{x:(lon+180)/360*world,y:(.5-Math.log((1+s)/(1-s))/(4*Math.PI))*world};}
function boxes(view,size,rows=sites){const center=project(...view.center,view.zoom);return rows.map(({station,f})=>{const p=project(station.lat,station.lon,view.zoom);return{left:p.x-center.x+size.x/2+f.left,right:p.x-center.x+size.x/2+f.right,top:p.y-center.y+size.y/2+f.top,bottom:p.y-center.y+size.y/2+f.bottom};});}
const overlaps=b=>b.some((a,i)=>b.slice(0,i).some(c=>a.left<c.right+2&&a.right>c.left-2&&a.top<c.bottom+2&&a.bottom>c.top-2));
for(const size of [{x:1800,y:720},{x:375,y:560},{x:320,y:400}]){
 const view=views.metar(sites,size),b=boxes(view,size);
 assert.ok(!overlaps(b),'All three reserved station plots clear each other');
 assert.ok(b.every(b=>b.left>=16-1e-7&&b.right<=size.x-16+1e-7&&b.top>=16-1e-7&&b.bottom<=size.y-16+1e-7),'All plots fit in the initial phone/desktop viewport');
 assert.ok(overlaps(boxes({...view,zoom:view.zoom-.25},size)),'Opening view is the widest quarter-level zoom that keeps all three visible');
 assert.equal(view.zoom*4,Math.round(view.zoom*4));
 console.log(`${size.x}x${size.y}: initial zoom ${view.zoom}, all three nonoverlapping`);
}
assert.ok(Number.isFinite(views.metar([],{x:375,y:560}).zoom),'Absent observations still use the three airport locations as the geographic focus');
assert.equal(views.radar().zoom,8);assert.deepEqual(Array.from(views.radar().center),[44.925,-93.462]);
assert.ok(views.saveRadar([44.8,-93.4],8.5));assert.equal(views.radar().zoom,8.5);assert.deepEqual(Array.from(views.radar().center),[44.8,-93.4]);
assert.equal(views.saveRadar([91,0],8),false);assert.equal(views.saveRadar([44,-93],99),false);
saved='not JSON';assert.equal(views.radar().zoom,8);saved='{"center":[0,0],"zoom":null}';assert.equal(views.radar().zoom,8);
blocked=true;assert.equal(views.saveRadar([44,-93],8),false);assert.equal(views.radar().zoom,8);
console.log('Default view checks passed: footprint-aware initial METAR zoom and valid, persistent radar defaults with blocked-storage fallback.');

// Product defaults use independent keys and survive reloading the module.
const storage=new Map();blocked=false;
context.window.localStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)};
storage.set('weather-metar-default-v1-avgmetar',JSON.stringify({center:[44.8,-93.3],zoom:8.25}));
storage.set('weather-metar-default-v1-plots',JSON.stringify({center:[44.8,-93.3],zoom:10}));
assert.equal(views.savedMetar('plots'),null,'the broader regional view gets its own saved default');
assert.ok(views.saveMetar('plots',[44.8,-93.3],9.25));
assert.equal(views.saveMetar('avgmetar',[44.8,-93.3],8.25),false);
assert.ok(views.saveMetar('clouds',[44.9,-93.4],10));
assert.equal(views.saveMetar('madis',[45,-93.5],10.5),false);
assert.equal(views.saveMetar('unknown',[45,-93],9),false);
assert.equal(views.saveMetar('rtmetar',[45,-93],9),false);
assert.equal(views.savedMetar('rtmetar'),null);
assert.equal(views.saveMetar('mesonet',[44.9,-93.5],10),false);
assert.equal(views.satellite(),null);
assert.equal(views.saveSatellite([450,800],3),false);
assert.ok(views.saveSatellite([401,762],-0.4));
vm.runInNewContext(fs.readFileSync('static/default-views.js','utf8'),context);
assert.equal(context.window.WeatherDefaultViews.savedMetar('plots').zoom,9.25);
assert.equal(context.window.WeatherDefaultViews.savedMetar('clouds').zoom,10);
assert.equal(context.window.WeatherDefaultViews.satellite().zoom,-0.4);
assert.deepEqual(Array.from(context.window.WeatherDefaultViews.satellite().center),[401,762]);
assert.equal(context.window.WeatherDefaultViews.radar().zoom,8);

storage.set('weather-metar-default-v1-clouds','bad json');assert.equal(views.savedMetar('clouds'),null);
context.window.localStorage={getItem(){throw Error('Blocked');},setItem(){throw Error('Blocked');}};
assert.equal(views.savedMetar('plots'),null);assert.equal(views.saveMetar('plots',[45,-93],9),false);

const reservedSites=airports.map(station=>({station,f:model.combinedReservation({...station,tempF:39,dewpointF:23,wind:{speedMph:0}},{dot:true,mphBarbs:true}).bounds}));
for(const size of [{x:320,y:400},{x:375,y:560},{x:1800,y:720}]){
 const view=views.metar(reservedSites,size),reserved=boxes(view,size,reservedSites);
 assert.ok(!overlaps(reserved),'the factory view fits all three complete potential-wind reservations');
 assert.ok(reserved.every(b=>b.left>=16-1e-7&&b.right<=size.x-16+1e-7&&b.top>=16-1e-7&&b.bottom<=size.y-16+1e-7));
}
