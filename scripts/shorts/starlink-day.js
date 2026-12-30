// Every Starlink over Britain for 24 hours from midnight on 22 December, at 30-second steps.
// From prototypes/above-you, a quarter of the fleet each: for i in 0 1 2 3; do node ../../scripts/shorts/starlink-day.js $i > day$i.json & done; wait
// Needs a satellite list from within a day or so of the date below. Add the four "count" and "see" lists together.
const fs=require('fs'),S=require(process.cwd()+'/lib/satellite.min.js'),R=Math.PI/180;
const raw=fs.readFileSync(fs.existsSync('cache/sats.csv')?'cache/sats.csv':'sats.csv','utf8').trim().split(/\r?\n/),h=raw[0].split(',');
const ZONE=[[-6.6,49.7],[1.7,50.6],[2.1,53],[-0.6,56],[-0.4,61],[-3.2,61],[-8.2,58.2],[-8.4,54],[-6.6,52]];
const within=(a,o)=>{let x=false;for(let i=0,j=8;i<9;j=i++){const [p,q]=ZONE[i],[c,d]=ZONE[j];if((q>a)!==(d>a)&&o<(c-p)*(a-q)/(d-q)+p)x=!x}return x};
const recs=raw.slice(1).map(l=>{const v=l.split(','),o={};h.forEach((k,i)=>o[k]=/^(OBJECT_|EPOCH)/.test(k)?v[i]:+v[i]);return o}).filter(o=>/^STARLINK/.test(o.OBJECT_NAME)).map(o=>({n:o.OBJECT_NAME,y:o.OBJECT_ID,r:S.json2satrec(o)}));
const T0=+new Date('2026-12-22T00:00Z'),STEP=30,part=+process.argv[2],mine=recs.filter((_,i)=>i%4===part);
const obs={latitude:52.48*R,longitude:-1.9*R,height:.1},N=2880,count=Array(N).fill(0),see=Array(N).fill(0),stay=[],ids=new Set();let passes=0;
const g=Array.from({length:N},(_,i)=>S.gstime(new Date(T0+i*STEP*1000)));
for(const s of mine){let run=0;for(let i=0;i<N;i++){const p=S.propagate(s.r,new Date(T0+i*STEP*1000));if(!p||!p.position)break;const d=S.eciToGeodetic(p.position,g[i]),la=d.latitude/R,lo=((d.longitude/R+540)%360)-180;
 const a=(la-54.5)*R,b=(lo+3)*R*Math.cos(la*R),far=Math.hypot(a,b)/R;if(far>16){if(run){stay.push(run);run=0;passes++}i+=Math.max(0,Math.floor((far-16)/.075/STEP)-1);continue}
 if(within(la,lo)){count[i]++;run++;ids.add(s.n)}else if(run){stay.push(run);run=0;passes++}
 if(S.ecfToLookAngles(obs,S.eciToEcf(p.position,g[i])).elevation/R>=25)see[i]++}}
console.log(JSON.stringify({count,see,stay,passes,ids:ids.size,total:recs.length}));
