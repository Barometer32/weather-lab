"use strict";
// METAR plots and individual cloud reports share the prepared hourly loop.
window.WeatherMetars = (() => {
  const el=id=>document.getElementById(id),model=window.WeatherStationModel;
  const time=new Intl.DateTimeFormat("en-US",{timeZone:"America/Chicago",month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZoneName:"short"});
  const regionalEndpoint="/api/station-plots?view=loop",nationalEndpoint="/api/metar-usa",currentEndpoint="/api/current";
  const historyHours=4,grid=window.WeatherMetarGrid;
  const {metroAirports}=grid;
  const lower48=[[24,-125.5],[50,-66]];
  const windPlotOptions={dot:true,mphBarbs:true,compact:true,pressure:true,showCalm:true};
  const cloudAvailable=station=>["CLR","SKC","NSC","NCD","CAVOK","FEW","SCT","BKN","OVC","VV"].includes(model.skyCode(station))&&model.cloudPlotLabel(station)!=="?";
  const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  let currentSource,activeView,busy=false;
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
  function plotReading(station){
    return Number.isFinite(station.wind?.speedMph)&&station.wind.speedMph<=3?{...station,wind:{speedMph:0}}:station;
  }
  function projectPlot(station,{x,y}){
    const bounds={left:Infinity,right:-Infinity,top:Infinity,bottom:-Infinity};
    const boxes=model.combinedCollisionBoxes(plotReading(station),windPlotOptions).map(box=>{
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
      const station=reports.find(Boolean);
      const point=map.latLngToContainerPoint([station.lat,station.lon]);
      if(point.x<0||point.y<0||point.x>size.x||point.y>size.y)continue;
      // Keep the same set of plots while stepping through any of the four hours.
      const plots=reports.map(station=>station?projectPlot(station,point):null);
      if(!selected.some(site=>plots.some((plot,i)=>plot&&site.plots[i]&&plotsCollide(plot,site.plots[i])))){
        selected.push({plots,reports});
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
    const endpoint=clouds?regionalEndpoint:nationalEndpoint;
    const regionControl=clouds?null:control("region");
    let data,sourceData;
    const region=()=>regionControl?.value||"lower48";
    const savedMode=()=>clouds||region()==="lower48"?mode:region();
    const plotBounds=()=>data?.regions?.[region()]||data?.bounds||lower48;
    let map,markers,index=0,followLatest=true,moving=false,defaultSites=[];
    let plotCandidates,visiblePlotSites;
    const isVisible=()=>activeView?.id===id&&!panel.hidden;
    function reset(useSaved=true){
      if(!map)return;
      const saved=useSaved&&window.WeatherDefaultViews?.savedMetar?.(savedMode());
      if(!saved&&!clouds){
        map.fitBounds(plotBounds(),{padding:[32,32],animate:false});
        return;
      }
      const view=saved||window.WeatherDefaultViews?.metar(defaultSites,map.getSize(),metroAirports)||{center:[44.945,-93.343],zoom:9};
      map.setView(view.center,view.zoom,{animate:false});
    }
    function init(){
      if(map)return;
      map=L.map(prefix+"-map",{attributionControl:false,minZoom:clouds?5:2,maxZoom:13,zoomSnap:.25,zoomDelta:.25,wheelPxPerZoomLevel:90});reset();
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
        const selectedHours=data.regions?hours.map(hour=>({...hour,stations:hour.stations.filter(row=>row.region===region())})):hours;
        drawn=(visiblePlotSites??=spacePlots(plotCandidates??=grid.sites(selectedHours,plotBounds(),currentSource?.history),map))
          .map(reports=>reports[index]).filter(Boolean);
        plotCount=`${drawn.length} three-airport averages`;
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
          const plot=clouds?model.singleStationModel(station,"clouds"):model.combinedStationModel(plotReading(station),windPlotOptions);
          const popup=node("div");popup.className="cloud-popup";
          const metro=station.coverage==="metro";
          const title=clouds?station.station:metro?"Twin Cities average":"Three-airport grid average";
          popup.append(node("strong",title),node("p",station.time?time.format(new Date(station.time)):"Report time unavailable"));
          for(const [label,value] of [["Temperature",station.tempF],["Dewpoint",station.dewpointF]]){
            const reading=Number.isFinite(value)?`${metro?Math.round(value):value.toFixed(1)}°F`:"unavailable";
            popup.append(node("p",`${label}: ${reading}`));
          }
          const wind=station.wind||{},barb=model.combinedWind(wind,!clouds,!clouds);
          const speed=barb.speed;
          const bearing=Number.isFinite(wind.direction)?" from "+Math.round(wind.direction)+"°":wind.variable?" · variable direction":"";
          const windText=!clouds&&Number.isFinite(speed)&&speed<=3?"CALM":`${Number.isFinite(speed)?Math.round(speed)+" mph":"unknown"}${bearing}`;
          popup.append(node("p",`Wind: ${windText}`));
          if(clouds){
            const layer=model.firstCloudLayer(station);
            popup.append(node("p",`Cloud cover: ${model.skyCode(station)||"unavailable"}`));
            popup.append(node("p",layer?`${layer.cover}: ${layer.baseFtAGL.toLocaleString()} ft AGL`:model.cloudPlotLabel(station)==="?"?"Cloud report or ceiling height unavailable":"No BKN/OVC layer reported"));
          }
          if(!clouds){
            const coverage=metro?"Equal share from each airport":"Airports surround this point";
            popup.append(node("p",coverage));
            const sources=node("ul");
            for(const source of station.sources)sources.append(node("li",
              `${source.id} · ${source.distance.toFixed(1)} mi · ${(source.weight*100).toFixed(1)}%`));
            popup.append(sources);
          }
          if(!clouds&&Number.isFinite(station.slpHpa))popup.append(node("p",`MSLP: ${station.slpHpa.toFixed(1)} hPa`));
          if(barb.kind==="barb")popup.append(node("p",`Barb feathers: ${clouds?`${barb.roundedKnots} kt (nearest 5 kt)`:`${barb.roundedMph} mph`}`));
          const icon=L.divIcon({className:"weather-station",html:plot.html,iconSize:plot.size,iconAnchor:plot.anchor});
          cached={icon,popup};plotCache.set(station,cached);
        }
        if(existing){existing.marker.setIcon(cached.icon).setLatLng([station.lat,station.lon]).setPopupContent(cached.popup);existing.station=station;}
        else {
          const label=clouds?"METAR":station.coverage==="metro"?"Twin Cities average":"Three-airport average";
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
    control("reset").addEventListener("click",()=>reset(clouds));
    regionControl?.addEventListener("change",()=>{
      plotCandidates=null;
      visiblePlotSites=null;
      reset(false);
      render();
    });
    control("set-default").addEventListener("click",()=>{
      if(!map)return;
      const center=map.getCenter(),saveButton=control("set-default");
      const saved=window.WeatherDefaultViews?.saveMetar?.(savedMode(),[center.lat,center.lng],map.getZoom());
      saveButton.textContent=saved?"Default saved":"Could not save";
      setTimeout(()=>{saveButton.textContent="Set default";},2000);
    });
    slider.addEventListener("input",event=>{
      if(!data)return;
      index=Number(event.target.value);followLatest=index===data.history.length-1;render();
    });
    window.WeatherFullscreen.attach({surfaceId:prefix+"-surface",buttonId:prefix+"-fullscreen",
      label:clouds?"cloud map":"METAR plots",onResize:()=>{resize();render();}});
    function adopt(next){
      if(!next.history?.length)throw Error("Hourly reports are not ready");
      if(sourceData===next)return;
      if(next._savedCopy&&data&&!data._savedCopy&&next.checkedAt<=data.checkedAt)return;
      const history=readyWindow(next.history.map(frame=>({...frame,stations:frame.stations?.filter(
        s=>!s.isMetro&&!["KCFE","METRO","AVG-METRO"].includes(s.station)
      )})));
      if(!history){
        if(data){showError("Waiting for a complete hourly batch; previous reports retained.");return;}
        throw Error("Four consecutive populated airport hours are not ready");
      }
      if(data&&history.at(-1).hour<data.history.at(-1).hour)return;
      const previous=data;
      sourceData=next;
      data={...next,history};
      if(!previous&&!clouds&&region()!=="lower48")reset();
      update(previous);
    }
    window.WeatherPrepared.subscribe(endpoint,adopt);
    return {id,button,endpoint,adopt,resize,render,showError,hasData:()=>Boolean(data),updateMetro(){
      plotCandidates=null;
      visiblePlotSites=null;
      render();
    },select(){
      if(map&&window.WeatherDefaultViews?.savedMetar?.(savedMode()))reset();
      render();load();
      setTimeout(resize,0);
    }};
  }

  function adoptCurrent(next){
    if(!Array.isArray(next?.history)||next===currentSource||next._savedCopy&&currentSource&&!currentSource._savedCopy)return;
    // The metro point uses exactly the hourly averages already shown in CURRENT.
    const changed=JSON.stringify(next.history)!==JSON.stringify(currentSource?.history);
    currentSource=next;
    if(changed)views.get("metar").updateMetro();
  }
  async function load(force=false){
    if(busy||!activeView)return;
    const view=activeView,button=view.button;
    busy=true;button.disabled=true;
    const current=activeView.id==="metar"
      ?window.WeatherPrepared.read(currentEndpoint,{force}).then(adoptCurrent).catch(()=>{}):null;
    try{await Promise.all([window.WeatherPrepared.read(view.endpoint,{force}).then(view.adopt),current]);}
    catch(error){view.showError(`${error.message}${view.hasData()?" Previous reports retained.":""}`);}
    finally{busy=false;button.disabled=false;}
  }
  const views=new Map(["metar","clouds"].map(id=>[id,createView(id)]));
  window.WeatherPrepared.subscribe(currentEndpoint,adoptCurrent);
  setInterval(()=>{if(!document.hidden)load();},30000);
  window.addEventListener("weather-layout-resize",()=>activeView?.resize());
  return {readyWindow,select(id){activeView=views.get(id);activeView?.select();},refresh(){activeView?.render();load();}};
})();
