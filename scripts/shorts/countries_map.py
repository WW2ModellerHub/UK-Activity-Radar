"""The map for the "month of trains" Short (countries.js): countries and their
railways from Natural Earth (public domain), Britain's lines from our own site,
and the track from Reading to London.

    python3 scripts/shorts/countries_map.py FOLDER . scripts/shorts/countries-map.json

FOLDER holds adm.geojson and rail.geojson (ne_10m_admin_0_countries and
ne_10m_railroads from github.com/nvkelso/natural-earth-vector) and lines.json
(activityradar.uk/api/rail/lines/national).
"""
import json, math, heapq, sys
G=sys.argv[1]; REPO=sys.argv[2]; OUT=sys.argv[3]
BOX=(-14,34,22,61.5)
def merc(lon,lat): return (round(lon,4), round(math.degrees(math.log(math.tan(math.pi/4+math.radians(lat)/2))),4))
def dp(pts,tol):
    if len(pts)<3: return pts
    keep=[False]*len(pts); keep[0]=keep[-1]=True; st=[(0,len(pts)-1)]
    while st:
        a,b=st.pop(); ax,ay=pts[a]; bx,by=pts[b]; dx,dy=bx-ax,by-ay; L=dx*dx+dy*dy; m=0;k=-1
        for i in range(a+1,b):
            px,py=pts[i]; t=0 if L==0 else max(0,min(1,((px-ax)*dx+(py-ay)*dy)/L)); d=math.hypot(px-ax-t*dx,py-ay-t*dy)
            if d>m: m=d;k=i
        if m>tol: keep[k]=True; st+= [(a,k),(k,b)]
    return [p for p,q in zip(pts,keep) if q]
def inside(x,y,rings):
    c=False
    for r in rings:
        for (x1,y1),(x2,y2) in zip(r,r[1:]):
            if (y1>y)!=(y2>y) and x<(x2-x1)*(y-y1)/(y2-y1)+x1: c=not c
    return c
inbox=lambda p: BOX[0]<p[0]<BOX[2] and BOX[1]<p[1]<BOX[3]
KEYS={'Luxembourg':'LU','Portugal':'PT','Spain':'ES','Germany':'DE','Austria':'AT','United Kingdom':'GB'}
land=[]; featured={}
for f in json.load(open(G+'/adm.geojson'))['features']:
    n=f['properties']['ADMIN']; g=f['geometry']; polys=[g['coordinates']] if g['type']=='Polygon' else g['coordinates']
    rings=[]
    for poly in polys:
        r=poly[0]
        if not any(inbox(p) for p in r): continue
        xs=[p[0] for p in r]; ys=[p[1] for p in r]
        if max(xs)-min(xs)<.06 and max(ys)-min(ys)<.06 and n!='Luxembourg': continue
        if n in('Spain','Portugal') and max(ys)<36 : continue
        m=[merc(p[0],max(-80,min(84,p[1]))) for p in r]
        m=dp(m[:len(m)//2+1],.012 if n!='Luxembourg' else .003)[:-1]+dp(m[len(m)//2:],.012 if n!='Luxembourg' else .003)
        if len(m)<4: continue
        rings.append((m,xs,ys))
    if not rings: continue
    k=KEYS.get(n)
    if k:
        main=[m for m,xs,ys in rings if not (k=='GB' and max(xs)<-5.4 and min(ys)>54 and max(ys)<55.4)]   # Great Britain, not Northern Ireland
        featured[k]=main
        rest=[m for m,xs,ys in rings if m not in main]
        if rest: land.append(rest)
    else: land.append([m for m,_,_ in rings])
rails={k:[] for k in featured}
bb={k:(min(p[0] for r in v for p in r),min(p[1] for r in v for p in r),max(p[0] for r in v for p in r),max(p[1] for r in v for p in r)) for k,v in featured.items()}
for f in json.load(open(G+'/rail.geojson'))['features']:
    g=f['geometry']
    if not g: continue
    for l in ([g['coordinates']] if g['type']=='LineString' else g['coordinates']):
        if not inbox(l[0]): continue
        m=[merc(p[0],p[1]) for p in l]; mid=m[len(m)//2]
        for k in ('LU','PT','ES','DE','AT'):
            b=bb[k]
            if b[0]<=mid[0]<=b[2] and b[1]<=mid[1]<=b[3] and inside(*mid,featured[k]): rails[k].append(dp(m,.006 if k!='LU' else .002)); break
for l in json.load(open(G+'/lines.json'))['lines']: rails['GB'].append(dp([merc(p[1],p[0]) for p in l['points']],.004))
# Reading to London Paddington along the real track.
adj={}; key=lambda p:(round(p[0],5),round(p[1],5))
def link(a,b):
    d=math.hypot((a[0]-b[0])*.62,a[1]-b[1]); adj.setdefault(a,{})[b]=d; adj.setdefault(b,{})[a]=d
for f in json.load(open(REPO+'/app/assets/rail_track_geometry.geojson'))['features']:
    for l in f['geometry']['coordinates']:
        q=[key(p) for p in l if -1.05<p[0]<-.1 and 51.4<p[1]<51.6]
        for a,b in zip(q,q[1:]): link(a,b)
grid={}
for p in list(adj): grid.setdefault((int(p[0]*500),int(p[1]*500)),[]).append(p)
for p in list(adj):
    for i in(-1,0,1):
        for j in(-1,0,1):
            for q in grid.get((int(p[0]*500)+i,int(p[1]*500)+j),[]):
                if q!=p and q not in adj[p] and math.hypot((p[0]-q[0])*.62,p[1]-q[1])<.0012: link(p,q)
near=lambda x,y: min(adj,key=lambda p:math.hypot((p[0]-x)*.62,p[1]-y))
s,t=near(-.9717,51.4588),near(-.1774,51.5168); D={s:0};P={};h=[(0,s)]
while h:
    d,u=heapq.heappop(h)
    if u==t: break
    if d>D[u]: continue
    for v,w in adj[u].items():
        if d+w<D.get(v,9e9): D[v]=d+w;P[v]=u;heapq.heappush(h,(d+w,v))
path=[t]
while path[-1]!=s: path.append(P[path[-1]])
path=dp([merc(*p) for p in path[::-1]],.0008)
print('track degrees',round(D[t],3),'about',round(D[t]*69.1,1),'miles;',len(path),'points; rails',{k:len(v) for k,v in rails.items()})
json.dump({'land':land,'countries':featured,'rails':rails,'line':path},open(OUT,'w'),separators=(',',':'))
import os; print(os.path.getsize(OUT)//1024,'KB')
