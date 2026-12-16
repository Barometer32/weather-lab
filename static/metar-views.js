"use strict";
// Independent map positions and timelines share one prepared hourly feed.
window.WeatherMetars = (() => {
  const el=id=>document.getElementById(id),model=window.WeatherStationModel;
  const plots=window.WeatherAirportPlots;
  const views=[createView("clouds","metar")];
  if(plots)views.push(createView("plots","plots"));
  return {select(id){for(const view of views)view.select(id);},
          refresh(){for(const view of views)view.refresh();}};

  function createView(tab,prefix){
    const isPlots=tab==="plots",control=name=>el(prefix+"-"+name);
    const picker=isPlots?control("field"):null;
    let mode=isPlots?"temperature":"clouds";
    const panel=el(tab),button=el("refresh-"+prefix),slider=control("timeline"),label=control("time"),status=control("status");
    const time=new Intl.DateTimeFormat("en-US",{timeZone:"America/Chicago",month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZoneName:"short"});
    const endpoint="/api/station-plots?view=loop";
    const historyHours=4,metroAirports=["KMSP","KFCM","KMIC"];
    const cloudAvailable=station=>["CLR","SKC","NSC","NCD","CAVOK","FEW","SCT","BKN","OVC","VV"].includes(model.skyCode(station))&&model.cloudPlotLabel(station)!=="?";
    const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
    const active=new Map(),plotCache=new WeakMap();
    let data,sourceData,map,markers,index=0,followLatest=true,moving=false,selected=false,busy=false,defaultSites=[];
    const isVisible=()=>selected&&!panel.hidden;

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

    function reset(){
      if(!map)return;
      const saved=window.WeatherDefaultViews?.savedMetar?.(tab);
      const view=saved||window.WeatherDefaultViews?.metar(defaultSites,map.getSize(),metroAirports)||{center:[44.945,-93.343],zoom:9};
      map.setView(view.center,view.zoom,{animate:false});
    }
    function init(){
      if(map)return;
      map=L.map(prefix+"-map",{attributionControl:false,minZoom:5,maxZoom:13,zoomSnap:.25,zoomDelta:.25,wheelPxPerZoomLevel:90});reset();
      for(const [kind,opacity] of [["uscounties",.2],["usstates",.8]])L.tileLayer(`https://mesonet.agron.iastate.edu/c/tile.py/1.0.0/${kind}/{z}/{x}/{y}.png`,{opacity,attribution:"Boundaries: Iowa Environmental Mesonet"}).addTo(map);
      markers=L.layerGroup().addTo(map);
      map.on("movestart",()=>{moving=true;});
      map.on("moveend",()=>{moving=false;render();});
    }
    function prepareDefaultSites(){
      if(isPlots){
        defaultSites=data.history.at(-1).stations.filter(s=>metroAirports.includes(s.station))
          .map(station=>({station,f:{left:-14,right:14,top:-11,bottom:11}}));
        return;
      }
      // Reserve enough room for the widest metro ceiling labels in the hourly loop.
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

    function render(){
      if(!isVisible()||moving||!data)return;
      init();
      const hours=data.history;
      if(followLatest)index=hours.length-1;
      index=Math.max(0,Math.min(index,hours.length-1));
      const frame=hours[index],size=map.getSize();
      const drawn=frame.stations.filter(station=>{
        if(!isPlots&&!cloudAvailable(station))return false;
        if(!Number.isFinite(station.lat)||!Number.isFinite(station.lon))return false;
        const point=map.latLngToContainerPoint([station.lat,station.lon]);
        return point.x>=0&&point.y>=0&&point.x<=size.x&&point.y<=size.y;
      });
      draw(drawn);
      slider.max=String(hours.length-1);slider.value=String(index);slider.disabled=hours.length<2;
      slider.style.setProperty("--progress",`${hours.length>1?100*index/(hours.length-1):0}%`);
      label.textContent=`${data._savedCopy?"Saved · ":""}${time.format(new Date(frame.hour))} · ${index+1}/${hours.length}`;
      slider.setAttribute("aria-valuetext",label.textContent);
      if(isPlots){
        status.textContent=data.stale?"Background updates delayed. Showing the last available reports.":"";
      }else status.textContent=`${frame.stations.length} airport reports for this hour${data.stale?" · Background updates delayed":""}`;
    }

    function draw(drawn){
      const keep=new Set(drawn.map(station=>station.station));
      for(const [id,entry] of active)if(!keep.has(id)){markers.removeLayer(entry.marker);active.delete(id);}
      for(const station of drawn){
        const existing=active.get(station.station);
        if(existing?.station===station&&existing.mode===mode)continue;
        let cached=plotCache.get(station);
        if(!cached||cached.mode!==mode){
          const plot=isPlots?plots.plot(station,mode):model.singleStationModel(station,"clouds");
          const popup=node("div");popup.className="cloud-popup";
          popup.append(node("strong",station.station),node("p",station.time
            ? `${station.reportType || "METAR"} · ${time.format(new Date(station.time))}` : "Report time unavailable"));
          for(const [label,value] of [["Temperature",station.tempF],["Dewpoint",station.dewpointF]]){
            popup.append(node("p",`${label}: ${Number.isFinite(value)?value.toFixed(1)+"°F":"unavailable"}`));
          }
          const wind=station.wind||{},barb=model.combinedWind(wind);
          const speed=Number.isFinite(barb.speed)?Math.round(barb.speed)+" mph":"unknown";
          const bearing=Number.isFinite(wind.direction)?" from "+Math.round(wind.direction)+"°":wind.variable?" · variable direction":"";
          const layer=model.firstCloudLayer(station);
          popup.append(node("p",`Wind: ${speed}${bearing}`),node("p",`Cloud cover: ${model.skyCode(station)||"unavailable"}`));
          const vertical=model.cloudLayers(station).find(l=>l.cover==="VV");
          if(isPlots&&vertical)popup.append(node("p","Vertical visibility: "+(Number.isFinite(vertical.baseFtAGL)?vertical.baseFtAGL+" ft":"unavailable")));
          else popup.append(node("p",layer?`${layer.cover}: ${layer.baseFtAGL.toLocaleString()} ft AGL`:model.cloudPlotLabel(station)==="?"?"Cloud report or ceiling height unavailable":"No BKN/OVC layer reported"));
          if(isPlots){
            popup.append(node("p","Current WX: "+plots.describeWx(station.wxString)),
              node("p","Visibility: "+(station.visibilityMi!=null?station.visibilityMi+" mi":"unavailable")));
          }else if(barb.kind==="barb")popup.append(node("p",`Barb feathers: ${barb.roundedKnots} kt (nearest 5 kt)`));
          const icon=L.divIcon({className:"weather-station",html:plot.html,iconSize:plot.size,iconAnchor:plot.anchor});
          cached={icon,popup,mode};plotCache.set(station,cached);
        }
        if(existing){
          existing.marker.setIcon(cached.icon).setLatLng([station.lat,station.lon]).setPopupContent(cached.popup);
          existing.station=station;existing.mode=mode;
        }else{
          const marker=L.marker([station.lat,station.lon],{icon:cached.icon,title:`${station.station} · ${station.reportType || "METAR"}`,keyboard:true}).bindPopup(cached.popup).addTo(markers);
          active.set(station.station,{marker,station,mode});
        }
      }
    }

    function resize(){
      if(map&&isVisible())map.invalidateSize({pan:isPlots,animate:false});
    }
    function showError(message){
      status.textContent=message;
      if(!data)label.textContent="Hourly history recovering…";
    }
    function adopt(next){
      if(!next.history?.length)throw Error("Hourly reports are not ready");
      if(sourceData===next)return;
      if(next._savedCopy&&data&&!data._savedCopy&&next.checkedAt<=data.checkedAt)return;
      const history=readyWindow(next.history.map(frame=>({...frame,stations:frame.stations?.filter(
        station=>!station.isMetro&&!["METRO","AVG-METRO"].includes(station.station)&&(isPlots||station.station!=="KCFE")
      )})));
      if(!history){
        if(data){showError("Waiting for a complete hourly batch; previous reports retained.");return;}
        throw Error("Four consecutive populated airport hours are not ready");
      }
      if(data&&history.at(-1).hour<data.history.at(-1).hour)return;
      const hour=data?.history[index]?.hour;
      const restored=!followLatest&&hour?history.findIndex(frame=>frame.hour===hour):-1;
      index=restored>=0?restored:followLatest?history.length-1:0;
      sourceData=next;
      data={...next,history};
      prepareDefaultSites();
      render();
    }
    async function load(force=false){
      if(busy||!selected)return;
      busy=true;button.disabled=true;
      try{adopt(await window.WeatherPrepared.read(endpoint,{force}));}
      catch(error){showError(`${error.message}${data?" Previous reports retained.":""}`);}
      finally{busy=false;button.disabled=false;}
    }

    if(picker){
      function choose(){
        mode=picker.value||"temperature";
        control("hint").textContent=[plots.hints[mode],"? Unavailable"].filter(Boolean).join(" · ");
        control("map").setAttribute("aria-label","Airport plots · "+(picker.selectedOptions?.[0]?.textContent||mode));
        render();
      }
      picker.addEventListener("change",choose);
      choose();
    }
    button.addEventListener("click",()=>load(true));
    control("reset").addEventListener("click",reset);
    control("set-default").addEventListener("click",()=>{
      if(!map)return;
      const center=map.getCenter(),saveButton=control("set-default");
      const saved=window.WeatherDefaultViews?.saveMetar?.(tab,[center.lat,center.lng],map.getZoom());
      saveButton.textContent=saved?"Default saved":"Could not save";
      setTimeout(()=>{saveButton.textContent="Set default";},2000);
    });
    slider.addEventListener("input",event=>{
      if(!data)return;
      index=Number(event.target.value);followLatest=index===data.history.length-1;render();
    });
    window.WeatherFullscreen.attach({surfaceId:prefix+"-surface",buttonId:prefix+"-fullscreen",
      label:isPlots?"airport plots":"cloud map",onResize:()=>{resize();render();}});
    window.WeatherPrepared.subscribe(endpoint,adopt);
    setInterval(()=>{if(!document.hidden)load();},30000);
    window.addEventListener("weather-layout-resize",resize);
    return {select(id){
      selected=id===tab;
      if(!selected)return;
      if(map&&window.WeatherDefaultViews?.savedMetar?.(tab))reset();
      render();load();
      setTimeout(resize,0);
    },refresh(){if(selected){render();load();}}};
  }
})();
