'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),viewer=require('./metro_viewer');
// Both metro fixtures have valid cloud reports for every airport in the loop.
(async()=>{
 for(const file of ['metro-20261113-20z.json','metro-20261113-21z.json'])for(const width of [320,375,1870]){
  const data=JSON.parse(fs.readFileSync('tests/fixtures/'+file));
  const v=viewer(data,{width});await v.load();await v.mode('clouds');
  for(const zoom of [7.5,8,8.5,9,9.5,10,12]){
   v.zoom(zoom);
   for(let frame=0;frame<4;frame++){
    v.frame(frame);
    const expected=data.history.slice(-4)[frame].stations.filter(v.inViewport);
    assert.deepEqual(v.ids(),expected.map(s=>s.station).sort(),`${file}, width ${width}, zoom ${zoom}, frame ${frame}`);
    for(const station of expected){
     assert.deepEqual(Array.from(v.marker(station.station).position),[station.lat,station.lon]);
    }
   }
  }
 }
 console.log('CLOUDS shows every in-view airport across 168 frame, zoom, and viewport combinations.');
})().catch(error=>{console.error(error);process.exitCode=1;});
