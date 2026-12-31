import * as maplibregl from './vendor/maplibre/maplibre-gl.mjs';

// MapLibre's stylesheet is only needed once this renderer runs, so it is
// added here rather than holding up the first paint of every page.
if(!document.querySelector('link[data-maplibre-css]')){
  const link=document.createElement('link');link.rel='stylesheet';link.href='/static/vendor/maplibre/maplibre-gl.css?v=6.17.0';link.dataset.maplibreCss='';
  document.head.appendChild(link);
}

// Trains only: there can be thousands. Aircraft are few and stay on the
// map's own markers, which carry their silhouette and ATC-style data block.
const MOVING_TYPES=new Set(['train']);

// Leaflet's zoom levels are for 256px tiles and MapLibre's for 512px tiles, so
// the same map scale is one MapLibre zoom level lower. Without this the live
// layer drew every train and aircraft twice as far from the centre as the map.
export function maplibreZoom(leafletZoom){return Number(leafletZoom)-1;}
// Leaflet animates zooms with transform .25s cubic-bezier(0,0,.25,1).
function leafletZoomEasing(t){return 1-Math.pow(1-t,3);}

// Trains standing at one spot (a station) are fanned out in rings so that each
// can be tapped. A place in the ring never moves, whoever comes or goes: dealt
// out afresh each time, every train at a station slid ~22 px whenever one
// arrived or left, and across a city some station always was (31 Dec).
const FAN_EASE_MS=600;
function halving(index){let share=0,part=.5;for(let left=index;left;left>>=1,part/=2)if(left&1)share+=part;return share;}   // 0, 1/2, 1/4, 3/4, 1/8...
function fanPlace(slot){
  const ring=slot<8?0:1+Math.floor((slot-8)/16),angle=Math.PI*2*(ring?halving((slot-8)%16)+1/32:halving(slot))-Math.PI/2;
  const radius=ring?32+20*ring:slot<4?24:32;
  return {x:Math.cos(angle)*radius,y:Math.sin(angle)*radius};
}

// How long until the next redraw is worth it: when the fastest train on screen
// has gone half a pixel, no sooner than the count allows (every redraw
// re-sends every train) and at least every 0.4 s. By zoom alone it was 12 a
// second over a whole city, where a train takes a second to cross one pixel.
const STEP_PIXELS=.5,LONGEST_WAIT_MS=400;
export function frameInterval(objectCount,selected=false,pixelsPerSecond=Infinity){
  const byCount=selected||objectCount<=120?16:objectCount<=600?33:50;
  return Math.max(byCount,Math.min(LONGEST_WAIT_MS,STEP_PIXELS/pixelsPerSecond*1000));
}

function punctuality(activity){
  if(activity.cancelled_at)return {punctuality:'cancelled'};
  const delay=activity.delay_minutes;
  if(delay===null||delay===undefined||!Number.isFinite(Number(delay)))return {};
  const minutes=Number(delay);
  return {punctuality:minutes<=1?'on-time':minutes<=5?'late':'very-late'};
}

function isFreight(activity){
  if(activity.cool_subtype==='freight')return true;
  const head=String(activity.headcode||String(activity.name||'').match(/\b[0-9][A-Z][0-9]{2}\b/i)?.[0]||'').trim();
  return /^[467]/.test(head);
}

function drawIcon(kind,size=64){
  const canvas=document.createElement('canvas');canvas.width=size;canvas.height=size;
  const context=canvas.getContext('2d');
  context.lineJoin='round';context.lineCap='round';
  context.translate(size/2,size/2);
  if(kind==='freight'){
    // A container wagon side on, on a rust-orange square badge.
    context.fillStyle='#b4531a';context.strokeStyle='#10212d';context.lineWidth=3;
    context.beginPath();context.roundRect(-20,-20,40,40,7);context.fill();context.stroke();
    context.strokeStyle='#fff';context.lineWidth=2.6;
    context.strokeRect(-14,-11,28,16);
    context.beginPath();for(const x of [-4.7,4.7])context.moveTo(x,-11),context.lineTo(x,5);context.moveTo(-15,9);context.lineTo(15,9);context.stroke();
    context.fillStyle='#fff';for(const x of [-9,9]){context.beginPath();context.arc(x,13,3,0,Math.PI*2);context.fill();}
  }else{
    context.fillStyle='#7b2d70';context.strokeStyle='#10212d';context.lineWidth=3;
    context.beginPath();context.roundRect(-17,-21,34,39,10);context.fill();context.stroke();
    context.fillStyle='#dff7ff';context.fillRect(-11,-13,22,10);
    context.strokeStyle='#fff';context.beginPath();context.moveTo(-13,24);context.lineTo(-6,16);context.moveTo(13,24);context.lineTo(6,16);context.stroke();
  }
  return context.getImageData(0,0,size,size);
}

export class LiveObjectRenderer{
  constructor({container,leafMap,motionEngine,onReady}){
    // container.__liveRenderer: lets tests compare drawn and reported positions.
    this.container=container;this.leafMap=leafMap;container.__liveRenderer=this;this.motionEngine=motionEngine;this.rows=[];this.selectedId=null;this.ready=false;this.frame=0;this.lastDraw=0;this.wait=0;this.lastFeatures=[];this.shown=new Map();this.fan=new Map();this.spots=new Map();
    const center=leafMap.getCenter();
    this.map=new maplibregl.Map({container,interactive:false,attributionControl:false,antialias:true,renderWorldCopies:true,
      style:{version:8,sources:{},layers:[]},center:[center.lng,center.lat],zoom:maplibreZoom(leafMap.getZoom())});
    // Follow the base map in the same frame it moves, so live objects stay
    // fixed to the tracks while dragging rather than trailing by a frame.
    // Centre on the middle of the map area as it is on screen now. Leaflet's
    // own centre is only updated by invalidateSize(): when a panel opened and
    // the map narrowed by 400 px, getCenter() still gave the middle of the
    // old, wider area, and every plane and train was drawn 200 px off.
    this.sync=()=>{
      const box=leafMap.getContainer?.();
      const value=box?.clientWidth&&box?.clientHeight
        ? leafMap.containerPointToLatLng([box.clientWidth/2,box.clientHeight/2])
        : leafMap.getCenter();
      this.map.jumpTo({center:[value.lng,value.lat],zoom:maplibreZoom(leafMap.getZoom()),bearing:0,pitch:0});
    };
    this.resize=()=>{this.map.resize();this.sync();};
    // Panels opening and closing resize the map without a window resize, so
    // Leaflet never hears of it. Watch the map box itself and keep both maps
    // in step (pan:false keeps everything where it is on screen).
    if(typeof ResizeObserver==='function'&&typeof leafMap.getContainer==='function'){
      let lastSize='';
      this.resizeObserver=new ResizeObserver(()=>{
        const box=leafMap.getContainer(),size=`${box.clientWidth}x${box.clientHeight}`;
        if(size===lastSize)return;lastSize=size;
        leafMap.invalidateSize({pan:false});
        this.resize();
      });
      this.resizeObserver.observe(leafMap.getContainer());
    }
    // Button, wheel and double-tap zooms are CSS animations in Leaflet that
    // only report the new zoom at the end. Run the same animation here so
    // objects scale with the map instead of jumping when it finishes.
    this.zoomAnim=event=>{
      if(!this.ready||!event?.center)return;
      this.map.easeTo({center:[event.center.lng,event.center.lat],zoom:maplibreZoom(event.zoom),duration:250,easing:leafletZoomEasing,essential:true});
    };
    leafMap.on('move zoom',this.sync);
    leafMap.on('resize',this.resize);
    leafMap.on('zoomanim',this.zoomAnim);
    this.map.on('load',()=>{
      for(const kind of ['train','freight'])this.map.addImage(`live-${kind}`,drawIcon(kind),{pixelRatio:2});
      this.map.addSource('live-objects',{type:'geojson',data:{type:'FeatureCollection',features:[]}});
      const chosen=(yes,no)=>['case',['get','selected'],yes,no],freight=['==',['get','icon'],'live-freight'];
      this.map.addLayer({id:'live-object-halo',type:'circle',source:'live-objects',paint:{
        'circle-radius':['interpolate',['linear'],['zoom'],4,chosen(20,10),8,chosen(22,14),11,chosen(23,['case',['get','section'],14,19])],
        'circle-color':['case',freight,'rgba(140,60,16,.9)','rgba(77,22,69,.88)'],
        'circle-stroke-width':['interpolate',['linear'],['zoom'],4,chosen(4,1.5),11,chosen(4,2)],
        'circle-stroke-color':chosen('#ffe27a','#effaff'),'circle-blur':.12}});
      this.map.addLayer({id:'live-object-punctuality',type:'circle',source:'live-objects',filter:['has','punctuality'],paint:{'circle-radius':['interpolate',['linear'],['zoom'],4,3.5,8,4.5,11,5],'circle-translate':['interpolate',['linear'],['zoom'],4,['literal',[6,-6]],8,['literal',[9,-9]],11,['literal',[11,-11]]],'circle-color':['match',['get','punctuality'],'on-time','#1e9e6a','late','#d4a017','cancelled','#6b7280','#d64545'],'circle-stroke-width':2,'circle-stroke-color':'#ffffff'}});
      this.map.addLayer({id:'live-object-symbol',type:'symbol',source:'live-objects',layout:{'icon-image':['get','icon'],'icon-size':['interpolate',['linear'],['zoom'],4,.28,8,.38,11,['case',['get','section'],.4,.52]],'icon-allow-overlap':true,'icon-ignore-placement':true}});
      this.ready=true;this.container.closest('.map-panel')?.classList.add('maplibre-live-ready');this.container.dataset.renderer='ready';onReady?.();this.start();
      document.addEventListener('visibilitychange',()=>{if(!document.hidden)this.start();});
    });
    this.map.on('error',event=>{
      if(!this.ready){this.container.dataset.renderer='fallback';this.container.closest('.map-panel')?.classList.remove('maplibre-live-ready');}
      console.warn(this.ready?'Live renderer warning':'Live renderer fallback',event?.error||event);
    });
  }
  setActivities(rows,selectedId){this.rows=(rows||[]).filter(row=>MOVING_TYPES.has(row?.type));this.selectedId=selectedId||null;if(this.ready){this.draw(performance.now(),true);this.start();}}
  featureAt(point){
    if(!this.ready||!point)return null;
    const x=Number(point.x),y=Number(point.y);
    const hits=this.map.queryRenderedFeatures([[x-14,y-14],[x+14,y+14]],{layers:['live-object-symbol','live-object-halo']});
    if(hits[0]?.properties?.id)return hits[0].properties.id;
    // A source update can land between MapLibre render passes. Keep taps
    // responsive during that tiny window by hit-testing the same displayed
    // feature coordinates already used for the current frame.
    let nearest=null;
    for(const feature of this.lastFeatures){
      const screen=this.map.project(feature.geometry.coordinates);
      const distance=Math.hypot(Number(screen.x)-x,Number(screen.y)-y);
      if(distance<=28&&(!nearest||distance<nearest.distance))nearest={distance,id:feature.properties.id};
    }
    return nearest?.id||null;
  }
  // The part of the map to draw: what is on screen and half a screen around
  // it, so a drag has trains to show before the next redraw.
  viewBox(){
    const {_sw:a,_ne:b}=this.map.getBounds(),tall=(b.lat-a.lat)/2,wide=(b.lng-a.lng)/2;
    return {south:a.lat-tall,north:b.lat+tall,west:a.lng-wide,east:b.lng+wide};
  }
  draw(timestamp,force=false){
    if(!this.ready||(!force&&timestamp-this.lastDraw<this.wait))return;
    this.lastDraw=timestamp;const now=Date.now();
    // Nothing to show and nothing shown: no update, so the map stays idle.
    if(!this.rows.length&&!this.lastFeatures.length)return;
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
    const zoom=this.map.getZoom(),box=this.viewBox(),metresPerPixel=78271.51696*Math.cos((box.south+box.north)/2*Math.PI/180)/(2**zoom);
    const near=place=>place.lat>=box.south&&place.lat<=box.north&&place.lon>=box.west&&place.lon<=box.east;
    const before=this.shown,shown=new Map(),groups=new Map();
    let fastest=0,moved=force;
    for(const row of this.rows){
      const id=String(row.id),was=before.get(id);
      // Off screen a train is only looked up every 2 s, to see whether it has come into view.
      if(was&&now-was.at<2000&&!near(was)){shown.set(id,was);continue;}
      const place=this.motionEngine.present(row,now,reduced),lat=Number(place.lat),lon=Number(place.lon);
      if(!Number.isFinite(lat)||!Number.isFinite(lon))continue;
      const spot=`${lat.toFixed(5)}|${lon.toFixed(5)}`,at={lat,lon,spot,at:now};shown.set(id,at);
      if(!near(at)){moved||=Boolean(was&&near(was));continue;}
      if(!was||!near(was))moved=true;
      else if(lat!==was.lat||lon!==was.lon){
        moved=true;
        const pixels=Math.hypot(lat-was.lat,(lon-was.lon)*Math.cos(lat*Math.PI/180))*111320/metresPerPixel;
        if(now>was.at)fastest=Math.max(fastest,pixels/(now-was.at)*1000);
      }
      // Together only while they stay together: a train passing through a
      // station is at the same spot for one frame, and must not nudge those standing there.
      const key=`${was?.spot||spot}>${spot}`;
      if(!groups.has(key))groups.set(key,[]);groups.get(key).push(place);
    }
    this.shown=shown;
    this.wait=frameInterval(groups.size,Boolean(this.selectedId),fastest);
    if(!moved&&!this.sliding)return;
    const features=[];
    let coincidentGroups=0,separatedObjects=0;
    const fan=new Map(),spots=new Map();this.sliding=false;
    for(const [key,group] of groups){
      let slots=null;
      if(group.length>1){
        coincidentGroups+=1;separatedObjects+=group.length;
        const here=new Set(group.map(row=>String(row.id)));
        slots=(this.spots.get(key)||[]).map(id=>here.delete(id)?id:null);
        for(const id of here){const free=slots.indexOf(null);if(free<0)slots.push(id);else slots[free]=id;}
        spots.set(key,slots);
      }
      group.forEach(row=>{
        let lat=Number(row.lat),lon=Number(row.lon);
        const id=String(row.id),to=slots?fanPlace(slots.indexOf(id)):{x:0,y:0},was=this.fan.get(id);
        // Joining or leaving a spot, it slides there instead of hopping.
        let slide=was||(before.has(id)?{x:0,y:0,to:{x:0,y:0}}:{x:to.x,y:to.y,to});
        if(slide.to.x!==to.x||slide.to.y!==to.y)slide={x:slide.x,y:slide.y,from:{x:slide.x,y:slide.y},to,since:timestamp};
        if(slide.from){
          const share=Math.min(1,(timestamp-slide.since)/FAN_EASE_MS),amount=share*share*(3-2*share);
          slide.x=slide.from.x+(to.x-slide.from.x)*amount;slide.y=slide.from.y+(to.y-slide.from.y)*amount;
          if(share<1)this.sliding=true;else delete slide.from;
        }
        if(slide.x||slide.y||slide.from)fan.set(id,slide);
        if(slide.x||slide.y){
          lat-=slide.y*metresPerPixel/111320;
          lon+=slide.x*metresPerPixel/(111320*Math.max(.2,Math.cos(lat*Math.PI/180)));
        }
        // In a lit track section the icon is smaller and carries no lateness dot:
        // the track around it already shows that colour. A badge is a sign and
        // always sits upright, whichever way the train is going.
        features.push({type:'Feature',id,geometry:{type:'Point',coordinates:[lon,lat]},properties:{id,selected:row.id===this.selectedId,icon:isFreight(row)?'live-freight':'live-train',section:Boolean(row.track_section),...(row.track_section?{}:punctuality(row))}});
      });
    }
    if(this.sliding)this.wait=Math.min(this.wait,features.length>300?66:33);
    this.fan=fan;this.spots=spots;this.lastFeatures=features;
    this.map.getSource('live-objects')?.setData({type:'FeatureCollection',features});
    this.container.dataset.objectCount=String(features.length);
    this.container.dataset.coincidentGroups=String(coincidentGroups);
    this.container.dataset.separatedObjects=String(separatedObjects);
  }
  // Animate only while there is something moving on screen and the page is
  // visible: an idle loop redrew the map every frame and kept phones busy.
  start(){
    if(!this.rows.length||document.hidden||(this.frame&&!this.resting))return;
    clearTimeout(this.resting);this.resting=0;
    const tick=time=>{
      if(!this.rows.length||document.hidden){this.draw(time,true);this.frame=0;return;}
      this.draw(time);
      const left=this.wait-(performance.now()-this.lastDraw);
      if(left<50){this.frame=requestAnimationFrame(tick);return;}
      // Nothing to draw for a while: sleep, rather than wake 60 times a second to find that out.
      this.resting=setTimeout(()=>{this.resting=0;this.frame=requestAnimationFrame(tick);},left-16);
    };
    this.frame=requestAnimationFrame(tick);
  }
  destroy(){cancelAnimationFrame(this.frame);clearTimeout(this.resting);this.frame=0;this.resizeObserver?.disconnect();this.leafMap.off('move zoom',this.sync);this.leafMap.off('resize',this.resize);this.leafMap.off('zoomanim',this.zoomAnim);this.map.remove();this.container.closest('.map-panel')?.classList.remove('maplibre-live-ready');}
}
