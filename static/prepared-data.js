"use strict";
// Saved JSON paints first; current prepared objects refresh in the background.
// Imagery URLs are immutable and use the browser's existing HTTP cache.
window.WeatherPrepared = (() => {
  const cacheName="weather-prepared-metar-v1",memory=new Map(),pending=new Map(),listeners=new Map();
  const images=new Map(),radars=new Map();
  const current="/api/current",metarLoop="/api/station-plots?view=loop";
  const radarManifest="/api/radar?site=KMPX",satelliteManifest="/api/satellite/truecolor";

  const airQuality="/api/air-quality";
  const paths=[current,metarLoop,radarManifest,"/api/forecast",satelliteManifest,airQuality,"/api/nbm"];
  const defaultImagery=[radarManifest,satelliteManifest,airQuality];
  const hour=3600000;
  const maxSavedAge=url=>url===current||url===metarLoop?12*hour:6*hour;
  function fresh(url, stamp) {
    const now = Date.now();
    if (url === "/api/nbm") return now-stamp < 15000 && Math.floor(now/hour)===Math.floor(stamp/hour);
    if (url === satelliteManifest) return now-stamp < 8000;
    if (url === "/api/forecast") {
      const clock = window.WeatherSun?.now?.() ?? now;
      const slot = ms => Math.floor((ms-60_000)/(15*60_000));
      return stamp <= now && slot(clock) === slot(clock-(now-stamp));
    }
    return now-stamp < (url.includes("radar") ? 15000 : 30000);
  }
  async function disk(){try{return await window.caches?.open(cacheName);}catch(_){return null;}}
  // Drop retired product manifests without disturbing other saved weather.
  disk().then(cache=>cache&&Promise.all([
    cache.delete("/api/tempest",{ignoreSearch:true}),
    cache.delete("/api/conditions",{ignoreSearch:true}),
    cache.delete(radarManifest+"&product=composite"),
    cache.delete("/api/satellite/13"),
    cache.delete("/api/satellite/02",{ignoreSearch:true}),
    cache.delete("/api/satellite/ntmicro",{ignoreSearch:true}),
    cache.delete("/api/satellite/dcphase",{ignoreSearch:true}),
    cache.delete("/api/mesonet",{ignoreSearch:true}),
    cache.delete("/api/rtmetar",{ignoreSearch:true}),
    cache.delete("/api/rapmet",{ignoreSearch:true}),
    cache.delete("/api/expmetar"),
    cache.delete("/api/metar-usa"),
    cache.delete("/api/hrmetar"),
    cache.delete("/api/hourly"),
    cache.delete("/api/lamp"),
    cache.delete("/api/airport-observations",{ignoreSearch:true}),
    cache.delete("/api/observations"),
    cache.delete("/api/observations/current",{ignoreSearch:true}),
    cache.delete("/api/observations/rtma",{ignoreSearch:true}),
    cache.delete("/api/observations/hourly",{ignoreSearch:true}),
    cache.delete("/api/observation-stations?view=mesonet",{ignoreSearch:true}),
    cache.delete("/api/observations/mesonet"),
    cache.delete("/api/observations/rolling"),
  ])).catch(()=>{});
  async function remember(url,data,stamp){
    try{const cache=await disk();if(cache)await cache.put(url,new Response(JSON.stringify(data),{headers:{"Content-Type":"application/json","X-Weather-Saved-At":String(stamp)}}));}catch(_){}
  }
  function subscribe(url,callback){
    if(!listeners.has(url))listeners.set(url,new Set());listeners.get(url).add(callback);
    return ()=>listeners.get(url)?.delete(callback);
  }
  async function refresh(url){
    if(pending.has(url))return pending.get(url);
    const work=(async()=>{
      try{
        const started=Date.now();
        // Do not let one stalled forecast request block every later refresh.
        const options={cache:"no-store"};
        if((url==="/api/forecast"||url==="/api/nbm"||url===metarLoop||url===satelliteManifest) && window.AbortSignal?.timeout) options.signal=window.AbortSignal.timeout(15000);
        const response=await fetch(url,options),data=await response.json();
        if(!response.ok)throw Error(data.error||"Prepared weather data unavailable.");
        if((url===current||url===metarLoop)&&data.serverTime)window.WeatherSun?.sync(data.serverTime,started);
        const stamp=Date.now();memory.set(url,{data,stamp});remember(url,data,stamp);
        for(const callback of listeners.get(url)||[]){try{callback(data);}catch(_){}}
        return data;
      }finally{pending.delete(url);}
    })();pending.set(url,work);return work;
  }
  async function read(url,{force=false}={}){
    if(!paths.includes(url))throw Error("Unknown prepared weather endpoint");
    const old=memory.get(url);
    if(!force&&old&&!old.data._savedCopy&&fresh(url,old.stamp))return old.data;
    const work=refresh(url);work.catch(()=>{});
    if(force)return work;
    if(old&&Date.now()-old.stamp<maxSavedAge(url))return {...old.data,_savedCopy:true};
    try{
      const cache=await disk();
      const previousUrl=url===metarLoop?"/api/station-plots":null;
      const response=await cache?.match(url)||(previousUrl?await cache?.match(previousUrl):null);
      const stamp=Number(response?.headers.get("X-Weather-Saved-At"));
      const age=Date.now()-stamp;
      if(response&&age>=0&&age<maxSavedAge(url)){
        // A faster network response must never be overwritten by the disk copy.
        const data={...await response.json(),_savedCopy:true};
        const latest=memory.get(url);
        if(latest&&latest!==old)return latest.data;
        memory.set(url,{data,stamp});return data;
      }
    }catch(_){}
    return work;
  }
  async function bytes(url){
    const response=await fetch(url,{cache:"force-cache"});
    if(!response.ok)throw Error("Prepared weather file unavailable");
    return response.arrayBuffer();
  }
  function trim(map,limit){while(map.size>limit)map.delete(map.keys().next().value);}
  function radar(frame,manifest){
    const key=frame.url;
    if(!radars.has(key)){
      const promise=bytes(key).then(buffer=>{
        const decoded=window.NativeRadar.decode(buffer);
        if(decoded.meta.site!==manifest.site||decoded.meta.id!==frame.id)throw Error("Radar scan mismatch");
        return decoded;
      }).catch(error=>{radars.delete(key);throw error;});
      radars.set(key,promise);trim(radars,64);
    }
    return radars.get(key);
  }
  function image(url){
    if(!images.has(url)){
      const picture=new Image();picture.src=url;
      images.set(url,picture.decode().then(()=>picture).catch(error=>{images.delete(url);throw error;}));trim(images,4);
    }
    return images.get(url);
  }
  async function prime(){
    // Each default image can warm as soon as its own manifest is ready.
    await Promise.allSettled(paths.map(async url=>{
      await read(url);
      if(!defaultImagery.includes(url))return;
      await pending.get(url);
      const warm=()=>warmLatest(url);
      if(window.requestIdleCallback)window.requestIdleCallback(warm,{timeout:1500});
      else setTimeout(warm,250);
    }));
  }
  function warmLatest(url){
    const connection=window.navigator?.connection;
    if(document.hidden||connection?.saveData||["slow-2g","2g"].includes(connection?.effectiveType))return;
    const data=memory.get(url)?.data;
    const frame=data?.frames?.at(-1);
    if(!frame)return;
    (url===radarManifest?radar(frame,data):image(frame.url)).catch(()=>{});
  }
  return {read,subscribe,prime,radar,image};
})();
