(function(root){
  'use strict';

  const clamp=value=>Math.max(0,Math.min(1,Number(value)||0));
  const radians=value=>Number(value)*Math.PI/180;
  const motionStates=new Map();
  let lastPrune=0;

  function distanceKm(lat1,lon1,lat2,lon2){
    const radius=6371;
    const dLat=radians(lat2-lat1),dLon=radians(lon2-lon1);
    const a=Math.sin(dLat/2)**2+Math.cos(radians(lat1))*Math.cos(radians(lat2))*Math.sin(dLon/2)**2;
    return radius*2*Math.atan2(Math.sqrt(a),Math.sqrt(1-a));
  }

  function usablePath(points){
    return (Array.isArray(points)?points:[])
      .map(point=>[Number(point?.[0]),Number(point?.[1])])
      .filter(point=>Number.isFinite(point[0])&&Number.isFinite(point[1]));
  }

  // Everything measured once per line of points, however many frames draw it.
  const tracks=new WeakMap();
  function trackOf(points){
    const known=Array.isArray(points)?tracks.get(points):null;
    if(known&&known.count===points.length)return known;
    const usable=usablePath(points),legs=[];let total=0;
    for(let index=1;index<usable.length;index+=1){
      const length=distanceKm(...usable[index-1],...usable[index]);
      if(!Number.isFinite(length)||length<=0)continue;
      legs.push({from:usable[index-1],to:usable[index],length,start:total});total+=length;
    }
    const track={count:points?.length,usable,legs,total};
    if(Array.isArray(points))tracks.set(points,track);
    return track;
  }
  // The same for two copies of the same line.
  function signature(points){const track=trackOf(points);return track.text??=JSON.stringify(track.usable);}

  // The place so many km along a line.
  function placeAt(points,km){
    const {legs,total}=trackOf(points);
    if(!legs.length)return null;
    const at=Math.max(0,Math.min(total,Number(km)||0));
    const leg=legs.find(item=>at<=item.start+item.length)||legs[legs.length-1];
    const local=clamp((at-leg.start)/leg.length);
    const lat1=radians(leg.from[0]),lat2=radians(leg.to[0]),deltaLon=radians(leg.to[1]-leg.from[1]);
    const y=Math.sin(deltaLon)*Math.cos(lat2);
    const x=Math.cos(lat1)*Math.sin(lat2)-Math.sin(lat1)*Math.cos(lat2)*Math.cos(deltaLon);
    return {lat:leg.from[0]+(leg.to[0]-leg.from[0])*local,lon:leg.from[1]+(leg.to[1]-leg.from[1])*local,
      bearing:(Math.atan2(y,x)*180/Math.PI+360)%360};
  }
  function samplePath(points,fraction){
    const {total}=trackOf(points),place=placeAt(points,clamp(fraction)*total);
    return place&&{...place,total,fraction:clamp(fraction)};
  }

  // The points of a line from one distance along it to another, either way round.
  function stretch(points,fromKm,toKm){
    const low=Math.min(fromKm,toKm),high=Math.max(fromKm,toKm),start=placeAt(points,low),end=placeAt(points,high);
    if(!start||!end)return [];
    const result=[[start.lat,start.lon]];
    for(const leg of trackOf(points).legs){
      const at=leg.start+leg.length;
      if(at>low&&at<high)result.push(leg.to);
    }
    if(distanceKm(...result[result.length-1],end.lat,end.lon)>.001)result.push([end.lat,end.lon]);
    return fromKm>toKm?result.reverse():result;
  }
  function pathSection(points,fromFraction,toFraction){
    const {total}=trackOf(points),from=clamp(fromFraction);
    return stretch(points,from*total,Math.max(from,clamp(toFraction))*total);
  }

  // Find the closest place on mapped railway geometry. Corrections then
  // travel along that geometry instead of drawing a chord across the map.
  function nearestOn(points,lat,lon){
    const {legs}=trackOf(points),targetLat=Number(lat),targetLon=Number(lon);
    if(!legs.length||!Number.isFinite(targetLat)||!Number.isFinite(targetLon))return null;
    const latScale=Math.cos(radians(targetLat));
    let best=null,bestSquare=Infinity;
    for(const leg of legs){
      const ax=(leg.from[1]-targetLon)*latScale,ay=leg.from[0]-targetLat;
      const dx=(leg.to[1]-leg.from[1])*latScale,dy=leg.to[0]-leg.from[0],denominator=dx*dx+dy*dy;
      const local=denominator>0?clamp(-(ax*dx+ay*dy)/denominator):0;
      const px=ax+dx*local,py=ay+dy*local,square=px*px+py*py;
      if(square<bestSquare){bestSquare=square;best={leg,local};}
    }
    const {leg,local}=best;
    const atLat=leg.from[0]+(leg.to[0]-leg.from[0])*local,atLon=leg.from[1]+(leg.to[1]-leg.from[1])*local;
    return {km:leg.start+leg.length*local,distance:distanceKm(targetLat,targetLon,atLat,atLon),lat:atLat,lon:atLon};
  }
  function nearestPathFraction(points,lat,lon){
    const near=nearestOn(points,lat,lon);
    return near&&{fraction:near.km/trackOf(points).total,distance:near.distance,lat:near.lat,lon:near.lon};
  }

  function projectPosition(lat,lon,bearing,distance){
    const angular=distance/6371,heading=radians(bearing),p1=radians(lat),l1=radians(lon);
    const p2=Math.asin(Math.sin(p1)*Math.cos(angular)+Math.cos(p1)*Math.sin(angular)*Math.cos(heading));
    const l2=l1+Math.atan2(Math.sin(heading)*Math.sin(angular)*Math.cos(p1),Math.cos(angular)-Math.sin(p1)*Math.sin(p2));
    return {lat:p2*180/Math.PI,lon:((l2*180/Math.PI+540)%360)-180};
  }

  function ease(value){
    const progress=clamp(value);
    return progress<.5?4*progress*progress*progress:1-Math.pow(-2*progress+2,3)/2;
  }

  function correctionDuration(distance){
    return Math.max(280,Math.min(2600,280+Math.sqrt(Math.max(0,distance))*720));
  }
  // A train catching up after a late report or a new timetable leg runs
  // visibly faster along the track - about 135 mph above its own pace - for
  // up to a minute, instead of covering a kilometre or more in one second (user
  // screenshots, South Wigston: two smooth frames, then a 1.5 km leap).
  const TRAIN_CATCH_UP_KM_PER_S=.06;
  // Smoothstep: eases in and out with half the peak speed of ease() above.
  function gentle(value){const t=clamp(value);return t*t*(3-2*t);}
  function trainCatchUpMs(distance){
    return Math.max(1200,Math.min(60000,Math.max(0,distance)/TRAIN_CATCH_UP_KM_PER_S*1000));
  }

  function stateKey(activity){return `${activity?.type||'object'}:${activity?.id||activity?.source_id||activity?.name||''}`;}

  function remember(key,state,now){
    state.lastSeen=now;motionStates.set(key,state);
    if(now-lastPrune>60000){
      lastPrune=now;
      for(const [storedKey,stored] of motionStates){if(now-(stored.lastSeen||0)>300000)motionStates.delete(storedKey);}
    }
    return state;
  }

  // Server-minus-device clock offset. Rail estimate windows are stamped on
  // the server clock; a device a few seconds fast or slow otherwise starts
  // every train late, runs it ahead, then yanks it back on the next report.
  let clockOffsetMs=0;
  function setServerTime(serverMs,receivedAt=Date.now()){
    const offset=Number(serverMs)-Number(receivedAt);
    if(!Number.isFinite(offset)||Math.abs(offset)>6*3600000)return clockOffsetMs;
    // Smooth network jitter; adopt large first corrections immediately.
    clockOffsetMs=Math.abs(offset-clockOffsetMs)>5000?offset:clockOffsetMs*.8+offset*.2;
    return clockOffsetMs;
  }
  function clockOffset(){return clockOffsetMs;}

  // Point-to-point corrections may glide when no railway path is available.
  // A correction *to* proven railway geometry must never use that fallback:
  // with no way to it along the railway, the train is placed there at once
  // instead of visibly crossing fields to reach it.
  const TRAIN_GLIDE_MAX_KM=6;
  // Corrections along the railway itself never leave the track, so they may
  // cover more ground before a direct placement is preferable.
  const TRAIN_PATH_GLIDE_MAX_KM=30;
  // A new report that puts the train slightly *behind* where it is drawn is
  // normal timetable/reporting noise. Hold position until the estimate catches
  // up instead of visibly reversing along the track.
  // Seen at Hinckley: the estimate reached the platform 90 s before the
  // train, then a signal step put it 2 km back and it slid backwards. Hold
  // for that too, but not for ever: after TRAIN_HOLD_MAX_MS it eases back.
  const TRAIN_HOLD_MAX_KM=4;
  const TRAIN_HOLD_MAX_MS=150000;
  // A report with no onward leg yet: the leg usually follows within seconds.
  const TRAIN_HOLD_AT_PLACE_MS=10000;
  // On one leg a train's place moves steadily, at most twice the leg's average
  // speed. 150 m more than that between two frames is a change of mind to catch
  // up with, not movement. After 10 s unwatched it is placed at once.
  const TRAIN_LEAP_KM=.15;
  const TRAIN_LEAP_WATCHED_MS=10000;
  // How far short of an unconfirmed stop a train waits (see trainTarget).
  const ARRIVAL_HOLD_KM=.2;
  // The drawn marker counts as "on" a new path within this distance.
  const TRAIN_ON_PATH_KM=.35;

  // Distance along a leg after `elapsed` of `total` seconds: speeding up from
  // a stand over `accel` s, braking to a stop over `brake` s, steady between
  // (Network Rail running times; app/running_profile.py does the same sum).
  function legFraction(elapsed,total,accel,brake){
    if(!(total>0))return 1;
    const t=Math.max(0,Math.min(total,elapsed));
    let a=Math.max(0,Number(accel)||0),b=Math.max(0,Number(brake)||0);
    if(a+b>=total)a=b=0;
    const speed=1/(total-a/2-b/2);
    if(a&&t<a)return speed*t*t/(2*a);
    if(b&&t>total-b){const left=total-t;return 1-speed*left*left/(2*b);}
    return speed*(t-a/2);
  }

  // What a train's leg says, read once per update rather than on every frame.
  const legsRead=new WeakMap();
  function legOf(activity){
    const {estimate_started_at:from,estimate_due_at:to,estimate_path:points}=activity,known=legsRead.get(activity);
    if(known&&known.from===from&&known.to===to&&known.points===points)return known;
    const started=Date.parse(from||''),due=Date.parse(to||''),{usable:path,total}=trackOf(points);
    const runs=total>0&&Number.isFinite(started)&&Number.isFinite(due)&&due>started;
    const leg={from,to,points,started,due,path,total,runs,key:runs?`path|${from}|${to}|${signature(points)}`:''};
    legsRead.set(activity,leg);
    return leg;
  }

  function trainTarget(activity,serverNow){
    const {started,due,path,total,runs,points,key}=legOf(activity);
    if(runs&&serverNow>=started){
      let fraction=clamp(legFraction((serverNow-started)/1000,(due-started)/1000,activity.estimate_accel_s,activity.estimate_brake_s));
      // Not past the next signal berth until the train steps into it (learned
      // on the server; only on the leg it was set for, and only for 3 minutes).
      const cap=activity.estimate_cap;
      if(Array.isArray(cap)&&cap.length>=6&&serverNow<=cap[5]&&fraction>cap[4]){
        const first=path[0],last=path[path.length-1];
        if(Math.abs(first[0]-cap[0])<1e-4&&Math.abs(first[1]-cap[1])<1e-4&&Math.abs(last[0]-cap[2])<1e-4&&Math.abs(last[1]-cap[3])<1e-4)fraction=clamp(cap[4]);
      }
      // A train is not drawn at its next stop until a report says it got
      // there: on time by the timetable is not arrived. It waits ~200 m out.
      // (An arrival leg from a signalling step already knows when it arrives.)
      if(Number(activity.estimate_brake_s)>0&&activity.rail_event_type!=='Arrival'){
        fraction=Math.min(fraction,Math.max(0,1-ARRIVAL_HOLD_KM/Math.max(total,ARRIVAL_HOLD_KM*2)));
      }
      const km=fraction*total,sample=placeAt(points,km);
      if(sample)return {mode:'path',path:points,fraction,km,total,sample,legMs:due-started,key};
    }
    const lat=Number(activity.lat),lon=Number(activity.lon);
    if(!Number.isFinite(lat)||!Number.isFinite(lon))return null;
    return {mode:'point',next:points,sample:{lat,lon,bearing:activity.bearing},key:`point|${lat.toFixed(6)}|${lon.toFixed(6)}`};
  }

  // The way along the railway from where a train is drawn (so many km along
  // one line) to where it should be (so many km along another), through the
  // place where the two lines touch. A new leg need not begin where the last
  // one ended: a report a minute late puts the train back on a stretch it was
  // already drawn beyond, and at a junction the two only share the first part.
  // Seen on 31 Dec at Loughborough: 8 km in one frame, on one and the same line.
  // Returns one line through both places: the train is at `fromKm` along it,
  // and `offset` turns a distance along the new line into one along this line.
  function wayBetween(oldLine,drawnKm,newLine,targetKm){
    let best=null;
    const consider=(a,b,gap)=>{
      if(gap>TRAIN_ON_PATH_KM)return;
      if(a>drawnKm+.001&&b>targetKm+.001)return;    // both are short of it: the train would run on to there and back again
      const km=Math.abs(a-drawnKm)+Math.abs(b-targetKm)+gap*3;
      if(!best||km<best.km)best={a,b,km};
    };
    const vertices=points=>{const {legs,total}=trackOf(points);return [...legs.map(leg=>[leg.start,leg.from]),[total,legs[legs.length-1].to]];};
    const target=placeAt(newLine,targetKm);
    for(const [km,point] of [...vertices(newLine),[targetKm,[target.lat,target.lon]]]){const near=nearestOn(oldLine,...point);consider(near.km,km,near.distance);}
    for(const [km,point] of vertices(oldLine)){const near=nearestOn(newLine,...point);consider(km,near.km,near.distance);}
    if(!best)return null;
    const {a,b}=best,ahead=targetKm>=b-.001;
    if(ahead){
      const first=stretch(oldLine,drawnKm,a),line=[...first,...stretch(newLine,b,trackOf(newLine).total)];
      const joined=trackOf(line).total-(trackOf(newLine).total-b);
      return {line,fromKm:0,offset:joined-b,limit:Infinity,backUntil:a<drawnKm?joined:0};
    }
    const line=[...stretch(newLine,0,b),...stretch(oldLine,a,drawnKm)];
    return {line,fromKm:trackOf(line).total,offset:0,limit:b,backUntil:0};
  }

  // The line a train has been drawn along: its last leg, and up to 30 km before it.
  function followedTrack(before,path){
    const start=trackOf(path).usable[0],near=before&&nearestOn(before,...start);
    if(!near||near.distance>TRAIN_ON_PATH_KM||near.km<.01)return path;
    return [...stretch(before,Math.max(0,near.km-30),near.km),...trackOf(path).usable];
  }

  function beginTrainCorrection(state,target,now){
    const from=state.displayed,lines=[state.way?.line,state.track].filter(line=>line&&trackOf(line).total>0);
    state.key=target.key;delete state.way;delete state.chord;delete state.holdStarted;delete state.correctionStarted;delete state.correctionMs;
    const leg=target.path||(trackOf(target.next).total>0?target.next:null);
    if(leg)state.track=followedTrack(state.track,leg);
    if(!from)return;
    const drawnOn=line=>{const near=nearestOn(line,from.lat,from.lon);return near&&near.distance<=TRAIN_ON_PATH_KM?near.km:null;};
    let way=null;
    if(target.mode==='path'){
      const km=drawnOn(target.path);
      if(km!==null)way={line:target.path,fromKm:km,offset:0,limit:Infinity,backUntil:0};
      else for(const line of lines){
        const drawn=drawnOn(line);
        if(drawn!==null)way=wayBetween(line,drawn,target.path,target.km);
        if(way)break;
      }
    }else for(const line of lines){
      const drawn=drawnOn(line),near=nearestOn(line,target.sample.lat,target.sample.lon);
      if(drawn!==null&&near.distance<=TRAIN_ON_PATH_KM){way={line,fromKm:drawn,toKm:near.km,limit:Infinity,backUntil:0};break;}
    }
    if(way){
      const gap=placeOn(way,target)-way.fromKm;
      if(Math.abs(gap)<.001&&target.mode!=='path')return;
      if(Math.abs(gap)>TRAIN_PATH_GLIDE_MAX_KM)return;
      state.way=way;
      if(gap<0&&-gap<=TRAIN_HOLD_MAX_KM)state.holdStarted=now;
      else{state.correctionStarted=now;state.correctionMs=trainCatchUpMs(Math.abs(gap));}
      return;
    }
    // Between two reported places with no track known between them: a short glide.
    // Never onto a railway path, which would cross fields to reach it.
    if(target.mode==='path')return;
    const gap=distanceKm(from.lat,from.lon,target.sample.lat,target.sample.lon);
    if(gap<.001||gap>TRAIN_GLIDE_MAX_KM)return;
    state.chord={lat:from.lat,lon:from.lon,bearing:from.bearing};state.correctionStarted=now;state.correctionMs=trainCatchUpMs(gap);
  }
  // Where on that way the train should be now, in km along it.
  function placeOn(way,target){return target.mode==='path'?way.offset+target.km:way.toKm;}

  // ---- Track sections ----
  // Signalling says which stretch of track a train is on, not where on it.
  // In this mode that stretch is lit under the train. The icon still glides
  // along it: when it rested in the middle and slid to the next stretch, every
  // step was a hop of 1-10 km in under two seconds (31 Dec: five times as many
  // jumps as the moving dots, on the same ten minutes of live data).
  let sectionMode=false;
  function setSectionMode(on){sectionMode=Boolean(on);}

  // The stretch a train is on now: from the berth it last stepped into to the
  // next one where both are known, else from its last report to its next.
  // null when it stands at a place (not started yet, or in the platform).
  function findSection(activity,serverNow){
    const started=Date.parse(activity?.estimate_started_at||''),due=Date.parse(activity?.estimate_due_at||'');
    if(!Number.isFinite(started)||!Number.isFinite(due)||due<=started||serverNow<started)return null;
    if(serverNow>=due&&activity.rail_event_type==='Arrival')return null;
    const path=trackOf(activity.estimate_path).usable;
    if(path.length<2)return null;
    let from=0,to=1,signalled=false;
    const cap=activity.estimate_cap,first=path[0],last=path[path.length-1];
    if(Array.isArray(cap)&&cap.length>=6&&Math.abs(first[0]-cap[0])<1e-4&&Math.abs(first[1]-cap[1])<1e-4
        &&Math.abs(last[0]-cap[2])<1e-4&&Math.abs(last[1]-cap[3])<1e-4){
      if(Number.isFinite(cap[6])){from=clamp(cap[6]);signalled=true;}
      if(serverNow<=cap[5])to=clamp(cap[4]);   // later it may have gone on unseen
    }
    if(to-from<.001){to=1;if(to-from<.001)return null;}
    const points=pathSection(activity.estimate_path,from,to);
    if(points.length<2)return null;
    // Moved on by its timetable, with no report for this stretch yet.
    const booked=!signalled&&/^(timetable estimate|estimated )/i.test(String(activity.position_label||''));
    return {path,from,to,points,signalled,booked,
      key:`${path.length}|${first.join()}|${last.join()}|${from.toFixed(4)}|${to.toFixed(4)}`};
  }

  function sectionState(activity,now){
    const key=stateKey(activity);
    let state=motionStates.get(key);
    if(!state||state.kind!=='train')state={kind:'train'};
    // Asked for on every frame, changes with a report: look twice a second.
    if(state.sectionFor!==activity||!(now-state.sectionAt<500&&now>=state.sectionAt)){
      state.sectionFor=activity;state.sectionAt=now;
      state.section=findSection(activity,now+clockOffsetMs);
    }
    return remember(key,state,now);
  }
  function trainSection(activity,now=Date.now()){return activity?.type==='train'?sectionState(activity,now).section:null;}
  // What the lit stretch means, in words, on the train that is on it.
  function onSection(shown,activity,section){
    const where=section.booked?'Should be on the dotted stretch of track, by its timetable'
      :section.signalled?'Somewhere on the lit section of track, from its last signal'
      :'Somewhere on the lit stretch of track, between its last report and its next';
    return {...shown,position_method:'estimated',track_section:section.booked?'booked':'live',
      position_label:`${where} • ${activity.position_label||''}`};
  }

  function trainPresentation(activity,now,reducedMotion){
    const shown=trainMotion(activity,now,reducedMotion);
    const section=sectionMode?sectionState(activity,now).section:null;
    return section?onSection(shown,activity,section):shown;
  }

  function trainMotion(activity,now,reducedMotion){
    if(reducedMotion)return activity;
    const target=trainTarget(activity,now+clockOffsetMs);
    if(!target)return activity;
    const key=stateKey(activity);
    let state=motionStates.get(key);
    if(!state||state.kind!=='train'){
      state={kind:'train',key:target.key};
    }else if(state.key!==target.key||(target.mode==='path'&&target.km>state.way?.limit)){
      beginTrainCorrection(state,target,now);
    }else if(target.mode==='path'&&Number.isFinite(state.targetFraction)&&now-state.targetAt<TRAIN_LEAP_WATCHED_MS
        &&(Math.abs(target.fraction-state.targetFraction)-2*Math.max(0,now-state.targetAt)/target.legMs)*target.total>TRAIN_LEAP_KM){
      // The same leg, but its limit has just gone or changed: held at a signal
      // for 3 minutes, a train was put 3-10 km further on in a single frame.
      beginTrainCorrection(state,target,now);
    }
    if(target.mode==='path')state.targetFraction=target.fraction;else delete state.targetFraction;
    if(trackOf(target.path||target.next).total>0)state.track??=target.path||target.next;
    state.targetAt=now;
    let sample=target.sample;
    const way=state.way,due=way?placeOn(way,target):0;
    if(way&&Number.isFinite(state.holdStarted)){
      if(due>=way.fromKm){delete state.way;delete state.holdStarted;}
      else if(now-state.holdStarted>(target.mode==='path'?TRAIN_HOLD_MAX_MS:TRAIN_HOLD_AT_PLACE_MS)){
        // Still behind after the wait: the report was right. Ease back along the track.
        delete state.holdStarted;state.correctionStarted=now;state.correctionMs=trainCatchUpMs(way.fromKm-due);
      }
    }
    const progress=Number.isFinite(state.correctionStarted)?clamp((now-state.correctionStarted)/state.correctionMs):0;
    if(progress>=1){delete state.way;delete state.chord;delete state.correctionStarted;delete state.correctionMs;}
    else if(state.way){
      const km=way.fromKm+(due-way.fromKm)*gentle(progress),place=placeAt(way.line,km);
      if(km<way.backUntil)place.bearing=(place.bearing+180)%360;   // easing back, not turned round
      sample=place;
    }else if(state.chord){
      const from=state.chord,amount=gentle(progress);
      sample={lat:from.lat+(sample.lat-from.lat)*amount,lon:from.lon+(sample.lon-from.lon)*amount,
        bearing:Number.isFinite(Number(from.bearing))?from.bearing:sample.bearing};
    }
    state.displayed={lat:sample.lat,lon:sample.lon,bearing:sample.bearing};remember(key,state,now);
    if(target.mode!=='path')return state.way||state.chord?{...activity,lat:sample.lat,lon:sample.lon}:activity;
    return {...activity,lat:sample.lat,lon:sample.lon,bearing:sample.bearing,
      position_method:'estimated',position_label:`Estimated along the published railway path between confirmed reports • ${activity.position_label||''}`};
  }

  // When a new report moves a vehicle's position, the jump is not shown:
  // the difference is blended away over a few seconds, so nothing snaps back.
  // A jump too big to be a correction (a reconnect) is taken at once.
  const BLEND_MS={aircraft:2500,bus:3000};
  const BLEND_MAX_KM={aircraft:8,bus:1};
  function startBlend(state,raw,now,kind){
    const from=state.displayed;
    if(!from||!raw)return;
    const gap=distanceKm(from.lat,from.lon,raw.lat,raw.lon);
    if(gap<.001||gap>BLEND_MAX_KM[kind]){delete state.offset;return;}
    state.offset={lat:from.lat-raw.lat,lon:from.lon-raw.lon};state.offsetStarted=now;
    // A bigger correction (a plane that turned during a long gap) eases over longer, up to 8 s.
    state.offsetMs=Math.max(BLEND_MS[kind],Math.min(8000,gap*1500));
  }
  function blended(state,raw,now,kind){
    if(!state.offset)return raw;
    const progress=clamp((now-state.offsetStarted)/(state.offsetMs||BLEND_MS[kind]));
    if(progress>=1){delete state.offset;delete state.offsetStarted;return raw;}
    const left=1-ease(progress);
    return {lat:raw.lat+state.offset.lat*left,lon:raw.lon+state.offset.lon*left};
  }

  // Aircraft are shown a few seconds behind real time and moved between their
  // two latest real reports, so they never overshoot and get pulled back:
  // the "entity interpolation" games use, and what FlightAware's maps do. The
  // delay is the plane's usual gap between reports, at most 8 s. Past its
  // newest report a plane carries on along its track and speed for up to 22 s.
  const AIRCRAFT_DELAY_MAX_MS=8000;
  function aircraftReport(activity){
    return {t:Date.parse(activity.last_updated||''),lat:Number(activity.lat),lon:Number(activity.lon),
      speed:Number(activity.speed),bearing:Number(activity.bearing)};
  }
  // 1.5x the plane's usual gap between reports, 22-150 s; 90 s before there is a gap to go on.
  function aircraftProjectionLimitS(reports){
    if(reports.length<2)return 90;
    const gaps=[];
    for(let index=1;index<reports.length;index+=1)gaps.push((reports[index].t-reports[index-1].t)/1000);
    gaps.sort((a,b)=>a-b);
    return Math.max(22,Math.min(150,1.5*gaps[Math.floor(gaps.length/2)]));
  }
  function aircraftRaw(reports,serverNow){
    const newest=reports[reports.length-1];
    let delay=0;
    if(reports.length>1){
      const gaps=[];
      for(let index=1;index<reports.length;index+=1)gaps.push(reports[index].t-reports[index-1].t);
      gaps.sort((a,b)=>a-b);
      delay=Math.min(AIRCRAFT_DELAY_MAX_MS,Math.max(0,gaps[Math.floor(gaps.length/2)]));
    }
    const at=serverNow-delay;
    for(let index=reports.length-1;index>0;index-=1){
      const a=reports[index-1],b=reports[index];
      if(at>=a.t&&at<=b.t&&b.t>a.t){
        const share=(at-a.t)/(b.t-a.t);
        return {lat:a.lat+(b.lat-a.lat)*share,lon:a.lon+(b.lon-a.lon)*share};
      }
    }
    if(at<reports[0].t)return {lat:reports[0].lat,lon:reports[0].lon};
    // Carry on along the track for as long as this plane's reports are apart:
    // the background feed reports each plane about every 60 s (up to 180 s),
    // and a 22 s limit left them frozen for most of each gap, then jumping.
    const age=Math.min(aircraftProjectionLimitS(reports),(at-newest.t)/1000);
    if(age>0&&Number.isFinite(newest.speed)&&Number.isFinite(newest.bearing)&&newest.speed>=5&&newest.speed<=800){
      return projectPosition(newest.lat,newest.lon,newest.bearing,newest.speed*1.852*age/3600);
    }
    return {lat:newest.lat,lon:newest.lon};
  }
  function aircraftPresentation(activity,now,reducedMotion){
    if(reducedMotion)return activity;
    const report=aircraftReport(activity);
    if(!Number.isFinite(report.t)||!Number.isFinite(report.lat)||!Number.isFinite(report.lon))return activity;
    const key=stateKey(activity),serverNow=now+clockOffsetMs;
    let state=motionStates.get(key);
    if(!state||state.kind!=='aircraft')state={kind:'aircraft',reports:[]};
    const newest=state.reports[state.reports.length-1];
    if(!newest||report.t>newest.t||(report.t===newest.t&&(report.lat!==newest.lat||report.lon!==newest.lon))){
      if(newest&&report.t===newest.t)state.reports.pop();
      state.reports.push(report);
      if(state.reports.length>6)state.reports.shift();
      startBlend(state,aircraftRaw(state.reports,serverNow),now,'aircraft');
    }
    const displayed=blended(state,aircraftRaw(state.reports,serverNow),now,'aircraft');
    state.displayed=displayed;remember(key,state,now);
    return {...activity,...displayed,position_method:'estimated',position_label:`Live estimate between ADS-B reports • ${activity.position_label||''}`};
  }

  // Bus route lines (from the bus's timetabled trip), by bus. With one, a
  // bus is snapped onto its road and moved along it, as live bus maps do,
  // rather than in a straight line that cuts corners.
  const busShapes=new Map();
  function setBusShape(id,points){
    const usable=usablePath(points);
    if(usable.length<2){busShapes.delete(`bus:${id}`);return;}
    const cumulative=[0];
    for(let index=1;index<usable.length;index+=1)cumulative.push(cumulative[index-1]+distanceKm(...usable[index-1],...usable[index]));
    busShapes.set(`bus:${id}`,{points:usable,cumulative,total:cumulative[cumulative.length-1]});
  }
  // Distance along the line (km) of the point on it nearest to lat/lon, and how far off the line that is.
  function alongShape(shape,lat,lon){
    const scale=Math.cos(radians(lat));let best=null;
    for(let index=1;index<shape.points.length;index+=1){
      const [aLat,aLon]=shape.points[index-1],[bLat,bLon]=shape.points[index];
      const ax=(aLon-lon)*scale,ay=aLat-lat,bx=(bLon-lon)*scale,by=bLat-lat;
      const dx=bx-ax,dy=by-ay,length=dx*dx+dy*dy;
      const share=length>0?clamp(-(ax*dx+ay*dy)/length):0;
      const px=ax+dx*share,py=ay+dy*share,offDegrees=Math.sqrt(px*px+py*py);
      if(!best||offDegrees<best.off)best={off:offDegrees,along:shape.cumulative[index-1]+(shape.cumulative[index]-shape.cumulative[index-1])*share};
    }
    return best?{along:best.along,offKm:best.off*111.32}:null;
  }
  function pointOnShape(shape,along){
    const target=Math.max(0,Math.min(shape.total,along));
    let index=1;
    while(index<shape.cumulative.length-1&&shape.cumulative[index]<target)index+=1;
    const from=shape.points[index-1],to=shape.points[index],span=shape.cumulative[index]-shape.cumulative[index-1];
    const share=span>0?(target-shape.cumulative[index-1])/span:0;
    const dLon=radians(to[1]-from[1]),y=Math.sin(dLon)*Math.cos(radians(to[0]));
    const x=Math.cos(radians(from[0]))*Math.sin(radians(to[0]))-Math.sin(radians(from[0]))*Math.cos(radians(to[0]))*Math.cos(dLon);
    return {lat:from[0]+(to[0]-from[0])*share,lon:from[1]+(to[1]-from[1])*share,bearing:(Math.atan2(y,x)*180/Math.PI+360)%360};
  }

  function busOnShape(activity,shape,now,state){
    const report=alongShape(shape,Number(activity.lat),Number(activity.lon));
    if(!report||report.offKm>.08){
      // Not on this line: a new trip, a diversion or a wrong match. Drop it;
      // the map asks for the current one again later.
      busShapes.delete(stateKey(activity));
      return null;
    }
    const updated=Date.parse(activity.last_updated||''),rawAge=Math.max(0,(now+clockOffsetMs-updated)/1000);
    const signature=`${activity.last_updated||''}|${activity.lat}|${activity.lon}`;
    if(state.shapeSignature!==signature){
      // Speed along the road: the reported one, else from the last two reports.
      const previous=state.shapeReport;
      state.shapeReport={t:updated,along:report.along};
      if(previous&&updated>previous.t){
        const seconds=(updated-previous.t)/1000,metresPerSecond=(report.along-previous.along)*1000/seconds;
        if(seconds>=5&&seconds<=180&&metresPerSecond>=0&&metresPerSecond<=25)state.shapeSpeed=metresPerSecond;
      }
      const reported=Number(activity.speed);
      if(Number.isFinite(reported)&&activity.speed!=null)state.shapeSpeed=reported<.7?0:Math.min(25,reported);
      state.shapeSignature=signature;
      state.shapeNew=true;
    }
    const speed=Number.isFinite(state.shapeSpeed)?state.shapeSpeed:0;
    // Carry on along the road for up to 30 s (about one report), then wait.
    const raw=Math.min(shape.total,report.along+speed*Math.min(30,rawAge)/1000);
    if(state.shapeNew){
      state.shapeNew=false;
      const shown=state.shapeShown;
      delete state.shapeHold;delete state.shapeOffset;
      if(Number.isFinite(shown)){
        const gap=shown-raw;
        // Ahead of the new report by a little: wait there rather than reverse.
        if(gap>0&&gap<.3)state.shapeHold=shown;
        else if(Math.abs(gap)<1){state.shapeOffset=gap;state.shapeOffsetStarted=now;}
      }
    }
    let along=raw;
    if(Number.isFinite(state.shapeHold)){
      if(raw>=state.shapeHold)delete state.shapeHold;else along=state.shapeHold;
    }else if(Number.isFinite(state.shapeOffset)){
      const progress=clamp((now-state.shapeOffsetStarted)/BLEND_MS.bus);
      if(progress>=1)delete state.shapeOffset;else along=raw+state.shapeOffset*(1-ease(progress));
    }
    state.shapeShown=along;
    return pointOnShape(shape,along);
  }

  // A bus between its last two reports, shown its usual report gap behind (at most 30 s).
  const BUS_DELAY_MAX_MS=30000;
  function busBetweenReports(reports,serverNow){
    const newest=reports[reports.length-1];
    let delay=0;
    if(reports.length>1){
      const gaps=[];
      for(let index=1;index<reports.length;index+=1)gaps.push(reports[index].t-reports[index-1].t);
      gaps.sort((a,b)=>a-b);
      delay=Math.min(BUS_DELAY_MAX_MS,Math.max(0,gaps[Math.floor(gaps.length/2)]));
    }
    const at=serverNow-delay;
    for(let index=reports.length-1;index>0;index-=1){
      const a=reports[index-1],b=reports[index];
      if(at>=a.t&&at<=b.t&&b.t>a.t){
        // A long silence or a jump of kilometres (a new trip) is not driven across.
        if(b.t-a.t>120000||distanceKm(a.lat,a.lon,b.lat,b.lon)>3)return {lat:b.lat,lon:b.lon};
        const share=(at-a.t)/(b.t-a.t);
        return {lat:a.lat+(b.lat-a.lat)*share,lon:a.lon+(b.lon-a.lon)*share};
      }
    }
    if(at<reports[0].t)return {lat:reports[0].lat,lon:reports[0].lon};
    return {lat:newest.lat,lon:newest.lon};
  }

  function busPresentation(activity,now,reducedMotion){
    if(reducedMotion)return activity;
    const updated=Date.parse(activity.last_updated||''),speed=Number(activity.speed),bearing=Number(activity.bearing);
    const rawAge=(now+clockOffsetMs-updated)/1000;
    if(!Number.isFinite(updated)||!Number.isFinite(Number(activity.lat))||!Number.isFinite(Number(activity.lon)))return activity;
    const key=stateKey(activity);
    let state=motionStates.get(key);
    if(!state||state.kind!=='bus')state={kind:'bus'};
    const shape=busShapes.get(key);
    const onRoad=shape?busOnShape(activity,shape,now,state):null;
    if(onRoad){
      state.displayed={lat:onRoad.lat,lon:onRoad.lon};remember(key,state,now);
      return {...activity,lat:onRoad.lat,lon:onRoad.lon,bearing:onRoad.bearing,position_method:'estimated',
        position_label:`Live estimate along its route from the latest BODS GPS report • ${activity.position_label||''}`};
    }
    // No route line: BODS publishes metres/second. Buses report only every
    // 10-30 s, too far apart to show them that far behind, so they carry on
    // along their last heading for one reporting interval (18 s) and hold.
    // A bus stopped (at a stop, in traffic) stays at its report, but still
    // through the blend: it eases back rather than snapping there.
    const moving=Number.isFinite(speed)&&Number.isFinite(bearing)&&rawAge>0&&speed>=.7&&speed<=45;
    if(!(activity.speed!=null&&Number.isFinite(speed))){
      // No speed reported (the live API mostly sends none): the bus sat still
      // for 15-30 s, then slid. Shown a report-gap behind and moved between its
      // last two real positions instead, as planes are: steady, never overshooting.
      if(!state.reports)state.reports=[];
      const report={t:updated,lat:Number(activity.lat),lon:Number(activity.lon)};
      const newest=state.reports[state.reports.length-1];
      if(!newest||report.t>newest.t){
        state.reports.push(report);if(state.reports.length>5)state.reports.shift();
        if(newest)startBlend(state,busBetweenReports(state.reports,now+clockOffsetMs),now,'bus');
      }
      const between=blended(state,busBetweenReports(state.reports,now+clockOffsetMs),now,'bus');
      state.displayed=between;remember(key,state,now);
      return {...activity,...between,position_method:'estimated',position_label:`Live estimate between BODS GPS reports • ${activity.position_label||''}`};
    }
    const raw=moving?projectPosition(Number(activity.lat),Number(activity.lon),bearing,speed*Math.min(18,rawAge)/1000)
      :{lat:Number(activity.lat),lon:Number(activity.lon)};
    const signature=`${activity.last_updated||''}|${activity.lat}|${activity.lon}|${bearing}|${speed}`;
    if(state.signature===undefined)state.signature=signature;
    else if(state.signature!==signature){state.signature=signature;startBlend(state,raw,now,'bus');}
    const displayed=blended(state,raw,now,'bus');
    state.displayed=displayed;remember(key,state,now);
    return {...activity,...displayed,position_method:'estimated',position_label:`Live estimate from the latest BODS GPS report • ${activity.position_label||''}`};
  }

  function present(activity,now=Date.now(),reducedMotion=false){
    if(!activity)return activity;
    if(activity.type==='train')return trainPresentation(activity,now,reducedMotion);
    if(activity.type==='bus')return busPresentation(activity,now,reducedMotion);
    if(['aircraft','sar'].includes(activity.type))return aircraftPresentation(activity,now,reducedMotion);
    return activity;
  }

  function reset(){motionStates.clear();busShapes.clear();lastPrune=0;clockOffsetMs=0;sectionMode=false;}

  root.UKActivityMotionEngine={distanceKm,samplePath,legFraction,nearestPathFraction,projectPosition,present,setSectionMode,trainSection,reset,setServerTime,clockOffset,setBusShape,hasBusShape:id=>busShapes.has(`bus:${id}`)};
})(window);
