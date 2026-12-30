// The path of every Starlink trip over Britain in a day, for long.js: run with 0, 1, 2 and 3 (a quarter of the fleet each).
// day.json for long.js is { tracks: all four sorted by time, count, see: added up from starlink-day.js }.
const fs=require('fs'),D=__dirname+'/../../prototypes/above-you/',S=require(D+'lib/satellite.min.js'),R=Math.PI/180;
const raw=fs.readFileSync(D+'cache/sats.csv','utf8').trim().split(/\r?\n/),h=raw[0].split(',');
const ZONE=[[-6.6,49.7],[1.7,50.6],[2.1,53],[-0.6,56],[-0.4,61],[-3.2,61],[-8.2,58.2],[-8.4,54],[-6.6,52]];
const within=(a,o)=>{let x=false;for(let i=0,j=8;i<9;j=i++){const [p,q]=ZONE[i],[c,d]=ZONE[j];if((q>a)!==(d>a)&&o<(c-p)*(a-q)/(d-q)+p)x=!x}return x};
const recs=raw.slice(1).map(l=>{const v=l.split(','),o={};h.forEach((k,i)=>o[k]=/^(OBJECT_|EPOCH)/.test(k)?v[i]:+v[i]);return o}).filter(o=>/^STARLINK/.test(o.OBJECT_NAME));
const part=+process.argv[2],T0=+new Date('2026-12-22T00:00Z'),out=[];
recs.forEach((o,n)=>{if(n%4!==part)return;const r=S.json2satrec(o);let run=null,hits=[],was=false;
 const end=()=>{if(run&&hits.length)for(const t of hits)out.push([t,run,n]);run=null;hits=[];was=false};
 for(let t=0;t<86400;t+=30){const d=new Date(T0+t*1000),p=S.propagate(r,d);if(!p||!p.position)break;const g=S.eciToGeodetic(p.position,S.gstime(d)),la=g.latitude/R,lo=((g.longitude/R+540)%360)-180;
  const far=Math.hypot(la-54.5,(lo+3)*Math.cos(la*R));if(far>16){end();t+=30*Math.max(0,Math.floor((far-16)/.075/30)-1);continue}
  (run=run||[]).push([+la.toFixed(2),+lo.toFixed(2)]);const i=within(la,lo);if(i&&!was)hits.push(t);was=i}end()});
fs.writeFileSync(`tracks${part}.json`,JSON.stringify(out));
