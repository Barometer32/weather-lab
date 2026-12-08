"use strict";
// METAR plots and individual cloud reports share the prepared hourly loop.
window.WeatherMetars = (() => {
  const el=id=>document.getElementById(id),model=window.WeatherStationModel;
  const time=new Intl.DateTimeFormat("en-US",{timeZone:"America/Chicago",month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZoneName:"short"});
  const endpoint="/api/station-plots?view=loop";
  const historyHours=4,metroAirports=["KMSP","KFCM","KMIC"];
  const metroPlotId=metroAirports.join("/");
  const priorityAirports=new Map([
    ["KMKT","Mankato"],["KRWF","Redwood Falls"],["KRST","Rochester"],["KSTC","St. Cloud"],["KDLH","Duluth"],
    // Keep distinct reporting points north, northwest, east, south, southwest, and southeast of the metro.
    ["KCBG","Cambridge"],["KMGG","Maple Lake"],["KRNH","New Richmond"],
    ["KLVN","Lakeville"],["KGYL","Glencoe"],["KRGK","Red Wing"],
    ["KBDH","Willmar"],["KBRD","Brainerd"],["KMML","Marshall"],["KAXN","Alexandria"],
    ["KONA","Winona"],["KAUM","Austin"],["KAEL","Albert Lea"],["KFBL","Faribault"],
    ["KFRM","Fairmont"],["KOTG","Worthington"],["KBJI","Bemidji"],["KGPZ","Grand Rapids"],["KHIB","Hibbing"],
    ["KEAU","Eau Claire"],["KLSE","La Crosse"],["KMCW","Mason City"],["KFSD","Sioux Falls"],["KFAR","Fargo"],
  ]);
  const prioritySpacing=30,regionalSpacing=52;
  const plotExclusions=new Set(["KSGS","KSTP","KANE"]);
  const regionalView=[[43.68,-95.4],[46.85,-92.18]];
  const windPlotOptions={dot:true,mphBarbs:true,compact:true};
  const cloudAvailable=station=>["CLR","SKC","NSC","NCD","CAVOK","FEW","SCT","BKN","OVC","VV"].includes(model.skyCode(station))&&model.cloudPlotLabel(station)!=="?";
  const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  let data,sourceData,activeView,busy=false;
  function average(values){
    return values.every(Number.isFinite)?values.reduce((sum,value)=>sum+value,0)/values.length:null;
  }
  function averageWind(reports){
    const winds=reports.map(report=>{
      const {speedKnots,speedMph,direction,variable}=report.wind??{};
      return {speed:Number.isFinite(speedKnots)?speedKnots*1.150779448:speedMph,direction,variable};
    });
    if(winds.some(({speed})=>!Number.isFinite(speed)||speed<0))return {};
    const speedMph=average(winds.map(wind=>wind.speed));
    if(speedMph===0)return {speedMph};
    const moving=winds.filter(wind=>wind.speed>0);
    if(moving.some(wind=>wind.variable||!Number.isFinite(wind.direction))){
      return {speedMph,variable:moving.some(wind=>wind.variable)};
    }
    // Average the reported speeds and use a speed-weighted circular mean for bearing.
    const radians=Math.PI/180;
    let east=0,north=0;
    for(const {speed,direction} of moving){
      east+=speed*Math.sin(direction*radians);
      north+=speed*Math.cos(direction*radians);
    }
    if(Math.hypot(east,north)<.05)return {speedMph,variable:true};
    return {speedMph,direction:(Math.atan2(east,north)/radians+360)%360};
  }
  function metroPlot(stations,hour){
    const reports=metroAirports.map(id=>stations.get(id));
    if(reports.some(report=>!report))return null;
    const mean=field=>average(reports.map(report=>report[field]));
    const lat=mean("lat"),lon=mean("lon");
    if(lat==null||lon==null)return null;
    return {station:metroPlotId,name:"Twin Cities average",time:hour,lat,lon,
      tempF:mean("tempF"),dewpointF:mean("dewpointF"),wind:averageWind(reports)};
  }
  function plotSites(frames){
    const byHour=frames.map(frame=>new Map(frame.stations
      .filter(station=>station.reportType==="METAR"&&!plotExclusions.has(station.station))
      .map(station=>[station.station,station])));
    const metro=byHour.map((stations,i)=>metroPlot(stations,frames[i].hour));
    const priority=[...priorityAirports].map(([id,name])=>byHour.map(hour=>{
      const report=hour.get(id);
      return report?{...report,name}:null;
    }));
    const regional=[...byHour.at(-1).keys()].filter(id=>!metroAirports.includes(id)&&!priorityAirports.has(id))
      .map(id=>byHour.map(hour=>hour.get(id))).filter(reports=>reports.every(Boolean));
    // Give the midpoint and coverage airports first claim on visible space.
    return [...[metro,...priority].filter(reports=>reports.some(Boolean)),...regional];
  }
  function boxesOverlap(a,b,padding){
    return a.right+padding>b.left&&b.right+padding>a.left
      &&a.bottom+padding>b.top&&b.bottom+padding>a.top;
  }
  function plotsCollide(a,b){
    if(!boxesOverlap(a.bounds,b.bounds,2))return false;
    return a.boxes.some(first=>b.boxes.some(second=>{
      const padding=first.kind==="barb"||second.kind==="barb"?0:2;
      return boxesOverlap(first,second,padding);
    }));
  }
  function projectPlot(station,{x,y}){
    const bounds={left:Infinity,right:-Infinity,top:Infinity,bottom:-Infinity};
    const boxes=model.combinedCollisionBoxes(station,windPlotOptions).map(box=>{
      const left=x+box.left,right=x+box.right,top=y+box.top,bottom=y+box.bottom;
      bounds.left=Math.min(bounds.left,left);bounds.right=Math.max(bounds.right,right);
      bounds.top=Math.min(bounds.top,top);bounds.bottom=Math.max(bounds.bottom,bottom);
      return {left,right,top,bottom,kind:box.kind};
    });
    return {boxes,bounds};
  }
  function spacePlots(sites,map){
    const size=map.getSize(),selected=[];
    for(const reports of sites){
      const id=reports.find(Boolean).station;
      const priority=id===metroPlotId||priorityAirports.has(id);
      const points=reports.map(station=>station?map.latLngToContainerPoint([station.lat,station.lon]):null);
      if(points.some(p=>p&&(p.x<0||p.y<0||p.x>size.x||p.y>size.y)))continue;
      // Keep the same set of plots while stepping through any of the four hours.
      const plots=points.map((point,i)=>point?projectPlot(reports[i],point):null);
      const overlaps=selected.some(site=>plots.some((plot,i)=>{
        if(!plot||!site.plots[i])return false;
        if(plotsCollide(plot,site.plots[i]))return true;
        const spacing=priority&&site.priority?prioritySpacing:regionalSpacing;
        return Math.hypot(points[i].x-site.points[i].x,points[i].y-site.points[i].y)<spacing;
      }));
      if(!overlaps){
        selected.push({plots,reports,points,priority});
      }
    }
    return selected.map(site=>site.reports);
  }
  function readyWindow(history){
    // Stage partial arrivals outside the viewer. A new batch must retain at
    // least 90% of airports present in each of the previous three hours.
    for(let end=history.length;end>=historyHours;end--){
      const frames=history.slice(end-historyHours,end);
      if(frames.some((f,i)=>!f.stations?.length||!Number.isFinite(Date.parse(f.hour))||
          (i>0&&Date.parse(f.hour)-Date.parse(frames[i-1].hour)!==3600000)))continue;
      const sets=frames.map(f=>new Set(f.stations.map(s=>s.station)));
      const expected=[...sets[0]].filter(id=>sets[1].has(id)&&sets[2].has(id));
      if(expected.length>=20&&expected.filter(id=>sets[3].has(id)).length/expected.length<.90)continue;
      return frames;
    }
    return null;
  }

  function createView(id){
    const clouds=id==="clouds";
    const mode=clouds?"clouds":"plots";
    const prefix=clouds?"metar":"metar-plots";
    const control=name=>el(prefix+"-"+name);
    const panel=el(id),button=el("refresh-"+prefix),slider=control("timeline"),label=control("time"),status=control("status");
    const active=new Map(),plotCache=new WeakMap();
    let map,markers,index=0,followLatest=true,moving=false,defaultSites=[];
    let plotCandidates,visiblePlotSites;
    const isVisible=()=>activeView?.id===id&&!panel.hidden;
    function reset(){
      if(!map)return;
      const saved=window.WeatherDefaultViews?.savedMetar?.(mode);
      if(!saved&&!clouds){
        map.fitBounds(regionalView,{padding:[32,32],animate:false});
        return;
      }
      const view=saved||window.WeatherDefaultViews?.metar(defaultSites,map.getSize(),metroAirports)||{center:[44.945,-93.343],zoom:9};
      map.setView(view.center,view.zoom,{animate:false});
    }
    function init(){
      if(map)return;
      map=L.map(prefix+"-map",{attributionControl:false,minZoom:5,maxZoom:13,zoomSnap:.25,zoomDelta:.25,wheelPxPerZoomLevel:90});reset();
      for(const [kind,opacity] of [["uscounties",.2],["usstates",.8]])L.tileLayer(`https://mesonet.agron.iastate.edu/c/tile.py/1.0.0/${kind}/{z}/{x}/{y}.png`,{opacity,attribution:"Boundaries: Iowa Environmental Mesonet"}).addTo(map);
      markers=L.layerGroup().addTo(map);
      map.on("movestart",()=>{moving=true;});
      map.on("moveend",()=>{moving=false;visiblePlotSites=null;render();});
    }
    function prepareDefaultSites(){
      // Keep the default zoom calculation based on the full label widths of the
      // three metro airports across the loop. Rendering does not use this fit.
      const bySite=new Map();
      for(const frame of data.history)for(const station of frame.stations){
        if(!metroAirports.includes(station.station)||!cloudAvailable(station))continue;
        const old=bySite.get(station.station);
        const f=model.cloudFootprint(station);
        bySite.set(station.station,{station,
          f:old?{left:Math.min(old.f.left,f.left),right:Math.max(old.f.right,f.right),top:Math.min(old.f.top,f.top),bottom:Math.max(old.f.bottom,f.bottom)}:f});
      }
      defaultSites=[...bySite.values()];
    }
    function visible(stations){
      const size=map.getSize();
      return stations.filter(station=>{
        if(clouds&&!cloudAvailable(station))return false;
        const point=map.latLngToContainerPoint([station.lat,station.lon]);
        return point.x>=0&&point.y>=0&&point.x<=size.x&&point.y<=size.y;
      });
    }

    function render(){
      if(!isVisible()||moving||!data)return;
      init();
      const hours=data.history;
      if(followLatest){const last=hours.findLastIndex(f=>f.stations.length);index=last<0?hours.length-1:last;}
      index=Math.max(0,Math.min(index,hours.length-1));
      const frame=hours[index];
      let drawn, plotCount;
      if(clouds){
        drawn=visible(frame.stations);
        plotCount=`${frame.stations.length} airport reports`;
      }else{
        drawn=(visiblePlotSites??=spacePlots(plotCandidates??=plotSites(hours),map))
          .map(reports=>reports[index]).filter(Boolean);
        plotCount=`${drawn.length} plots`;
      }
      draw(drawn);
      slider.max=String(hours.length-1);slider.value=String(index);slider.disabled=hours.length<2;
      slider.style.setProperty("--progress",`${hours.length>1?100*index/(hours.length-1):0}%`);
      label.textContent=`${data._savedCopy?"Saved · ":""}${time.format(new Date(frame.hour))} · ${index+1}/${hours.length}`;
      slider.setAttribute("aria-valuetext",label.textContent);
      status.textContent=`${plotCount} for this hour${data.stale?" · Background updates delayed":""}`;
    }
    function draw(drawn){
      const keep=new Set(drawn.map(s=>s.station));
      for(const [id,entry] of active)if(!keep.has(id)){markers.removeLayer(entry.marker);active.delete(id);}
      for(const station of drawn){
        const existing=active.get(station.station);
        if(existing?.station===station)continue;
        let cached=plotCache.get(station);
        if(!cached){
          const plot=clouds?model.singleStationModel(station,"clouds"):model.combinedStationModel(station,windPlotOptions);
          const popup=node("div");popup.className="cloud-popup";
          const title=!clouds&&station.name?`${station.name} (${station.station})`:station.station;
          popup.append(node("strong",title),node("p",station.time?time.format(new Date(station.time)):"Report time unavailable"));
          for(const [label,value] of [["Temperature",station.tempF],["Dewpoint",station.dewpointF]])popup.append(node("p",`${label}: ${Number.isFinite(value)?value.toFixed(1)+"°F":"unavailable"}`));
          const wind=station.wind||{},barb=model.combinedWind(wind,!clouds,!clouds);
          const speed=barb.speed;
          popup.append(node("p",`Wind: ${Number.isFinite(speed)?Math.round(speed)+" mph":"unknown"}${Number.isFinite(wind.direction)?" from "+Math.round(wind.direction)+"°":wind.variable?" · variable direction":""}`));
          if(station.station!==metroPlotId){
            const layer=model.firstCloudLayer(station);
            popup.append(node("p",`Cloud cover: ${model.skyCode(station)||"unavailable"}`));
            popup.append(node("p",layer?`${layer.cover}: ${layer.baseFtAGL.toLocaleString()} ft AGL`:model.cloudPlotLabel(station)==="?"?"Cloud report or ceiling height unavailable":"No BKN/OVC layer reported"));
          }
          if(barb.kind==="barb")popup.append(node("p",`Barb feathers: ${clouds?`${barb.roundedKnots} kt (nearest 5 kt)`:`${barb.roundedMph} mph`}`));
          const icon=L.divIcon({className:"weather-station",html:plot.html,iconSize:plot.size,iconAnchor:plot.anchor});
          cached={icon,popup};plotCache.set(station,cached);
        }
        if(existing){existing.marker.setIcon(cached.icon).setLatLng([station.lat,station.lon]).setPopupContent(cached.popup);existing.station=station;}
        else {
          const label=station.station===metroPlotId?"METAR average":"METAR";
          const marker=L.marker([station.lat,station.lon],{icon:cached.icon,title:`${station.station} · ${label}`,keyboard:true}).bindPopup(cached.popup).addTo(markers);
          active.set(station.station,{marker,station});
        }
      }
    }
    function update(previous){
      if(clouds)prepareDefaultSites();
      else {
        plotCandidates=null;
        visiblePlotSites=null;
      }
      const hour=previous?.history[index]?.hour;
      const restored=!followLatest&&hour?data.history.findIndex(frame=>frame.hour===hour):-1;
      index=restored>=0?restored:followLatest?data.history.length-1:0;
      render();
    }
    function resize(){
      if(map&&isVisible())map.invalidateSize({pan:false});
    }
    function showError(message){
      status.textContent=message;
      if(!data)label.textContent="Hourly history recovering…";
    }
    button.addEventListener("click",()=>load(true));
    control("reset").addEventListener("click",reset);
    control("set-default").addEventListener("click",()=>{
      if(!map)return;
      const center=map.getCenter(),saveButton=control("set-default");
      const saved=window.WeatherDefaultViews?.saveMetar?.(mode,[center.lat,center.lng],map.getZoom());
      saveButton.textContent=saved?"Default saved":"Could not save";
      setTimeout(()=>{saveButton.textContent="Set default";},2000);
    });
    slider.addEventListener("input",event=>{
      if(!data)return;
      index=Number(event.target.value);followLatest=index===data.history.length-1;render();
    });
    window.WeatherFullscreen.attach({surfaceId:prefix+"-surface",buttonId:prefix+"-fullscreen",
      label:clouds?"cloud map":"METAR plots",onResize:()=>{resize();render();}});
    return {id,button,update,resize,render,showError,select(){
      if(map&&window.WeatherDefaultViews?.savedMetar?.(mode))reset();
      render();load();
      setTimeout(resize,0);
    }};
  }

  function adopt(next){
    if(!next.history?.length)throw Error("Hourly reports are not ready");
    if(sourceData===next)return;
    if(next._savedCopy&&data&&!data._savedCopy&&next.checkedAt<=data.checkedAt)return;
    // Older saved copies may include excluded or synthetic station markers.
    const history=readyWindow(next.history.map(frame=>({...frame,stations:frame.stations?.filter(
      s=>!s.isMetro&&!["KCFE","METRO","AVG-METRO"].includes(s.station)
    )})));
    if(!history){
      if(data){activeView?.showError("Waiting for a complete hourly batch; previous reports retained.");return;}
      throw Error("Four consecutive populated airport hours are not ready");
    }
    // Out-of-order responses must not roll either viewer's timeline backwards.
    if(data&&Date.parse(history.at(-1).hour)<Date.parse(data.history.at(-1).hour))return;
    const previous=data;
    sourceData=next;data={...next,history};
    for(const view of views.values())view.update(previous);
  }
  async function load(force=false){
    if(busy||!activeView)return;
    const button=activeView.button;
    busy=true;button.disabled=true;
    try{adopt(await window.WeatherPrepared.read(endpoint,{force}));}
    catch(error){activeView?.showError(`${error.message}${data?" Previous reports retained.":""}`);}
    finally{busy=false;button.disabled=false;}
  }
  const views=new Map(["metar","clouds"].map(id=>[id,createView(id)]));
  window.WeatherPrepared.subscribe(endpoint,adopt);
  setInterval(()=>{if(!document.hidden)load();},30000);
  window.addEventListener("weather-layout-resize",()=>activeView?.resize());
  return {select(id){activeView=views.get(id);activeView?.select();},refresh(){activeView?.render();load();}};
})();
