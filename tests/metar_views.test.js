'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function element(){return{value:'',events:{},children:[],hidden:false,disabled:false,textContent:'',style:{setProperty(){}},setAttribute(k,v){this[k]=v;},append(...v){this.children.push(...v);},addEventListener(k,f){this.events[k]=f;}};}
const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
// Generic airports exercise the individual CLOUDS display.
const stations=[{station:'KAAA',lat:3,lon:1,time:'2026-10-24T17:53:00Z',reportType:'METAR',tempF:71,dewpointF:50,wind:{speedMph:7,direction:270},layers:[{cover:'BKN',baseFtAGL:2700}]},{station:'KNEAR',lat:3.01,lon:1,time:'2026-10-24T17:53:00Z',reportType:'METAR',tempF:70,dewpointF:49,wind:{speedMph:0},layers:[{cover:'CLR',baseFtAGL:null}]},{station:'KBBB',lat:9,lon:2,time:'2026-10-24T17:53:00Z',reportType:'METAR',tempF:72,dewpointF:51,wind:{speedMph:10,direction:225},layers:[{cover:'OVC',baseFtAGL:25000}]}];
let data={checkedAt:'2026-10-24T18:01:00Z',serverTime:'2026-10-24T18:02:00Z',history:Array.from({length:12},(_,i)=>({hour:new Date(Date.UTC(2026,9,24,7+i)).toISOString(),stations:stations.map(s=>({...s,tempF:i===0?100:s.tempF}))}))};
let reads=0,fail=false,shown=[],zoomed=false,fullConfig,subscriber,created=0;const callbacks={};
const map={setView(){return this;},fitBounds(){return this;},getSize(){return{x:1000,y:700};},on(name,fn){callbacks[name]=fn;},latLngToContainerPoint([lat,lon]){return{x:zoomed?(lat-3)*10000+100:lat*50,y:lon*50};},invalidateSize(){}};
const context={window:{WeatherPrepared:{read:async(url)=>{reads++;if(fail)throw Error('Unavailable');return data;},subscribe(url,fn){if(url==='/api/station-plots?view=loop')subscriber=fn;}},WeatherFullscreen:{attach(c){fullConfig=c;}},WeatherSun:{sync(){}},addEventListener(){}},document:{getElementById:get,createElement:element,hidden:false},Intl,Math,Date,Number,Map,Set,setTimeout(){},setInterval(){},L:{map:()=>map,tileLayer:()=>({addTo(){}}),layerGroup:()=>({addTo(){return this;},clearLayers(){throw Error("Do not rebuild every marker on zoom");},removeLayer(marker){shown=shown.filter(s=>s!==marker);}}),divIcon:x=>x,marker:(position,config)=>{created++;return{position,...config,bindPopup(popup){this.popup=popup;return this;},addTo(){shown.push(this);return this;},setIcon(icon){this.icon=icon;return this;},setLatLng(position){this.position=position;return this;},setPopupContent(popup){this.popup=popup;return this;}};}}};
for(const path of ['static/metar-model.js','static/metar-views.js'])vm.runInNewContext(fs.readFileSync(path,'utf8'),context);
const flush=()=>new Promise(resolve=>setImmediate(resolve)),ids=()=>shown.map(s=>s.title.split(' · ')[0]);
(async()=>{
 context.window.WeatherMetars.select('clouds');await flush();
 assert.equal(shown.length,3,'Close neighboring cloud plots are both visible');
 assert.equal(reads,1);assert.equal(get('metar-timeline').max,'3');assert.equal(fullConfig.surfaceId,'metar-surface');
 const firstMarker=shown[0];
 callbacks.moveend();assert.equal(created,3,'Existing markers survive map movement');assert.equal(shown[0],firstMarker);
 const svg=shown[0].icon.html;
 assert.match(svg,/plot-sky/);
 assert.doesNotMatch(svg,/plot-temp|wind-barb/);
 assert.deepEqual(Array.from(shown[0].position),[3,1],'Station circle is anchored to the exact airport');
 const popup=shown[0].popup.children.map(n=>n.textContent).join(' ');
 assert.match(popup,/Temperature: 71.0°F/);assert.match(popup,/Dewpoint: 50.0°F/);assert.match(popup,/Wind: 7 mph from 270°/);assert.match(popup,/BKN: 2,700 ft AGL/);
 get('metar-timeline').events.input({target:{value:'2'}});const before=ids();
 get('metar-timeline').events.input({target:{value:'0'}});assert.deepEqual(ids(),before,'History label changes keep density stable');assert.equal(reads,1,'Slider does not fetch source data');
 zoomed=true;callbacks.movestart();const duringMotion=created;get('metar-timeline').events.input({target:{value:'1'}});assert.equal(created,duringMotion,'No plot rebuild during a zoom gesture');callbacks.moveend();assert.ok(ids().includes('KNEAR'),'The close neighbor stays visible when zoomed in');zoomed=false;
 get('metar-timeline').events.input({target:{value:'1'}});const hour=get('metar-time').textContent;
 data={...data,history:data.history.slice(1).concat({...data.history[11],hour:'2026-10-24T19:00:00Z'})};subscriber(data);assert.equal(get('metar-timeline').value,'0');assert.equal(get('metar-time').textContent,hour.replace('2/4','1/4'));
 const kept=ids();fail=true;get('refresh-metar').events.click();await flush();assert.deepEqual(ids(),kept);assert.match(get('metar-status').textContent,/Previous reports retained/);
 fail=false;
 context.window.WeatherMetars.select('clouds');await flush();
 assert.deepEqual(ids().sort(),['KAAA','KBBB','KNEAR'],'Overlapping stations remain visible after a refresh');
 for(const marker of shown){
  assert.match(marker.icon.html,/class="plot-sky"/);
  if(!marker.title.startsWith('KNEAR'))assert.match(marker.icon.html,/class="plot-ceiling" x="20" y="12" text-anchor="start"/);
  assert.doesNotMatch(marker.icon.html,/plot-temp|wind-barb/);
 }
 zoomed=true;callbacks.moveend();
 const clear=shown.find(s=>s.title.startsWith('KNEAR ·'));
 assert.ok(clear,'clear-sky airports now remain eligible in CLOUDS');
 assert.match(clear.icon.html,/sky-outline/);assert.doesNotMatch(clear.icon.html,/sky-fill|plot-ceiling/);
 zoomed=false;callbacks.moveend();const cloudIds=ids();
 get('metar-timeline').events.input({target:{value:'0'}});assert.deepEqual(ids(),cloudIds,'cloud station density is stable across the loop');
 const extra=(station,lat,lon,layers)=>({station,lat,lon,layers,tempF:60,dewpointF:50});
 data={...data,history:data.history.map((frame,i)=>({...frame,stations:frame.stations.concat(
  extra('KUNKNOWN',12,3,[]),
  extra('KBASE',14,5,[{cover:'BKN',baseFtAGL:null}]),
  extra('KSWITCH',16,7,i===data.history.length-4?[]:[{cover:'OVC',baseFtAGL:2000}]),
  extra('KVALID',18,9,[{cover:'SCT',baseFtAGL:4000}])
 )}))};subscriber(data);
 assert.ok(ids().includes('KVALID'),'valid scattered cover needs no ceiling height');
 for(let i=0;i<4;i++){
  get('metar-timeline').events.input({target:{value:String(i)}});
  for(const id of ['KUNKNOWN','KBASE'])assert.ok(!ids().includes(id),'a station with no usable cloud data stays hidden: '+id);
  assert.equal(ids().includes('KSWITCH'),i!==0,'a missing cloud report removes only its own hour');
  assert.ok(shown.every(s=>!s.icon.html.includes('?')),'no question-mark cloud markers remain');
 }
 context.window.WeatherMetars.refresh();await flush();
 const stp={...stations[0],station:'KSTP',lat:13,lon:10},sgs={...stp,station:'KSGS',lat:13.01};
 let roomy=false;map.latLngToContainerPoint=([lat,lon])=>({x:lat===13?600:lat===13.01?(roomy?800:610):lat*40,y:lat>=13?500:lon*50});
 data={...data,history:data.history.slice(-4).map(frame=>({...frame,stations:[...stations,stp,sgs]}))};subscriber(data);
 context.window.WeatherMetars.select('clouds');await flush();
 assert.ok(ids().includes('KSTP')&&ids().includes('KSGS'),'Both neighboring airports show in a crowded viewport');
 roomy=true;callbacks.moveend();assert.ok(ids().includes('KSTP')&&ids().includes('KSGS'),'Both airports stay visible when zoom creates room');

 const fcm={...stations[0],station:'KFCM',lat:21,lon:1,layers:[{cover:'BKN',baseFtAGL:10000}]};
 const msp={...stations[0],station:'KMSP',lat:22,lon:1};
 let fcmX=165;
 map.latLngToContainerPoint=([lat])=>({x:lat===21?fcmX:200,y:200});
 data={...data,history:data.history.map(frame=>({...frame,stations:[fcm,msp]}))};subscriber(data);
 context.window.WeatherMetars.select('clouds');await flush();
 assert.ok(ids().includes('KFCM')&&ids().includes('KMSP'),'Both priority plots fit when their labels clear the neighboring circle');
 assert.match(shown.find(marker=>marker.title.startsWith('KFCM')).icon.html,/>10<\/text>/);
 fcmX+=6;callbacks.moveend();
 assert.ok(ids().includes('KMSP')&&ids().includes('KFCM'),'An overlapping ceiling label does not hide either airport');

 const stpNearby={...stp,lat:23};
 let stpX=226;
 map.latLngToContainerPoint=([lat])=>lat===23?{x:stpX,y:192}:{x:200,y:200};
 data={...data,history:data.history.map((frame,i)=>({...frame,stations:[
   {...msp,layers:[{cover:'BKN',baseFtAGL:i===3?10000:9000}]},stpNearby,
 ]}))};subscriber(data);
 context.window.WeatherMetars.select('clouds');await flush();
 for(const [frame,height] of [[2,9],[3,10]]){
   get('metar-timeline').events.input({target:{value:String(frame)}});
   assert.ok(ids().includes('KMSP'));
   assert.ok(ids().includes('KSTP'),'KSTP still shows when KMSP’s ceiling label widens');
   assert.match(shown.find(marker=>marker.title.startsWith('KMSP')).icon.html,new RegExp(`>${height}</text>`));
 }
 stpX=233;callbacks.moveend();
 assert.ok(ids().includes('KMSP')&&ids().includes('KSTP'),'Both stations stay visible when the labels have more room');
 console.log('METAR CLOUDS passed: exact anchors, overlapping stations, stable timeline, zoom and refresh retention.');

 const airport=(station,lat,lon)=>({...msp,station,lat,lon});
 const mspPlot=airport('KMSP',44.8852,-93.2313);
 const rst=airport('KRST',43.904,-92.4921);
 const rwf=airport('KRWF',44.5483,-95.0804);
 const nearby=airport('KBDH',rwf.lat+.32,rwf.lon); // Mock a second city about 22 miles from Redwood Falls.
 const otherMetro=['KFCM','KMIC','KSTP','KSGS','KANE','KZIN'];
 const reports=[
   rst,mspPlot,rwf,nearby,
   airport('KDLH',46.8435,-92.1866),airport('KJMR',45.8885,-93.2690),
   airport('KFCM',44.8321,-93.4705),airport('KMIC',45.0623,-93.3511),
   airport('KSTP',44.9345,-93.0600),airport('KSGS',44.8571,-93.0328),airport('KANE',45.145,-93.211),
   airport('KZIN',mspPlot.lat+.425,mspPlot.lon),airport('KZOT',mspPlot.lat+.44,mspPlot.lon),
   airport('KAXN',45.8680,-95.3940),airport('KBRD',46.4021,-94.1273),airport('KLSE',43.879,-91.2567),
 ];
 const missingHour=new Map([['KAXN',0],['KBRD',2],['KLSE',3]]);
 const positions=new Map(reports.map((station,i)=>[station.lat,100+55*i]));
 positions.set(rst.lat,189);
 positions.set(rwf.lat,280);
 positions.set(nearby.lat,960);
 map.latLngToContainerPoint=([lat])=>({x:positions.get(lat),y:200});
 data={...data,history:data.history.map((frame,i)=>({...frame,stations:reports
   .filter(station=>missingHour.get(station.station)!==i)
   .map(station=>({...station,tempF:31+i,dewpointF:23,
     wind:station.station==='KMSP'&&i===1?{speedMph:20,direction:90}:{speedMph:0},
     reportType:i===1&&station.station==='KDLH'?'SPECI':'METAR'}))
 }))};subscriber(data);
 assert.ok(otherMetro.every(id=>ids().includes(id)),'The metro airports stay visible in CLOUDS');
 context.window.WeatherMetars.select('metar');await flush();
 const plots=()=>shown.filter(marker=>marker.icon.html.includes('combined-station-plot'));
 const plotted=id=>plots().find(marker=>marker.title.startsWith(id+' ·'));
 const plotIds=()=>plots().map(marker=>marker.title.split(' · ')[0]).sort();
 const eligibleIds=['KJMR','KMSP','KRST','KRWF','KZOT'];
 for(let i=0;i<4;i++){
   get('metar-plots-timeline').events.input({target:{value:String(i)}});
   assert.deepEqual(plotIds(),eligibleIds.filter(id=>id!=='KRST'),'A screen collision in one hour keeps the lower-priority station out of the whole loop');
 }
 assert.match(plotted('KMSP').icon.html,/class="plot-temp"[^>]*>34<\/text>/);
 assert.match(plotted('KMSP').icon.html,/class="plot-dew"[^>]*>23<\/text>/);
 get('metar-plots-timeline').events.input({target:{value:'1'}});
 assert.match(plotted('KMSP').icon.html,/wind-barb/);

 positions.set(rst.lat,100);
 callbacks.moveend();
 assert.deepEqual(plotIds(),eligibleIds,'Zooming in resolves screen collisions while keeping the 25-mile regional spacing');
 assert.deepEqual(Array.from(plotted('KMSP').position),[mspPlot.lat,mspPlot.lon]);
 positions.set(mspPlot.lat,-20);
 callbacks.moveend();
 assert.deepEqual(plotIds(),eligibleIds.filter(id=>id!=='KMSP'),'Panning off KMSP does not reveal another metro station');
 positions.set(mspPlot.lat,155);
 callbacks.moveend();

 get('metar-plots-timeline').events.input({target:{value:'0'}});
 assert.match(plotted('KMSP').icon.html,/class="plot-temp"[^>]*>31<\/text>/);
 assert.equal(get('metar-timeline').value,'3','The CLOUDS timeline is independent of METAR PLOTS');
 const completeMetro=data;
 data={...data,history:data.history.map((frame,i)=>i!==3?frame:{...frame,stations:frame.stations.filter(s=>s.station!=='KMSP')})};
 subscriber(data);
 for(let i=0;i<4;i++){
   get('metar-plots-timeline').events.input({target:{value:String(i)}});
   assert.deepEqual(plotIds(),eligibleIds.filter(id=>id!=='KMSP'),'A missing KMSP report leaves the metro empty for the whole loop');
 }
 data=completeMetro;subscriber(data);
 assert.deepEqual(plotIds(),eligibleIds,'KMSP returns when all four reports are available');
 console.log('METAR PLOTS passed: four-hour report continuity, stable station spacing and independent CLOUDS timeline.');
})().catch(e=>{console.error(e);process.exitCode=1;});
