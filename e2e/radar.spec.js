const { test, expect } = require('@playwright/test');
const { installAppFixture } = require('./support/app-fixture');

// Map moves and layer changes send a debounced (120 ms) viewport request, and
// the fixture socket answers each one with its standard snapshot. A test that
// injects its own snapshot must wait for those answers first, or a late one
// overwrites the injected data on slower machines.
async function waitForViewportRequestsToSettle(page) {
  await expect.poll(async () => {
    const before = await page.evaluate(() => window.__fixtureSocketMessages.length);
    await page.waitForTimeout(300);
    return before === await page.evaluate(() => window.__fixtureSocketMessages.length);
  }).toBe(true);
}

test.beforeEach(async ({ page }) => {
  await installAppFixture(page);
  await page.goto('/');
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout: 5000 });
});

test('app loads with its map and deterministic live snapshot', async ({ page }) => {
  await expect(page.locator('#map')).toBeVisible();
  await expect(page.locator('.leaflet-container')).toBeVisible();
  await expect(page.locator('.marker-bubble')).toHaveCount(0);
  await expect(page.locator('[data-layer-toggle][aria-pressed="true"]')).toHaveCount(0);
  await expect(page.locator('.ticker-items')).toContainText('Map clear');
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('.ticker-item')).toContainText(['London Express', 'Bus 7']);
});

test('first load centres the map on the visitor when location is available', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, 'geolocation', {
    configurable:true,
    value:{getCurrentPosition(success){success({coords:{latitude:52.4862,longitude:-1.8904}});},watchPosition(){return 1;},clearWatch(){}},
  }));
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await expect(page.locator('#map')).toHaveAttribute('data-map-center','52.4862,-1.8904');
  await expect(page.locator('#map')).toHaveAttribute('data-map-zoom','12');
  await expect(page.locator('#recenter')).toHaveText('My location');
});

test('Buses near me enables buses and opens the nearest live stop board', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await page.locator('[data-job="bus"]').click();
  await expect(page.locator('[data-layer-toggle="bus"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('#map')).toHaveAttribute('data-map-center','52.036,-0.772');
  await expect(page.locator('#detail-title')).toContainText('Central Station Stop A');
  await expect(page.locator('#detail-placeboard')).toContainText('City Centre');
  await expect(page.locator('#detail-placeboard')).toContainText('Arriva Midlands');
  await expect(page.locator('.place-marker')).toHaveCount(1);
  await expect(page.locator('.place-marker.place-bus_stop .bus-stop-dot')).toHaveCount(1);
  await expect(page.locator('#nearby-note')).toHaveClass(/hidden/);
  await page.locator('#detail-close').click();
  await expect(page.locator('.place-marker')).toHaveCount(0);
});

test('Today on the Radar shows verified live highlights', async ({ page }) => {
  await expect(page.locator('#today-radar')).toContainText('Steam Railtour 1Z80');
  await expect(page.locator('#today-radar')).not.toContainText('BEST NOW');
  await page.locator('#today-radar [data-today-activity="today-remote-1"]').click();
  await expect(page.locator('#detail-title')).toContainText('Steam Railtour 1Z80');
  await expect(page.locator('#map')).toHaveAttribute('data-map-center','57.12,-3.15');
  await expect(page.locator('[data-layer-toggle="train"]')).toHaveAttribute('aria-pressed','true');
});

test('Saved keeps a real station on this device', async ({ page }) => {
  await page.locator('#station-boards').click();
  await expect(page.locator('#detail-title')).toContainText('Milton Keynes Central');
  await expect(page.locator('.station-live-snapshot')).toBeVisible();
  await expect(page.locator('.station-headline')).toBeVisible();
  await expect(page.locator('.station-destinations')).toContainText('Direct to');
  await expect(page.locator('#detail-tech-toggle')).toBeHidden();
  await expect(page.locator('[data-station-save]')).toHaveText('Save station');
  await page.locator('[data-station-save]').click();
  await expect(page.locator('[data-station-save]')).toHaveText('Saved ✓');
  await page.locator('[data-workspace="live"]').click();
  await expect(page.locator('#saved-places-list')).toContainText('Milton Keynes Central');
  // With a place saved, the Saved tab shows its next departures and nearby activity.
  await expect(page.locator('.passing-next-card')).toBeVisible();
  await expect(page.locator('#my-radar-area')).toBeVisible();
  await expect(page.locator('#saved-places-count')).toHaveText('1');
});

test('a train opened from a station board can return to that board', async ({ page }) => {
  await page.locator('#station-boards').click();
  await page.locator('#detail-placeboard .board-clickable').first().click();
  await expect(page.locator('#detail-title')).toContainText('London Express');
  await expect(page.locator('#detail-back')).toBeVisible();
  await page.locator('#detail-back').click();
  await expect(page.locator('#detail-title')).toContainText('Milton Keynes Central');
  await expect(page.locator('#detail-placeboard')).toContainText('Manchester Piccadilly');
});

test('Passing Next uses the saved station live board', async ({ page }) => {
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  await page.locator('[data-workspace="live"]').click();
  await expect(page.locator('#passing-next')).toContainText('Manchester Piccadilly');
  await expect(page.locator('#passing-next')).toContainText('10:14');
});

test('a saved place can enable proactive train alerts after an explicit click', async ({ page }) => {
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  await page.locator('[data-workspace="live"]').click();
  await page.locator('#commute-alert-mode').selectOption('train');
  await page.locator('#commute-alert-enable').click();
  await expect(page.locator('#commute-alert-state')).toHaveText('ON');
  await expect(page.locator('#commute-alert-summary')).toContainText('Alerts are on for this phone.');
  await expect(page.locator('#commute-alert-summary')).toContainText('Train delays near Milton Keynes Central, 05:00 to 11:00');
});

test('shared live pages show broad facts without coordinates', async ({ page }) => {
  await page.goto('/live/train-live-1');
  await expect(page.locator('#share-card h1')).toContainText('London Express');
  await expect(page.locator('#share-card')).toContainText('Central Britain');
  await expect(page.locator('#share-card')).not.toContainText('52.0');
  await expect(page.locator('#share-card')).toContainText('No precise coordinates');
  await expect(page.locator('#share-card .open-radar')).toHaveAttribute('href','/?open=train-live-1');
});

test('a shared loco move explains itself in plain words', async ({ page }) => {
  const pageNow = await page.evaluate(() => Date.now());  // the test pages run on a fixed clock
  await page.route('**/api/share/td*', route => route.fulfill({ json:{
    activity_id:'td:0Z37', type:'train', name:'0Z37', badge:'LOCO MOVE', subtitle:'Train describer • BRINKLOW', status:'TD live • next berth unresolved',
    operator:'DB Cargo UK', next_stop:'Rugby', near:'Near Brinklow', location:'Southern Britain', delay_minutes:0,
    what_it_is:'A locomotive running on its own, with no passengers or wagons, usually to or from a depot or its next job.',
    code_note:'0Z37 is its signalling code: 0 means a light locomotive, Z a one-off move not in the regular timetable.',
    how_seen:'Railway signalling, position estimated between signals', source:'Network Rail TD',
    freshness:new Date(pageNow-3*60000).toISOString(), sensitive:false, safety_note:'No precise coordinates are included on this public page.', open_url:'/?open=td%3A0Z37' } }));
  await page.goto('/live/td%3A0Z37');
  const card = page.locator('#share-card');
  await expect(card.locator('.subtitle')).toHaveText('Near Brinklow');
  await expect(card.locator('.seen')).toHaveText('Last seen 3 min ago');
  await expect(card).toContainText('On time');
  await expect(card).toContainText('Rugby');
  await expect(card).toContainText('DB Cargo UK');
  await expect(card).toContainText('A locomotive running on its own');
  await expect(card).toContainText('0 means a light locomotive');
  await expect(card).not.toContainText('berth');
  await expect(card).not.toContainText('Train describer');
  await expect(card.locator('.open-radar')).toHaveText('Show it on the live map');
  await expect(card.locator('.open-radar')).toHaveAttribute('href','/?open=td%3A0Z37');
});

test('a link to the app with ?open= shows that train', async ({ page }) => {
  await page.goto('/?open=train-live-1');
  await expect(page.locator('#detail-title')).toContainText('London Express', { timeout:8000 });
  await expect(page.locator('[data-layer-toggle="train"]')).toHaveAttribute('aria-pressed','true');
  expect(new URL(page.url()).search).toBe('');
});

test('identical live snapshots do not churn existing map markers', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('[data-layer-toggle="bus"]').click();
  await page.locator('.useful-details summary').click();
  await page.locator('#place-mode').selectOption('all');
  await expect(page.locator('.place-marker')).toHaveCount(2);
  const before = await page.evaluate(() => ({
    applied: window.__radarDiagnostics.appliedSnapshots,
    moves: window.__leafletStats.markerMoves,
    icons: window.__leafletStats.markerIconUpdates,
    tooltips: window.__leafletStats.markerTooltipUpdates,
    clusters: window.__leafletStats.clusterRefreshes,
  }));
  await page.evaluate(() => window.__fixtureSocket.onmessage({ data: JSON.stringify(window.__fixtureSnapshot) }));
  await expect.poll(() => page.evaluate(() => window.__radarDiagnostics.appliedSnapshots)).toBe(before.applied + 1);
  const after = await page.evaluate(() => ({
    moves: window.__leafletStats.markerMoves,
    icons: window.__leafletStats.markerIconUpdates,
    tooltips: window.__leafletStats.markerTooltipUpdates,
    clusters: window.__leafletStats.clusterRefreshes,
  }));
  expect(after).toEqual({ moves:before.moves, icons:before.icons, tooltips:before.tooltips, clusters:before.clusters });
});

test('source-health-only deltas skip the map render path', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await expect(page.locator('.marker-bubble')).toHaveCount(2);
  // Marker clustering refreshes on its own animation frame after the markers
  // appear. Let that initial render settle before measuring the no-op delta.
  await page.waitForTimeout(250);
  const before = await page.evaluate(() => ({
    applied:window.__radarDiagnostics.appliedSnapshots,
    unchanged:window.__radarDiagnostics.unchangedSnapshots,
    activityRevision:document.querySelector('#map').dataset.activityCount,
    moves:window.__leafletStats.markerMoves,
    icons:window.__leafletStats.markerIconUpdates,
    tooltips:window.__leafletStats.markerTooltipUpdates,
    clusters:window.__leafletStats.clusterRefreshes,
  }));
  await page.evaluate(() => window.__fixtureSocket.onmessage({data:JSON.stringify({
    activity_delta:{upsert:[],remove:[]},
    stream:{transport:'delta',upserts:0,removals:0,selected_types:['train']},
    sources:window.__fixtureSnapshot.sources,
    summary:window.__fixtureSnapshot.summary,
  })}));
  await expect.poll(() => page.evaluate(() => window.__radarDiagnostics.appliedSnapshots)).toBe(before.applied+1);
  const after = await page.evaluate(() => ({
    unchanged:window.__radarDiagnostics.unchangedSnapshots,
    activityRevision:document.querySelector('#map').dataset.activityCount,
    moves:window.__leafletStats.markerMoves,
    icons:window.__leafletStats.markerIconUpdates,
    tooltips:window.__leafletStats.markerTooltipUpdates,
    clusters:window.__leafletStats.clusterRefreshes,
  }));
  expect(after).toEqual({
    unchanged:before.unchanged+1,
    activityRevision:before.activityRevision,
    moves:before.moves,
    icons:before.icons,
    tooltips:before.tooltips,
    clusters:before.clusters,
  });
});

test('a bus-only delta updates one marker without a full map render', async ({ page }) => {
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('.marker-bus')).toHaveCount(1);
  const before=await page.evaluate(()=>({
    full:window.__radarDiagnostics.fullMapRenders,
    delta:window.__radarDiagnostics.deltaMapRenders,
    applied:window.__radarDiagnostics.appliedSnapshots,
  }));
  await page.evaluate(()=>{
    const bus=window.__fixtureSnapshot.activities.find(row=>row.id==='bus-live-7');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{upsert:[{...bus,name:'Bus 7 delta',lat:Number(bus.lat)+0.005,last_updated:'2026-10-05T10:02:00Z'}],remove:[]},
      stream:{transport:'delta',upserts:1,removals:0,selected_types:['bus']},
      sources:window.__fixtureSnapshot.sources,summary:window.__fixtureSnapshot.summary,
    })});
  });
  await expect.poll(()=>page.evaluate(()=>window.__radarDiagnostics.appliedSnapshots)).toBe(before.applied+1);
  const after=await page.evaluate(()=>({
    full:window.__radarDiagnostics.fullMapRenders,
    delta:window.__radarDiagnostics.deltaMapRenders,
    renderMs:window.__radarDiagnostics.lastDeltaRenderMs,
  }));
  expect(after.full).toBe(before.full);
  expect(after.delta).toBe(before.delta+1);
  expect(after.renderMs).toBeLessThan(50);
  await expect(page.locator('.marker-bus')).toHaveCount(1);
});

test('live stream deltas update vehicles and hold transient train omissions without flicker', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('.marker-bubble')).toHaveCount(3);
  await waitForViewportRequestsToSettle(page);
  const movesBefore = await page.evaluate(() => window.__leafletStats.markerMoves);
  await page.evaluate(() => {
    const bus = window.__fixtureSnapshot.activities.find(row => row.id === 'bus-live-7');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{
        upsert:[{...bus,name:'Bus 7 refreshed',lat:Number(bus.lat)+0.01,last_updated:'2026-10-05T10:02:00Z'}],
        remove:['train-live-1'],
      },
      stream:{transport:'delta',upserts:1,removals:1,selected_types:['train','bus']},
      sources:window.__fixtureSnapshot.sources,
      summary:window.__fixtureSnapshot.summary,
    })});
  });
  // A single missing rail delta is not proof that the train ended. Keep the
  // existing marker during the grace period so a feed hand-off cannot blink.
  await expect(page.locator('.marker-bubble')).toHaveCount(3);
  const retainedTrain = await page.evaluate(() => window.__fixtureSnapshot.activities.find(row => row.id === 'train-live-1'));
  await page.evaluate(train => {
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{upsert:[train],remove:[]},
      stream:{transport:'delta',upserts:1,removals:0,selected_types:['train','bus']},
      sources:window.__fixtureSnapshot.sources,
      summary:window.__fixtureSnapshot.summary,
    })});
  }, retainedTrain);
  await expect(page.locator('.marker-bubble')).toHaveCount(3);
  await expect(page.locator('#map')).toHaveAttribute('data-activity-count','3');
  await expect.poll(() => page.evaluate(() => window.__leafletStats.markerMoves)).toBeGreaterThan(movesBefore);
});

test('after a pan a train out of view goes at once, and a moved bus arrives as a patch', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('.marker-bubble')).toHaveCount(3);
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const bus = window.__fixtureSnapshot.activities.find(row => row.id === 'bus-live-7');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{upsert:[],remove:['train-live-1'],
        patch:[{id:'bus-live-7',name:'Bus 7 patched',lat:Number(bus.lat)+0.01}],viewport:true},
    })});
  });
  await expect(page.locator('.marker-bubble')).toHaveCount(2);
  await expect(page.locator('#map')).toHaveAttribute('data-activity-count','2');
  // The patch kept everything else the bus had and took the new name.
  await page.locator('.marker-bus').first().evaluate(el => el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await expect(page.locator('#detail-title')).toContainText('Bus 7 patched');
});

test('trains sharing one station coordinate remain separately rendered', async ({ page }) => {
  await page.locator('#station-boards').click();
  await expect(page.locator('#map')).toHaveAttribute('data-map-zoom','10');
  const trainToggle=page.locator('[data-layer-toggle="train"]');
  if(await trainToggle.getAttribute('aria-pressed')!=='true')await trainToggle.click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first=window.__fixtureSnapshot.activities.find(row=>row.id==='train-live-1');
    const second={...first,id:'train-live-same-station',name:'1C17 St Pancras',headcode:'1C17',train_uid:'C1C17'};
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      ...window.__fixtureSnapshot,
      activities:[first,second],
      stream:{...window.__fixtureSnapshot.stream,selected_types:['train']},
    })});
  });
  await expect(page.locator('.marker-wrap-train.train-coincident-wrap')).toHaveCount(2);
  await expect(page.locator('.train-coincident-index')).toHaveText(['1','2']);
  await expect(page.locator('.train-service-tag')).toHaveText(['1A23','1C17']);
  const markerBoxes=await page.locator('.marker-wrap-train.train-coincident-wrap').evaluateAll(nodes=>nodes.map(node=>{
    const box=node.getBoundingClientRect();return {x:box.x+box.width/2,y:box.y+box.height/2};
  }));
  expect(Math.hypot(markerBoxes[0].x-markerBoxes[1].x,markerBoxes[0].y-markerBoxes[1].y)).toBeGreaterThan(35);
  await expect(page.locator('#map')).toHaveAttribute('data-coincident-train-groups','1');
  await expect(page.locator('#map')).toHaveAttribute('data-separated-train-markers','2');
});

test('trains move smoothly along mapped railway timing points between confirmed reports', async ({ page }) => {
  // As moving dots: with Track sections on, a train is shown by its section.
  await page.locator('[data-layer-chip="train"]').click();
  await page.locator('[data-sub-action="track-sections"]').click();
  await page.locator('#station-boards').click();
  await page.locator('#detail-placeboard .board-clickable').first().click();
  await expect(page.locator('#map')).toHaveAttribute('data-map-zoom','12');
  await expect(page.locator('#map')).toHaveAttribute('data-map-context','rail');
  await expect(page.locator('.train-published-route-guide')).toHaveCount(1);
  await expect(page.locator('#map')).toHaveAttribute('data-selected-rail-route-points','5');
  await expect(page.locator('#map')).toHaveAttribute('data-selected-rail-route-coverage','100');
  await expect(page.locator('#map')).toHaveAttribute('data-selected-rail-leg-points','0');
  // The route is drawn on the map; no explanatory text box accompanies it.
  await expect(page.locator('#detail-trail')).toHaveClass(/hidden/);
  await page.evaluate(() => {
    let now=Date.parse('2026-10-05T10:01:20Z');
    Date.now=()=>now+=1000;
    const train=window.__fixtureSnapshot.activities.find(row=>row.id==='train-live-1');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      ...window.__fixtureSnapshot,
      activities:window.__fixtureSnapshot.activities.map(row=>row.id==='train-live-1'?{
        ...train,
        reported_lat:52.04,
        reported_lon:-0.76,
        next_lat:52.08,
        next_lon:-0.70,
        estimate_path:[[52.04,-0.76],[52.055,-0.742],[52.08,-0.70]],
        next_location:'Bletchley',
        estimate_started_at:'2026-10-05T10:01:00Z',
        estimate_due_at:'2026-10-05T10:03:00Z',
      }:row),
    })});
  });
  await expect(page.locator('.marker-wrap-train .marker-estimated')).toHaveCount(1);
  await expect(page.locator('#map')).toHaveAttribute('data-selected-rail-route-points','5');
  await expect(page.locator('#map')).toHaveAttribute('data-selected-rail-leg-points','3');
  await expect(page.locator('#map')).toHaveAttribute('data-selected-rail-route-arrows','1');
  // Where it has been (grey) and where it is going (blue), split at the train.
  await expect(page.locator('.train-published-route-guide')).toHaveCount(1);
  await expect(page.locator('.train-route-done')).toHaveCount(1);
  await expect(page.locator('.train-route-arrow')).toHaveCount(1);
  await expect(page.locator('#detail-trail')).toHaveClass(/hidden/);
  const progressBefore=Number(await page.locator('#map').getAttribute('data-selected-rail-route-progress'));
  const movesBefore=await page.evaluate(()=>window.__leafletStats.markerMoves);
  await page.waitForTimeout(3500);
  await expect.poll(()=>page.evaluate(()=>window.__leafletStats.markerMoves)).toBeGreaterThan(movesBefore);
  await expect.poll(async()=>Number(await page.locator('#map').getAttribute('data-selected-rail-route-progress'))).toBeGreaterThan(progressBefore);
  await page.locator('.marker-wrap-train').first().evaluate(el=>el.dispatchEvent(new MouseEvent('mouseenter',{bubbles:true})));
  await expect(page.locator('.activity-tooltip')).toContainText('Estimated between reports');
  await page.locator('#detail-close').click();
  await expect(page.locator('.train-published-route-guide')).toHaveCount(0);
  await expect(page.locator('.train-route-done')).toHaveCount(0);
  await expect(page.locator('.train-route-arrow')).toHaveCount(0);
});

test('a followed train pulls the map along the railway, never back to where it was last reported', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const now=Date.now()+window.UKActivityMotionEngine.clockOffset(),train=window.__fixtureSnapshot.activities.find(row=>row.id==='train-live-1');
    window.__sendLeg=()=>window.__fixtureSocket.onmessage({data:JSON.stringify({...window.__fixtureSnapshot,
      activities:window.__fixtureSnapshot.activities.map(row=>row.id==='train-live-1'?{...train,id:'train-under-way',lat:52.04,lon:-0.76,reported_lat:52.04,reported_lon:-0.76,next_lat:52.14,next_lon:-0.76,
        delay_minutes:Math.round(Math.random()*9),estimate_path:[[52.04,-0.76],[52.14,-0.76]],estimate_started_at:new Date(now-180000).toISOString(),estimate_due_at:new Date(now+180000).toISOString()}:row)})});
    window.__sendLeg();
  });
  await expect(page.locator('.marker-bubble.marker-train')).toHaveCount(2);   // and the one that has just left the feed
  await page.locator('.marker-bubble.marker-train').last().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await page.locator('#track-activity').click();
  await expect(page.locator('#track-activity')).toHaveAttribute('aria-pressed','true');
  // It is drawn halfway along; the report it left behind is 5 km back.
  const pans=await page.evaluate(async()=>{
    const map=window.__stubMap,seen=[],pan=map.panTo.bind(map);
    map.panTo=(to,...rest)=>{const at=Array.isArray(to)?to:[to.lat,to.lng];seen.push(Number(at[0]));return pan(at,...rest);};
    for(let i=0;i<5;i+=1){window.__sendLeg();await new Promise(done=>setTimeout(done,700));}
    return seen;
  });
  expect(pans.length).toBeGreaterThan(1);
  expect(Math.min(...pans)).toBeGreaterThan(52.07);
  expect(Math.max(...pans)-Math.min(...pans)).toBeLessThan(.01);
});

test('close in, each train lights the section of track it is on and glides along it', async ({ page }) => {
  // The real map, not the test stand-in: the sections are drawn on it.
  for(const [file,contentType] of [['leaflet.js','text/javascript'],['leaflet.css','text/css']]){
    const body=require('node:fs').readFileSync(require('node:path').resolve(__dirname,'../app/static/vendor/leaflet',file));
    await page.route(`**/static/vendor/leaflet/${file}*`, route => route.fulfill({ contentType, body }));
  }
  await page.goto('/?lat=52.06&lon=-0.73&zoom=13');
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.locator('[data-layer-chip="train"]').click();
  const sendTrains=async()=>{await waitForViewportRequestsToSettle(page);await page.evaluate(() => {
    const base=(window.__baseTrain=window.__baseTrain||window.__fixtureSnapshot.activities.find(row=>row.id==='train-live-1')),now=Date.now(),at=s=>new Date(now+s*1000).toISOString();
    const path=[[52.04,-0.76],[52.055,-0.742],[52.08,-0.70]],ends=[...path[0],...path[2]];
    const leg={...base,lat:52.04,lon:-0.76,delay_minutes:0,estimate_path:path,estimate_started_at:at(-60),estimate_due_at:at(240),rail_event_type:'Departure',position_label:'Confirmed report at A'};
    window.__fixtureSnapshot={...window.__fixtureSnapshot,activities:[
      {...leg,id:'lit',name:'1A01',estimate_cap:[...ends,.6,now+170000,.2]},
      {...leg,id:'same-stretch',name:'1A02',delay_minutes:9},
      {...leg,id:'by-timetable',name:'1A03',position_label:'Timetable estimate from a live Network Rail activation; awaiting the first confirmed movement',estimate_path:[...path].reverse()},
      {...leg,id:'in-platform',name:'1A04',lat:52.05,lon:-0.70,estimate_path:null,estimate_started_at:null,estimate_due_at:null},
    ]};
    window.__fixtureSocket.onmessage({data:JSON.stringify(window.__fixtureSnapshot)});
  });};
  await sendTrains();
  const map=page.locator('#map');
  await expect(map).toHaveAttribute('data-train-sections','3');   // not the one standing in a platform
  const icons=()=>page.evaluate(()=>[...document.querySelectorAll('.marker-wrap-train')].map(el=>{const b=el.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2];}));
  await expect.poll(async()=>(await icons()).length).toBe(4);
  // Sampled for two seconds: always on the move by a little, never by a hop.
  const before=await icons(),steps=[];
  for(let i=0,last=before;i<10;i+=1){await page.waitForTimeout(200);const here=await icons();steps.push(...here.map((p,k)=>Math.hypot(p[0]-last[k][0],p[1]-last[k][1])));last=here;}
  expect(Math.max(...steps)).toBeLessThan(12);
  // The lit track itself can be tapped, as can the icon.
  const lit=await page.evaluate(()=>{
    const c=document.querySelectorAll('.leaflet-trainSection-pane canvas'),canvas=c[c.length-1],box=canvas.getBoundingClientRect(),mapBox=document.querySelector('#map').getBoundingClientRect();
    const data=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data,scale=canvas.width/box.width,icons=[...document.querySelectorAll('.marker-wrap-train')].map(el=>el.getBoundingClientRect());
    for(let y=140;y<mapBox.height-140;y+=2)for(let x=60;x<mapBox.width-140;x+=2){
      const px=mapBox.x+x,py=mapBox.y+y,i=(Math.round((py-box.y)*scale)*canvas.width+Math.round((px-box.x)*scale))*4;
      if(data[i+3]>250&&document.elementFromPoint(px,py)?.closest('#map')&&!icons.some(b=>px>b.x-8&&px<b.right+8&&py>b.y-8&&py<b.bottom+8))return [px,py];
    }
    return null;
  });
  expect(lit).not.toBeNull();
  await page.mouse.click(lit[0],lit[1]);
  await expect(page.locator('#detail-title')).toHaveText('London Euston → Manchester Piccadilly');
  await page.locator('#detail-close').click();
  // Opening it moved the map, and the fixture answered with its own trains.
  await page.goto('/?lat=52.06&lon=-0.73&zoom=13');
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  if(await page.locator('[data-layer-chip="train"]').getAttribute('aria-pressed')!=='true')await page.locator('[data-layer-chip="train"]').click();
  await sendTrains();
  await expect(map).toHaveAttribute('data-train-sections','3');
  // Off: moving dots again, and it is remembered.
  const chip=page.locator('[data-sub-action="track-sections"]');
  await expect(chip).toHaveAttribute('aria-pressed','true');
  await chip.click();
  await expect(chip).toHaveAttribute('aria-pressed','false');
  await expect(map).toHaveAttribute('data-train-sections','0');
  expect(await page.evaluate(()=>localStorage.getItem('radar.trainSections'))).toBe('off');
  await chip.click();
  await expect(map).toHaveAttribute('data-train-sections','3');
  // Zoomed out the icons would cover the sections: dots.
  await page.goto('/?lat=52.06&lon=-0.73&zoom=11');
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  if(await page.locator('[data-layer-chip="train"]').getAttribute('aria-pressed')!=='true')await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('.marker-wrap-train').first()).toBeAttached();
  await expect(map).not.toHaveAttribute('data-train-sections',/[1-9]/);
});

test('a 2,500-object streamed view refreshes incrementally', async ({ page }) => {
  await page.locator('[data-layer-toggle="bus"]').click();
  // Let the fixture's viewport response settle before injecting the synthetic
  // performance snapshot, otherwise its zero-delay response can legitimately
  // arrive afterwards and overwrite the test payload.
  await expect(page.locator('#map')).toHaveAttribute('data-activity-count','1');
  await page.evaluate(() => {
    const template = window.__fixtureSnapshot.activities.find(row => row.id === 'bus-live-7');
    const next = structuredClone(window.__fixtureSnapshot);
    next.activities = Array.from({length:2500}, (_,index) => ({
      ...template,
      id:`perf-bus-${index}`,
      name:`Performance bus ${index}`,
      lat:51.5+(index%50)*0.006,
      lon:-1.5+Math.floor(index/50)*0.006,
    }));
    window.__largeFixtureSnapshot = next;
    window.__fixtureSocket.onmessage({data:JSON.stringify(next)});
  });
  await expect(page.locator('#map')).toHaveAttribute('data-activity-count','2500',{timeout:10000});
  const before = await page.evaluate(() => ({
    applied:window.__radarDiagnostics.appliedSnapshots,
    moves:window.__leafletStats.markerMoves,
    icons:window.__leafletStats.markerIconUpdates,
    tooltips:window.__leafletStats.markerTooltipUpdates,
    clusters:window.__leafletStats.clusterRefreshes,
  }));
  await page.evaluate(() => window.__fixtureSocket.onmessage({data:JSON.stringify(window.__largeFixtureSnapshot)}));
  await expect.poll(() => page.evaluate(() => window.__radarDiagnostics.appliedSnapshots)).toBe(before.applied+1);
  const after = await page.evaluate(() => ({
    moves:window.__leafletStats.markerMoves,
    icons:window.__leafletStats.markerIconUpdates,
    tooltips:window.__leafletStats.markerTooltipUpdates,
    clusters:window.__leafletStats.clusterRefreshes,
    renderMs:window.__radarDiagnostics.lastRenderMs,
  }));
  expect(after).toMatchObject({moves:before.moves,icons:before.icons,tooltips:before.tooltips,clusters:before.clusters});
  expect(after.renderMs).toBeLessThan(500);
});

test('Useful map layers can independently turn trains and buses off and on', async ({ page }) => {
  await expect(page.locator('.marker-bubble')).toHaveCount(0);
  await expect(page.locator('[data-layer-toggle="train"]')).toHaveAttribute('aria-pressed', 'false');
  await page.locator('[data-layer-toggle="train"]').click();
  await expect(page.locator('[data-layer-toggle="train"]')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('#map')).toHaveAttribute('data-map-context','rail');
  await expect(page.locator('.marker-bubble.marker-train')).toHaveCount(2);
  await expect(page.locator('.marker-bubble.marker-bus')).toHaveCount(0);
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('.marker-bubble.marker-bus')).toHaveCount(1);
  await page.locator('[data-layer-toggle="train"]').click();
  await expect(page.locator('.marker-bubble.marker-train')).toHaveCount(0);
  await expect(page.locator('#map')).toHaveAttribute('data-map-context','bus');   // buses alone: the street map
  const viewport = await page.evaluate(() => window.__fixtureSocketMessages.filter(row => row.action === 'viewport').at(-1));
  expect(viewport.types).toEqual(['bus']);
});

test('the operator filter (raw feed codes) is not offered and Clear all resets layers', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await expect(page.locator('.aerial-aircraft')).toHaveCount(3);
  await page.locator('.useful-details summary').click();
  await expect(page.locator('#operator-filter')).toBeHidden();
  await page.locator('#clear-map').click();
  await expect(page.locator('[data-layer-toggle="aircraft"]')).toHaveAttribute('aria-pressed','false');
  await expect(page.locator('.aerial-aircraft')).toHaveCount(0);
});

test('duplicate controls are removed and Clear map turns every overlay off', async ({ page }) => {
  await expect(page.locator('#bus-heat')).toHaveCount(0);
  await expect(page.locator('#weather-radar')).toHaveCount(0);
  await expect(page.locator('#traffic-mode')).toHaveCount(0);
  await expect(page.locator('#open-plus-lab')).toHaveCount(0);
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.useful-details summary').click();
  await page.locator('#place-mode').selectOption('all');
  await expect(page.locator('.marker-bubble')).toHaveCount(2);
  await expect(page.locator('.place-marker')).toHaveCount(2);
  await page.locator('#clear-map').click();
  await expect(page.locator('.marker-bubble')).toHaveCount(0);
  await expect(page.locator('.place-marker')).toHaveCount(0);
  await expect(page.locator('#place-mode')).toHaveValue('off');
});

test('weak extras are gone from the panels', async ({ page }) => {
  await page.locator('.workspace-tab[data-workspace="settings"]').click();
  await expect(page.locator('#heat-mode')).toBeHidden();
  await expect(page.locator('[data-layer-toggle="roadfeature"]')).toBeHidden();
  await expect(page.locator('[data-workspace-panel="settings"]')).not.toContainText('Advanced access');
  await page.locator('.workspace-tab[data-workspace="live"]').click();
  await expect(page.locator('#add-watch-zone')).toBeHidden();
  await expect(page.locator('.passing-next-card')).toBeHidden();
  await expect(page.locator('.commute-alert-card')).toBeHidden();
  await expect(page.locator('#saved-places-count')).toBeHidden();
  await page.locator('.workspace-tab[data-workspace="useful"]').click();
  await expect(page.locator('#near-centre')).toBeHidden();
  await expect(page.locator('#nearby-summary')).toBeHidden();
  await expect(page.locator('.layer-switch-grid')).not.toContainText(/[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u);
});

test('removed CARTO dark mode falls back to the standard map', async ({ page }) => {
  const cartoRequests = [];
  page.on('request', request => {
    if (request.url().includes('cartocdn.com')) cartoRequests.push(request.url());
  });
  await page.evaluate(() => localStorage.setItem('ukRadarMapMode', 'dark'));
  await page.reload();
  await expect(page.locator('#map')).toHaveAttribute('data-map-mode', 'standard');
  await expect(page.locator('.map-mode[data-map-mode="dark"]')).toHaveCount(0);
  expect(cartoRequests).toEqual([]);
});

test('Useful and Cool workspaces alter visible layers and render Cool badges', async ({ page }) => {
  await expect(page.locator('.marker-bubble')).toHaveCount(0);
  await page.getByRole('button', { name: /Discover/ }).click();
  await expect(page.locator('body')).toHaveAttribute('data-experience', 'cool');
  await expect(page.locator('.cool-map-marker')).toHaveCount(2);
  // Discoveries share the aircraft layer: each shown on its own, never grouped behind a number.
  await expect(page.locator('.cool-marker-wrap').first()).toHaveAttribute('data-clustered','false');
  await expect(page.locator('#cool-summary .discover-row').filter({ hasText: 'Steam locomotive' }).first()).toBeVisible();
  // Cool markers come from the national Cool feed, not only the current
  // viewport snapshot, so zooming out cannot silently discard a category.
  await expect(page.locator('.aerial-map-marker')).toHaveCount(3);
  await expect(page.locator('.aerial-marker-wrap').first()).toHaveAttribute('data-clustered', 'false');
  await expect(page.locator('#ranking-title')).toHaveText(/Cool stuff now • UK/);
  await expect(page.locator('#ranking')).toContainText('RAF AWACS SENTINEL01');
  await expect(page.locator('#ranking')).toContainText('RNLI RESCUE CONTEXT');
  await expect(page.locator('.ticker-items')).toContainText('RNLI RESCUE CONTEXT');
  await expect(page.locator('#cool-summary')).not.toContainText('matched live');
  await expect(page.locator('#cool-summary .cool-find-row')).toHaveCount(4);
  await expect(page.locator('#cool-summary .discover-row')).toHaveCount(5);
  await page.locator('.cool-filter[data-type="cool-rescue"]').click();
  await expect(page.locator('#ranking')).toContainText('RNLI RESCUE CONTEXT');
  await expect(page.locator('#cool-summary')).not.toContainText('LIVE INCIDENT');
});

test('clicking an active Cool category turns Cool map markers off', async ({ page }) => {
  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.cool-filter[data-type="cool"]').click();
  await expect(page.locator('#cool-map-switch')).toContainText('Map off');
  await expect(page.locator('.cool-map-marker')).toHaveCount(0);
});

test('Cool rail offers only source-supported subfilters and Best Spot focuses the selected live movement', async ({ page }) => {
  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.cool-filter[data-type="cool-rail"]').click();
  await expect(page.locator('#cool-rail-subfilters')).toBeVisible();
  await expect(page.locator('[data-cool-rail-subtype="steam"]')).toHaveCount(0);
  await expect(page.locator('[data-cool-rail-subtype="special"]')).toHaveText('Special passenger');
  await expect(page.locator('.cool-map-marker')).toHaveCount(1);
  await expect(page.locator('.cool-map-marker')).toContainText('STEAM');
  await page.locator('.cool-filter[data-type="cool"]').click();
  await page.locator('[data-cool-top]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-map-zoom', '11');
  await expect(page.locator('#detail-title')).toContainText('RAF TYPHOON');
});

test('Cool map can be switched completely off', async ({ page }) => {
  await page.getByRole('button', { name: /Discover/ }).click();
  await expect(page.locator('.cool-map-marker')).toHaveCount(2);
  await expect(page.locator('.aerial-map-marker')).toHaveCount(3);
  await page.locator('.cool-map-switch[data-type="cool-off"]').click();
  await expect(page.locator('.cool-map-marker')).toHaveCount(0);
  await expect(page.locator('.aerial-map-marker')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.__fixtureSocketMessages.at(-1)?.types)).toEqual([]);
});

test('a special train is drawn, never photographed', async ({ page }) => {
  let mediaCalls = 0;
  page.on('request', request => {
    if (decodeURIComponent(new URL(request.url()).pathname).includes('/api/activity/steam-live-1/media')) mediaCalls += 1;
  });
  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.cool-filter[data-type="cool-rail"]').click();
  await page.locator('[data-cool-rail-subtype="special"]').click();
  await page.locator('.cool-map-marker').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toContainText('Flying Scotsman Railtour');
  await page.waitForTimeout(800);
  await expect(page.locator('#detail-photo img')).toHaveCount(0);
  expect(mediaCalls).toBe(0);
});

test('Discover renders its live view and private Field Guide without an extra location request', async ({ page }) => {
  await page.locator('[data-workspace="cool"]').click();
  await expect(page.locator('[data-cool-view-panel="now"]')).toHaveClass(/active/);
  await expect(page.locator('#discovery-now-status')).toContainText('0/3');

  await expect(page.locator('[data-cool-view="missions"]')).toHaveCount(0);

  await page.locator('[data-cool-view="guide"]').click();
  await expect(page.locator('[data-cool-view-panel="guide"]')).toHaveClass(/active/);
  await expect(page.locator('#field-guide-progress')).toContainText('0 of 3 discovered');
  await expect(page.locator('#field-guide-grid .field-guide-card')).toHaveCount(3);
  await expect(page.locator('#field-guide-grid')).toContainText('Steam Train');
  await expect(page.locator('#field-guide-grid .field-guide-card.locked')).toHaveCount(3);
  expect(await page.evaluate(() => window.__geolocationRequests)).toBe(1);
});

test('a live steam discovery enters the private Field Guide and survives reload', async ({ page }) => {
  let claimCalls = 0;
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/discoveries/claim') claimCalls += 1;
  });

  await page.locator('[data-workspace="cool"]').click();
  await page.locator('.cool-filter[data-type="cool-rail"]').click();
  await page.locator('[data-cool-rail-subtype="special"]').click();
  await page.locator('.cool-map-marker').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toContainText('Flying Scotsman Railtour');
  await expect(page.locator('#detail-discovery')).toHaveClass(/hidden/);
  await page.locator('#save-discovery').click();
  await expect(page.locator('#save-discovery')).toHaveText('Field Guide ✓');
  expect(claimCalls).toBe(1);

  await page.locator('[data-cool-view="guide"]').click();
  const steamCard = page.locator('#field-guide-grid .field-guide-card').filter({ hasText:'Steam Train' });
  await expect(steamCard).toHaveClass(/discovered/);
  await expect(steamCard).toContainText('FOUND');
  await expect(steamCard).toContainText('Northern England and Wales');
  await expect(page.locator('#field-guide-progress')).toContainText('1 of 3 discovered');
  await expect(page.locator('#field-guide-nav-count')).toHaveText('1 found');

  const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('ukRadarDiscoveryCollectionV1')));
  expect(stored).toHaveLength(1);
  expect(stored[0]).toMatchObject({ id:'rail:steam', activity_id:'steam-live-1', broad_region:'Northern England and Wales' });
  expect(stored[0]).not.toHaveProperty('lat');
  expect(stored[0]).not.toHaveProperty('lon');
  expect(await page.evaluate(() => window.__geolocationRequests)).toBe(1);

  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.locator('[data-workspace="cool"]').click();
  await page.locator('[data-cool-view="guide"]').click();
  await expect(page.locator('#field-guide-grid .field-guide-card').filter({ hasText:'Steam Train' })).toHaveClass(/discovered/);
  await expect(page.locator('#field-guide-progress')).toContainText('1 of 3 discovered');
  expect(await page.evaluate(() => Number(sessionStorage.getItem('__radarTestGeolocationRequests') || 0))).toBe(2);
});

test('a rejected discovery claim cannot unlock the Field Guide', async ({ page }) => {
  let rejectedClaims = 0;
  await page.route('**/api/discoveries/claim', route => {
    rejectedClaims += 1;
    return route.fulfill({
      status: 422,
      json: { detail:{ code:'activity_not_live', message:'This live activity could not be verified, so nothing was saved.' } },
    });
  });

  await page.locator('[data-workspace="cool"]').click();
  await page.locator('.cool-filter[data-type="cool-rail"]').click();
  await page.locator('[data-cool-rail-subtype="special"]').click();
  await page.locator('.cool-map-marker').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await page.locator('#save-discovery').click();

  await expect(page.locator('#watch-toast')).toContainText('nothing was saved');
  await expect(page.locator('#save-discovery')).toBeEnabled();
  await expect(page.locator('#save-discovery')).toHaveText('Save to Field Guide');
  expect(rejectedClaims).toBe(1);
  expect(await page.evaluate(() => localStorage.getItem('ukRadarDiscoveryCollectionV1'))).toBeNull();

  await page.locator('[data-cool-view="guide"]').click();
  await expect(page.locator('#field-guide-progress')).toContainText('0 of 3 discovered');
  await expect(page.locator('#field-guide-grid .field-guide-card.discovered')).toHaveCount(0);
});

test('an earlier Field Guide find stays unlocked without weekly mission revalidation', async ({ page }) => {
  await page.evaluate(record => {
    localStorage.setItem('ukRadarDiscoveryCollectionV1', JSON.stringify([record]));
  }, {
    id:'rail:steam', key:'rail:steam', activity_id:'old-steam-live', category:'rail', subtype:'steam', title:'Steam Train',
    explanation:'Steam locomotive.', icon:'♨', confidence:'high', freshness:'live', observed_at:'2026-09-28T10:00:00Z',
    discovered_at:'2026-09-28T10:01:00Z', first_discovered_at:'2026-09-28T10:01:00Z', broad_region:'Northern England and Wales',
    source:'Network Rail TRUST', identity_level:'type', identity_note:'The movement type was classified.', weeks:['2026-W40'],
  });
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });

  let claimCalls = 0;
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/discoveries/claim') claimCalls += 1;
  });
  await page.locator('[data-workspace="cool"]').click();
  await page.locator('[data-cool-view="guide"]').click();
  const steamCard = page.locator('#field-guide-grid .field-guide-card').filter({ hasText:'Steam Train' });
  await expect(steamCard).toHaveClass(/discovered/);
  await expect(steamCard).toContainText('FOUND');
  await expect(page.locator('#field-guide-progress')).toContainText('1 of 3 discovered');

  await page.locator('[data-cool-view="now"]').click();
  await page.locator('.cool-filter[data-type="cool-rail"]').click();
  await page.locator('[data-cool-rail-subtype="special"]').click();
  await page.locator('.cool-map-marker').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#save-discovery')).toHaveText('Field Guide ✓');
  await page.locator('#save-discovery').click();
  expect(claimCalls).toBe(0);

  await page.locator('[data-cool-view="guide"]').click();
  await expect(page.locator('#field-guide-grid .field-guide-card.discovered')).toHaveCount(1);
  await expect(page.locator('#field-guide-progress')).toContainText('1 of 3 discovered');
  const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('ukRadarDiscoveryCollectionV1')));
  expect(stored).toHaveLength(1);
  expect(stored[0].weeks).toEqual(['2026-W40']);
  expect(stored[0].first_discovered_at).toBe('2026-09-28T10:01:00Z');
});

test('Live cameras appear on the map and open their current provider media', async ({ page }) => {
  // Next to Live traffic in the Map tools, not tucked away in More.
  await expect(page.locator('[data-workspace-panel="settings"] #live-webcams')).toHaveCount(0);
  await page.locator('.workspace-tab[data-workspace="useful"]').click();
  await page.locator('#live-webcams').click();
  await expect(page.locator('#live-webcams')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.camera-map-marker')).toHaveCount(1);
  await page.locator('.camera-map-marker').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toContainText('M1 Junction 14 Camera');
  await expect(page.locator('#detail-photo img')).toHaveAttribute('src', 'https://jamcams.tfl.gov.uk/fixture.jpg');
});

test('road incidents show the closest verified camera', async ({ page }) => {
  await page.locator('[data-layer-toggle="road"]').click();
  await page.locator('.marker-bubble.marker-incident').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toContainText('M1 collision');
  await expect(page.locator('#detail-photo')).toContainText('Nearest live camera');
  await expect(page.locator('#detail-photo')).toContainText('1.2 km');
});

test('live detail can track a moving object across snapshots', async ({ page }) => {
  await page.locator('[data-layer-toggle="bus"]').click();
  await page.locator('.marker-bubble.marker-bus').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await page.locator('#track-activity').click();
  await expect(page.locator('#track-activity')).toHaveAttribute('aria-pressed', 'true');
  const before = await page.evaluate(() => window.__radarDiagnostics.appliedSnapshots);
  await page.evaluate(() => {
    for (const [lat,lon] of [[52.21,-0.49],[52.23,-0.47],[52.25,-0.45]]) {
      const next = structuredClone(window.__fixtureSnapshot);
      const bus = next.activities.find(row => row.id === 'bus-live-7');
      bus.lat = lat; bus.lon = lon; bus.last_updated = '2026-10-05T10:02:00Z';
      window.__fixtureSocket.onmessage({ data: JSON.stringify(next) });
    }
  });
  await expect(page.locator('#map')).toHaveAttribute('data-map-center', '52.25,-0.45');
  await expect.poll(() => page.evaluate(() => window.__radarDiagnostics.appliedSnapshots)).toBe(before + 1);
  await expect(page.locator('#track-activity')).toContainText('Stop following');
});

test('aircraft media is not restarted on every live snapshot', async ({ page }) => {
  let mediaCalls = 0;
  page.on('request', request => { if (request.url().includes('/api/activity/aircraft-live-1/media')) mediaCalls += 1; });
  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.aerial-map-marker.aerial-aircraft').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-panel')).toContainText('Eurofighter Typhoon');
  // No generic type or Wikimedia fallback appears when the exact airframe has no photo.
  await expect(page.locator('#detail-photo img')).toHaveCount(0);
  await page.evaluate(() => window.__fixtureSocket.onmessage({ data: JSON.stringify(window.__fixtureSnapshot) }));
  await page.waitForTimeout(50);
  expect(mediaCalls).toBe(1);
});

test('known military helicopters do not show a generic photo when exact lookup is unavailable', async ({ page }) => {
  await page.route('**/api/activity/aircraft-live-2/media', route => route.fulfill({ json:{ ok:false, reason:'no_match' } }));
  await page.locator('[data-layer-toggle="aircraft"]').click();
  const marker=page.locator('.aircraft-shape-chinook').first();
  await expect(marker).toBeVisible();
  await expect(marker.locator('.rotorcraft-silhouette .map-chinook-svg')).toHaveCount(1);
  await expect(marker.locator('.map-chinook-svg .ac-rotor')).toHaveCount(1);
  await expect(marker.locator('.map-chinook-svg .ac-body')).toHaveCount(1);
  await marker.evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-photo img')).toHaveCount(0);
  await expect(page.locator('#detail-insight')).toBeVisible();
  await expect(page.locator('#detail-insight')).toContainText('military heavy-lift helicopter');
});

test('aircraft markers distinguish airliners and propeller aircraft with the type below', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await page.evaluate(() => {
    const next=structuredClone(window.__fixtureSnapshot);
    const aircraft=next.activities.find(row=>row.id==='aircraft-live-1');
    Object.assign(aircraft,{name:'RYR1YY',vehicle_ref:'EI-TEST',aircraft_model:'Boeing 737-8200',aircraft_type_code:'B38M'});
    window.__fixtureSocket.onmessage({data:JSON.stringify(next)});
  });
  const airliner=page.locator('.aircraft-shape-airliner').filter({ hasText:'737-8200' }).first();
  await expect(airliner).toBeVisible();
  await expect(airliner.locator('.map-airliner-svg')).toHaveCount(1);
  await page.evaluate(() => {
    const next=structuredClone(window.__fixtureSnapshot);
    const aircraft=next.activities.find(row=>row.id==='aircraft-live-1');
    Object.assign(aircraft,{name:'G-TALR',vehicle_ref:'G-TALR',aircraft_model:'Cessna 152',aircraft_type_code:'C152'});
    window.__fixtureSocket.onmessage({data:JSON.stringify(next)});
  });
  const propeller=page.locator('.aircraft-shape-propeller').filter({hasText:'CESSNA 152'}).first();
  await expect(propeller).toBeVisible();
  await expect(propeller.locator('.map-propeller-svg')).toHaveCount(1);
  await expect(propeller.locator('.ac-rotor')).toHaveCount(1);
  await expect(propeller.locator('.motion-speed')).toHaveCount(0);
});

test('temporary map config failure retries without installing broken fallback tiles', async ({ page }) => {
  // An older cached page without the settings built in has to fetch them.
  const page_html = require('fs').readFileSync(require('path').join(__dirname, '..', 'app', 'static', 'index.html'), 'utf8')
    .replace(/data-map-config="[^"]*"/, 'data-map-config=""');
  await page.route(url => new URL(url).pathname === '/', route => route.fulfill({ contentType: 'text/html', body: page_html }));
  let configRequests=0;
  let fallbackTileRequests=0;
  await page.route('**/api/map/tile/**', async route => {
    fallbackTileRequests+=1;
    await route.fulfill({status:500,body:''});
  });
  await page.route('**/api/map/config', async route => {
    configRequests+=1;
    if(configRequests===1)return route.fulfill({status:502,contentType:'text/plain',body:'deploy restarting'});
    return route.fulfill({json:{
      provider:'Mapbox',configured:true,
      tile_url:'https://fixture-map.test/{z}/{x}/{y}.png',
      rail_tile_url:null,tile_size:512,zoom_offset:-1,max_zoom:20,
      attribution:'Fixture map',live_object_renderer:false,
    }});
  });
  await page.reload();
  await expect(page.locator('#map')).toHaveAttribute('data-map-provider','mapbox',{timeout:5000});
  expect(configRequests).toBeGreaterThanOrEqual(2);
  expect(fallbackTileRequests).toBe(0);
});

// The page with the live train layer allowed, and that layer's module as given.
async function openWithLiveLayer(page, module, delay=0) {
  await page.route(url=>url.hostname==='radar.test'&&url.pathname==='/', async route => {
    const config=JSON.stringify({provider:'Mapbox',configured:false,tile_url:null,tile_size:512,zoom_offset:-1,max_zoom:20,attribution:'Fixture map',live_object_renderer:true});
    const html=require('fs').readFileSync(require('path').join(__dirname,'..','app/static/index.html'),'utf8');
    return route.fulfill({contentType:'text/html',body:html.replace('{{MAP_BROWSER_CONFIG}}',config.replace(/"/g,'&quot;'))});
  });
  await page.route('**/static/renderer-loader.js*', route => route.fulfill({contentType:'text/javascript',
    body:`window.__loads=0;window.UKActivityLoadLiveRenderer=()=>{window.__loads+=1;return new Promise(done=>setTimeout(()=>done(${module}),${delay}));};`}));
  await page.goto('/');
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout: 5000 });
  await page.locator('[data-layer-toggle="train"]').click();
}

test('a device that cannot run the live train layer shows markers, and is asked only once', async ({ page }) => {
  await openWithLiveLayer(page,'{LiveObjectRenderer:class{constructor(){throw new Error("no WebGL");}}}');
  await expect(page.locator('.marker-wrap-train').first()).toBeAttached();
  await expect(page.locator('#map')).toHaveAttribute('data-live-renderer','leaflet-fallback');
  for(let i=0;i<4;i+=1){
    await page.evaluate(()=>window.__fixtureSocket.onmessage({data:JSON.stringify(window.__fixtureSnapshot)}));
    await page.waitForTimeout(60);
  }
  expect(await page.evaluate(()=>window.__loads)).toBe(1);   // it was once per live update
});

test('trains wait for the live layer rather than being drawn twice, but not for ever', async ({ page }) => {
  // Loads in 0.6 s: no train marker is ever made.
  const ready='{LiveObjectRenderer:class{constructor(o){this.o=o;setTimeout(()=>{this.ready=true;o.onReady();},0);}setActivities(rows){window.__given=rows.length;}featureAt(){return null;}}}';
  await page.addInitScript(()=>{window.__trainMarkers=0;new MutationObserver(()=>{window.__trainMarkers=Math.max(window.__trainMarkers,document.querySelectorAll('.marker-wrap-train').length);}).observe(document,{childList:true,subtree:true});});
  await openWithLiveLayer(page,ready,600);
  await expect(page.locator('#map')).toHaveAttribute('data-live-renderer','maplibre');
  await expect.poll(()=>page.evaluate(()=>window.__given)).toBeGreaterThan(0);
  await page.waitForTimeout(200);
  expect(await page.evaluate(()=>window.__trainMarkers)).toBe(0);
  // Still loading after 2.5 s (a slow connection): markers stand in until it comes.
  await openWithLiveLayer(page,ready,4500);
  await expect(page.locator('.marker-wrap-train').first()).toBeAttached({timeout:3800});
  await expect(page.locator('.marker-wrap-train')).toHaveCount(0,{timeout:4000});
});

test('trains stay visible with Reduce Motion on', async ({ page }) => {
  // The live layer was hidden for these visitors while their markers were
  // still taken away: every train was missing (31 Dec).
  await page.emulateMedia({ reducedMotion:'reduce' });
  await expect(page.locator('#live-object-map')).toHaveCount(1);
  expect(await page.locator('#live-object-map').evaluate(el=>getComputedStyle(el).display)).not.toBe('none');
});

test('FlyItaly telemetry becomes a live aircraft story on desktop and mobile', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await page.evaluate(() => {
    const next=structuredClone(window.__fixtureSnapshot);
    const aircraft=next.activities.find(row=>row.id==='aircraft-live-1');
    Object.assign(aircraft,{
      origin:'STN',destination:'DUB',aircraft_category:'Large aircraft',squawk:'7700',
      emergency:'General emergency alert',vertical_rate_fpm:1472,indicated_airspeed_kt:238,
      true_airspeed_kt:260,mach:0.42,heading:98.2,selected_altitude_ft:18000,
      selected_heading:102,navigation_modes:['autopilot','vnav','tcas'],
      wind_direction:230,wind_speed_kt:54,outside_air_temp_c:-12,roll_deg:-8.5,
      aircraft_route_count:12,aircraft_route_last_day:'2026-11-17',
      position_source:'ADS-B',aircraft_flags:['Military','Notable'],source:'FlyItalyADSB',
    });
    window.__fixtureSocket.onmessage({data:JSON.stringify(next)});
  });
  await page.locator('.aerial-map-marker.aerial-aircraft').first().evaluate(el => el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await expect(page.locator('#detail-fields [data-field="Alert"]')).toContainText('General emergency alert');
  await expect(page.locator('#detail-fields [data-field="Vertical rate"]')).toContainText('Climbing 1,472 ft/min');
  await expect(page.locator('.aircraft-live-card')).toContainText('LIVE AIRCRAFT STORY');
  await expect(page.locator('.aircraft-live-card')).toContainText('This Eurofighter Typhoon is climbing at 1,472 feet per minute');
  await expect(page.locator('.aircraft-live-card')).toContainText('Receivers most often saw this callsign flying STN to DUB — 12 times recently');
  await expect(page.locator('.aircraft-live-card')).toContainText('Autopilot, VNAV, TCAS are active');
  await expect(page.locator('.aircraft-live-card')).toContainText('wind from south-west at 54 knots');
  await expect(page.locator('.aircraft-live-card')).toContainText('banking left by 8°');
  await expect(page.locator('.aircraft-live-card')).toContainText('General emergency alert');
  await page.setViewportSize({width:375,height:812});
  await expect(page.locator('.aircraft-live-card')).toBeVisible();
  const storyBounds=await page.locator('.aircraft-live-card').boundingBox();
  expect(storyBounds.x).toBeGreaterThanOrEqual(0);
  expect(storyBounds.x+storyBounds.width).toBeLessThanOrEqual(375);
  await expect(page.locator('#detail-fields [data-field="Squawk"]')).toBeHidden();
  await page.locator('#detail-tech-toggle').click();
  await expect(page.locator('#detail-fields [data-field="Squawk"]')).toContainText('7700');
  await expect(page.locator('#detail-fields [data-field="Aircraft category"]')).toContainText('Large aircraft');
  await expect(page.locator('#detail-fields [data-field="Selected altitude"]')).toContainText('18,000 ft');
  await expect(page.locator('#detail-fields [data-field="Aircraft flags"]')).toContainText('Military • Notable');
});

test('Westland Lynx aircraft use a helicopter silhouette and identity', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  // Wait for the initial snapshot render before injecting the replacement.
  // On a busy full-suite worker the startup snapshot can otherwise arrive
  // after this test's synthetic WebSocket message and overwrite it.
  await expect(page.locator('.aircraft-shape-fastjet').first()).toBeVisible();
  await page.evaluate(() => {
    const next=structuredClone(window.__fixtureSnapshot);
    const aircraft=next.activities.find(row=>row.id==='aircraft-live-1');
    Object.assign(aircraft,{name:'ARMYLYNX',vehicle_ref:'XZ179',aircraft_model:'Westland Lynx AH.7',aircraft_type_code:'LYNX'});
    window.__fixtureSocket.onmessage({data:JSON.stringify(next)});
  });
  const lynx=page.locator('.aircraft-shape-helicopter').filter({hasText:'LYNX'}).first();
  await expect(lynx).toBeVisible();
  await expect(lynx.locator('.map-helicopter-svg')).toHaveCount(1);
  await expect(lynx.locator('.ac-rotor')).toHaveCount(1);
});

test('selected aircraft draws its trail on the map and shows compact facts', async ({ page }) => {
  await page.goto('/');
  await page.locator('[data-workspace="cool"]').click();
  await page.locator('.aerial-map-marker.aerial-aircraft').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-trail')).toHaveClass(/hidden/);
  await page.evaluate(() => {
    const moved={
      ...window.__fixtureSnapshot,
      activities:window.__fixtureSnapshot.activities.map(row=>row.id==='aircraft-live-1'?{...row,lat:Number(row.lat)+0.18,lon:Number(row.lon)+0.12,last_updated:'2026-10-05T10:01:00Z'}:row),
    };
    window.__fixtureSocket.onmessage({data:JSON.stringify(moved)});
  });
  // The trail is drawn on the map; there is no explanatory text box.
  await expect(page.locator('#detail-trail')).toHaveClass(/hidden/);
  await expect(page.locator('#detail-fields [data-field="Altitude"]')).toBeVisible();
  await expect(page.locator('#detail-fields [data-field="ICAO type code"]')).toBeHidden();
  // At most two short rows of chips, whatever the font (the old boxes were ~200 px).
  expect((await page.locator('#detail-fields').boundingBox()).height).toBeLessThan(90);
  await expect(page.locator('#map')).toHaveAttribute('data-selected-trail-points','2');
});

test('What’s above me loads nearby aircraft and can be turned off', async ({ page }) => {
  await page.goto('/');
  let nearbyRequests=0;
  const nearbyRadii=[];
  page.on('request',request=>{const url=new URL(request.url());if(url.pathname==='/api/aircraft/nearby'){nearbyRequests+=1;nearbyRadii.push(url.searchParams.get('radius_miles'));}});
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  await page.locator('[data-job="planes"]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-map-center','54.11,-2.45');
  await expect(page.locator('[data-layer-toggle="aircraft"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('[data-sub-action="planes"]')).toHaveAttribute('aria-pressed','true');
  // One tap answers the question: a list of the planes above you, nearest first.
  await expect(page.locator('#detail-title')).toHaveText(/Planes above you|Nearest planes/);
  await expect(page.locator('[data-job-plane]').first()).toBeVisible();
  await expect(page.locator('.aerial-map-marker').first()).toBeVisible();
  await expect.poll(()=>nearbyRequests,{timeout:15000}).toBeGreaterThan(1);
  expect(nearbyRadii.every(radius=>radius==='25')).toBeTruthy();
  await page.locator('#nearby-note .nearby-note-close').click();
  await expect(page.locator('[data-layer-toggle="aircraft"]')).toHaveAttribute('aria-pressed','false');
  await expect(page.locator('[data-sub-action="planes"]')).toHaveAttribute('aria-pressed','false');
});

test('the Planes above you panel shares UK sky right now', async ({ page, context }) => {
  await context.route('https://x.com/**', route => route.fulfill({ body:'ok' }));
  const post = '✈️ UK sky at 20:10: 131 aircraft up. Star: RCH244, a Boeing C-17 Globemaster III (airlift), over Northern Britain. #avgeek #MilAviation';
  await page.route('**/api/sky/league', route => route.fulfill({ json:{ post, clock:'20:10', up:131 } }));
  await page.goto('/');
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  const skyLoaded = page.waitForResponse(response => response.url().includes('/api/sky/league'));
  await page.locator('[data-job="planes"]').click();
  await expect(page.locator('#detail-title')).toHaveText(/Planes above you|Nearest planes/);
  await expect(page.locator('[data-board-share="sky"]')).toContainText('UK sky right now');
  await skyLoaded;
  const [xPost] = await Promise.all([page.waitForEvent('popup'), page.locator('[data-board-share="sky"] [data-league-x]').click()]);
  await xPost.waitForURL(/x\.com/);
  const url = new URL(xPost.url());
  expect(url.searchParams.get('text')).toBe(post);
  expect(url.searchParams.get('url')).toMatch(/\/sky-now\?at=\d{12}$/);
  await xPost.close();
  await page.locator('[data-board-share="sky"] [data-league-share]').click();
  await expect.poll(() => page.evaluate(() => window.__sharedPayload?.url || '')).toMatch(/\/sky-now\?at=\d{12}$/);
});

test('closing the Planes above you panel keeps its aircraft area on and can reopen it', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  await page.locator('[data-job="planes"]').click();
  await expect(page.locator('#detail-title')).toHaveText(/Planes above you|Nearest planes/);
  await expect(page.locator('#nearby-note')).toContainText('Aircraft within 25 miles of you');
  await page.locator('#detail-close').click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/is-empty/);
  await expect(page.locator('#nearby-note')).toBeVisible();
  await expect(page.locator('[data-layer-toggle="aircraft"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('[data-sub-action="planes"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('.aerial-map-marker').first()).toBeVisible();
  await page.locator('[data-sub-action="planes"]').click();
  await expect(page.locator('#detail-title')).toHaveText(/Planes above you|Nearest planes/);
});

test('What’s above me keeps retained aircraft visible when its point lookup fails', async ({ page }) => {
  await page.setViewportSize({width:375,height:812});
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.route('**/api/aircraft/nearby**', route => route.fulfill({
    contentType:'application/json',
    body:JSON.stringify({
      checked:1,
      radius_miles:50,
      degraded:true,
      source:'Retained UK aircraft feed',
      warning:'The live point lookup is retrying; showing the latest retained aircraft positions.',
      activities:[{
        kind:'vehicle',id:'aircraft:retained',type:'aircraft',name:'TEST01',
        lat:54.11,lon:-2.45,altitude_ft:12000,aircraft_model:'Airbus A320',
        source:'Retained UK aircraft feed',last_updated:'2026-10-05T10:00:58Z',
      }],
    }),
  }));
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  await page.locator('[data-job="planes"]').click();
  await expect(page.locator('#overhead-now small')).toContainText('retained aircraft');
  await expect(page.locator('#overhead-now small')).toContainText('retrying');
  await expect(page.locator('.aerial-map-marker').first()).toBeVisible();
  await expect(page.locator('#detail-title')).toHaveText(/Planes above you|Nearest planes/);
  await expect(page.locator('[data-job="planes"]')).not.toHaveAttribute('aria-busy','true');
  await page.setViewportSize({width:812,height:375});
  await expect(page.locator('.aerial-map-marker').first()).toBeVisible();
});

test('aircraft search landing links open their promised live map views', async ({ page }) => {
  await page.goto('/?view=helicopters');
  await expect(page).toHaveURL('http://radar.test/');
  await expect(page.locator('[data-layer-toggle="aircraft"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('.aircraft-shape-chinook').first()).toBeVisible();
  await expect(page.locator('.aircraft-shape-fastjet')).toHaveCount(0);

  await page.goto('/?view=military-aircraft');
  await expect(page).toHaveURL('http://radar.test/');
  await expect(page.locator('body')).toHaveAttribute('data-experience','cool');
  await expect(page.locator('.filter[data-type="cool-air"]')).toHaveClass(/active/);
  await expect(page.locator('.aerial-map-marker').first()).toBeVisible();
});

test('what-plane-is-above-me landing link starts the nearby-aircraft lookup', async ({ page }) => {
  await page.addInitScript(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{
    getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});},
    watchPosition(){return 1;},clearWatch(){},
  }}));
  await page.goto('/?view=aircraft-near-me');
  await expect(page).toHaveURL('http://radar.test/');
  await expect(page.locator('#overhead-now')).toHaveClass(/active/);
  await expect(page.locator('#map')).toHaveAttribute('data-map-center','54.11,-2.45');
  await expect(page.locator('[data-job-plane]').first()).toBeVisible();
});

test('Discover clears above-me radius and returns to the full UK feed', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  await page.locator('[data-job="planes"]').click();
  await expect(page.locator('#nearby-note')).not.toHaveClass(/hidden/);
  await page.getByRole('button',{name:/Discover/}).click();
  await expect(page.locator('#nearby-note')).toHaveClass(/hidden/);
  await expect(page.locator('#overhead-now')).not.toHaveClass(/active/);
  await expect(page.locator('#cool-summary')).toContainText('RAF AWACS SENTINEL01');
  await expect(page.locator('#cool-summary')).toContainText('RNLI RESCUE CONTEXT');
});

test('left workspace drawer collapses and reopens', async ({ page }) => {
  await page.locator('#workspace-collapse').click();
  await expect(page.locator('#workspace-shell')).toHaveClass(/collapsed/);
  await page.getByRole('button', { name: /Discover/ }).click();
  await expect(page.locator('#workspace-shell')).not.toHaveClass(/collapsed/);
  await expect(page.locator('[data-workspace-panel="cool"]')).toBeVisible();
});

test('Focus map hides both panels and Escape restores them', async ({ page }) => {
  await page.locator('#focus-map').click();
  await expect(page.locator('.v12-layout')).toHaveClass(/focus-mode/);
  await expect(page.locator('#focus-map')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('#focus-map')).toContainText('Show panels');
  await page.keyboard.press('Escape');
  await expect(page.locator('.v12-layout')).not.toHaveClass(/focus-mode/);
  await expect(page.locator('#focus-map')).toHaveAttribute('aria-pressed','false');
});

test('searching a location and clicking it moves the map there', async ({ page }) => {
  await page.locator('#search').fill('Leicester');
  await page.locator('#search-go').click();
  // The place itself is the first result.
  await expect(page.locator('#search-results .search-result').first()).toContainText('Leicester city centre');
  await page.getByRole('button',{name:/Leicester city centre/}).click();
  await expect(page.locator('#map')).toHaveAttribute('data-map-center','52.6369,-1.1398');
});

test('commercial aircraft use operator colours and an exact licensed photo', async ({ page }) => {
  await page.locator('#search').fill('Ryanair');
  await page.locator('#search-go').click();
  await page.getByRole('button',{name:/RYR1YY/}).click();
  await expect(page.locator('#detail-operator')).toContainText('AIRLINE');
  await expect(page.locator('#detail-operator')).toContainText('Ryanair');
  await expect(page.locator('#detail-operator')).toContainText('Boeing 737-8200');
  await expect(page.locator('#detail-subtitle')).toHaveText('London Stansted (STN) → Dublin (DUB)');
  await expect(page.locator('#detail-fields [data-field="Route"]')).toHaveCount(0);
  await expect(page.locator('#detail-photo img')).toHaveAttribute('src','https://t.plnspttrs.net/fixture-ryanair.jpg');
  await expect(page.locator('#detail-photo .image-truth')).toContainText('this aircraft registration');
  await expect(page.locator('#detail-photo')).toContainText('linked thumbnail');
  await expect(page.locator('#detail-photo')).toContainText('Fixture Aviation Photographer');
  await expect(page.locator('#detail-insight')).toBeHidden();
});

test('activity marker hover shows facts and click opens and closes detail', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  const marker = page.locator('.marker-bubble.marker-train').first();
  await marker.evaluate(el => el.closest('.leaflet-marker-icon').dispatchEvent(new MouseEvent('mouseenter')));
  await expect(page.locator('.activity-tooltip')).toContainText('London Express');
  await marker.evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-sidebar')).not.toHaveClass(/is-empty/);
  await expect(page.locator('#detail-title')).toContainText('London Express');
  await page.locator('#detail-close').click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/is-empty/);
});

test('train formation paints before a slow full route without moving the route slot', async ({ page }) => {
  await page.setViewportSize({ width:375, height:812 });
  await page.emulateMedia({ reducedMotion:'reduce' });
  await page.route('**/api/activity/train-live-1/rail**', async route => {
    const summary = new URL(route.request().url()).searchParams.get('summary') === 'true';
    const formation = { class:'810', name:'Aurora', operator:'East Midlands Railway', usual:[5], coaches:[], coaches_known:false, source:'Timetable' };
    if(summary)return route.fulfill({ json:{ detail:{ available:true, mode:'live_summary', formation, runs:[{ operator:'East Midlands Railway' }] } } });
    await new Promise(resolve=>setTimeout(resolve,900));
    return route.fulfill({ json:{ detail:{ available:true, formation, runs:[{ operator:'East Midlands Railway', calling_points:[
      { name:'Leicester', scheduled:'20:46', state:'current' },
      { name:'Market Harborough', scheduled:'21:02', state:'next' },
    ] }] } } });
  });
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-train-picture .train-formation')).toContainText('Class 810 Aurora');
  await expect(page.locator('#detail-intelligence .rail-route-loading')).toBeVisible();
  await expect(page.locator('#detail-intelligence .train-full-route')).toContainText('Market Harborough');
  await expect(page.locator('#detail-intelligence .rail-route-loading')).toHaveCount(0);
  await page.setViewportSize({ width:812, height:375 });
  await expect(page.locator('#detail-intelligence .train-full-route')).toBeVisible();
});

test('a route request that fails once is tried again at once, not called missing', async ({ page }) => {
  let full = 0;
  await page.route('**/api/activity/train-live-1/rail**', route => {
    if (new URL(route.request().url()).searchParams.get('summary') === 'true') return route.fulfill({ json:{ detail:{ available:true, mode:'live_summary', runs:[{ operator:'East Midlands Railway' }] } } });
    full += 1;
    if (full === 1) return route.fulfill({ status:503, json:{ detail:'Busy' } });
    return route.fulfill({ json:{ detail:{ available:true, runs:[{ operator:'East Midlands Railway', calling_points:[
      { name:'Leicester', scheduled:'20:46', state:'current' }, { name:'Market Harborough', scheduled:'21:02', state:'next' } ] }] } } });
  });
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-intelligence')).not.toContainText('Route details not available yet');
  await expect(page.locator('#detail-intelligence .train-full-route')).toContainText('Market Harborough', { timeout:6000 });
  expect(full).toBe(2);
});

test('a selected train that the server no longer holds stops polling and says so', async ({ page }) => {
  const railRequests = [];
  await page.route('**/api/activity/train-live-1/rail', route => {
    railRequests.push(Date.now());
    return route.fulfill({ status: 404, json: { detail: 'Train activity not found' } });
  });
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-intelligence')).toContainText('No longer reporting');
  const settled = railRequests.length;
  // The old code re-requested every 10 seconds, indefinitely.
  await page.waitForTimeout(11500);
  expect(railRequests.length).toBe(settled);
});

test('a selected train merged into another live identity is re-linked to it', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ status: 404, json: { detail: 'Train activity not found' } }));
  await page.route('**/api/rail/locate?**', route => {
    const url = new URL(route.request().url());
    expect(url.searchParams.get('train_uid')).toBe('C12345');
    return page.evaluate(() => window.__fixtureSnapshot.activities.find(row => row.id === 'train-live-1'))
      .then(train => route.fulfill({ json: { live: true, activity: { ...train, id: 'td:XX:1A23', name: '1A23 relinked' } } }));
  });
  await page.route('**/api/activity/td%3AXX%3A1A23/rail', route => route.fulfill({ json: { activity: 'td:XX:1A23', detail: { available: true, source: 'Live railway and timetable data', runs: [{ headcode: '1A23', origin: 'Milton Keynes Central', destination: 'London Euston', status: 'On time', next_location: 'Watford Junction', calling_points: [{ station: 'Watford Junction', expected: '2026-10-05T10:34:00Z', status: 'Expected' }] }] } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toContainText('1A23 relinked');
  await expect(page.locator('#detail-intelligence')).toContainText('Watford Junction');
});

test('clicked trains and buses load source-backed route intelligence', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-insight')).toHaveClass(/train-live-card/);
  await expect(page.locator('#detail-insight')).toContainText('LIVE TRAIN STORY');
  await expect(page.locator('#detail-insight')).toContainText('Confirmed report');
  await expect(page.locator('#detail-intelligence .train-full-route')).toBeVisible();
  await expect(page.locator('#detail-intelligence')).toContainText('Watford Junction');
  await expect(page.locator('#detail-intelligence')).not.toContainText('Ledburn Junction');

  await page.locator('#detail-close').click();
  await page.locator('[data-layer-toggle="bus"]').click();
  await page.locator('.marker-bubble.marker-bus').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-intelligence .transport-route-head')).toContainText('Route 7 to City Centre');
  await expect(page.locator('#detail-intelligence .bus-lateness')).toHaveText('2 min late');
  await expect(page.locator('#detail-intelligence .bus-stops')).toBeVisible();
  await expect(page.locator('#detail-intelligence')).toContainText('Central Station Stop A');
  await expect(page.locator('#detail-intelligence')).toContainText('2 min');
  await expect(page.locator('#detail-operator')).toContainText('Arriva');
  await expect(page.locator('#detail-operator')).toContainText('Route 7');
  // Bus photos are off: a wrong bus misleads more than no photo.
  await expect(page.locator('#detail-photo img')).toHaveCount(0);
});

test('Directions beside a searched place plans the journey there from my location', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  let sent=null;
  await page.route('**/api/journeys/plan', async route => { sent=JSON.parse(route.request().postData()||'{}'); await route.fallback(); });
  await page.locator('#search').fill('Leicester');
  await page.locator('#search').press('Enter');
  const directions = page.locator('.search-row [data-directions-to="Leicester city centre"]');
  await expect(directions).toContainText('Directions');
  await directions.click();
  await expect(page.locator('#journey-dialog')).toBeVisible();
  await expect(page.locator('#journey-destination')).toHaveValue('Leicester city centre');
  await expect(page.locator('#journey-origin')).toHaveValue('My location');
  await expect(page.locator('#journey-results .journey-option')).not.toHaveCount(0);
  // The searched place's own position is used, and the route starts where I am.
  expect([sent.destination_lat, sent.destination_lon]).toEqual([52.6369, -1.1398]);
  expect([sent.origin_lat, sent.origin_lon]).toEqual([52.036, -0.772]);
});

test('a journey page link opens the planner filled in and runs it', async ({ page }) => {
  let sent=null;
  await page.route('**/api/journeys/plan', async route => { sent=JSON.parse(route.request().postData()||'{}'); await route.fulfill({ json:{ status:'ok', journeys:[] , message:'No journey found in the next few hours.' } }); });
  await page.goto('/?from=Milton%20Keynes&to=London&mode=transit');
  await expect(page.locator('#journey-dialog')).toBeVisible();
  await expect(page.locator('#journey-origin')).toHaveValue('Milton Keynes');
  await expect(page.locator('#journey-destination')).toHaveValue('London');
  await expect(page.locator('#journey-mode')).toHaveValue('transit');
  await expect.poll(()=>sent?.mode).toBe('transit');
  expect(new URL(page.url()).search).toBe('');
});

test('while a journey is searched, the route draws itself and the real steps tick off', async ({ page }) => {
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await page.route('**/api/journeys/plan', async route => { await held; return route.fallback(); });
  await page.locator('#journey-planner').click();
  await page.locator('[data-journey-mode="transit"]').click();
  await page.locator('#journey-origin').fill('Hinckley');
  await page.locator('#journey-destination').fill('Birmingham');
  await page.locator('#journey-submit').click();
  const searching = page.locator('#journey-results .journey-searching');
  await expect(searching).toBeVisible();
  await expect(searching.locator('.journey-search-places')).toContainText('Hinckley');
  await expect(searching.locator('.journey-search-places')).toContainText('Birmingham');
  await expect(searching.locator('.journey-search-vehicle')).toHaveCount(1);
  await expect(searching.locator('li.is-done')).toHaveCount(1);                 // the places were found
  await expect(searching.locator('li.is-now')).toContainText('Searching buses and trains');
  await expect(searching.locator('li.is-now')).toContainText('Checking changes', { timeout: 5000 });
  release();
  await expect(searching).toHaveCount(0);                                        // replaced by the answer
});

test('places are looked up when each box is left, so Find does not wait for them', async ({ page }) => {
  const looked = [];
  page.on('request', request => { if (request.url().includes('/api/search?')) looked.push(new URL(request.url()).searchParams.get('q')); });
  await page.locator('#journey-planner').click();
  await page.locator('#journey-origin').fill('Milton Keynes');
  await page.locator('#journey-destination').click();                 // leaving From looks it up
  await page.locator('#journey-destination').fill('London');
  await page.locator('#journey-origin').click();                      // and leaving To
  await expect.poll(() => looked.filter(q => ['Milton Keynes', 'London'].includes(q)).length).toBe(2);
  await page.locator('#journey-submit').click();
  await expect(page.locator('#journey-results .journey-option')).toContainText('1 hr 6 min');
  expect(looked.filter(q => ['Milton Keynes', 'London'].includes(q))).toEqual(['Milton Keynes', 'London']);   // not again
});

test('places are suggested while typing, and a chosen one needs no lookup when Find is pressed', async ({ page }) => {
  const asked = [], searched = [], sent = [];
  await page.route('**/api/journeys/places?*', route => {
    const q = new URL(route.request().url()).searchParams.get('q');
    asked.push(q);
    const places = q.toLowerCase().startsWith('hinc')
      ? [{ name:'Hinckley', detail:'Town · Leicestershire', kind:'town', lat:52.54, lon:-1.37 },
         { name:'Hinckley Wood', detail:'Hamlet · Surrey', kind:'town', lat:51.1, lon:-0.5 }]
      : q.toLowerCase().startsWith('coles')
        ? [{ name:'Coleshill Parkway', detail:'Station · CEH', kind:'station', crs:'CEH', lat:52.516, lon:-1.708 }]
        : [];
    return route.fulfill({ json:{ query:q, places } });
  });
  page.on('request', request => { if (request.url().includes('/api/search?')) searched.push(new URL(request.url()).searchParams.get('q')); });
  await page.route('**/api/journeys/plan', route => { sent.push(route.request().postDataJSON()); return route.fallback(); });
  await page.locator('#journey-planner').click();
  const origin = page.locator('#journey-origin');
  await origin.click();
  // An empty From offers where you are.
  await expect(page.locator('#journey-origin-suggest li').first()).toContainText('My location');
  await origin.pressSequentially('Hinc', { delay: 30 });
  const list = page.locator('#journey-origin-suggest');
  await expect(list.locator('li')).toHaveCount(2);
  await expect(list.locator('li').first()).toContainText('Town · Leicestershire');
  await list.locator('li').first().click();
  await expect(origin).toHaveValue('Hinckley');
  await expect(list).toBeHidden();
  await expect(page.locator('#journey-destination')).toBeFocused();                // straight on to To
  await page.locator('#journey-destination').pressSequentially('Coles', { delay: 30 });
  const to = page.locator('#journey-destination-suggest li');
  await expect(to).toHaveCount(1);
  await expect(to).toContainText('Station · CEH');
  await page.locator('#journey-destination').press('ArrowDown');
  await page.locator('#journey-destination').press('Enter');                       // the keyboard chooses too
  await expect(page.locator('#journey-destination')).toHaveValue('Coleshill Parkway');
  await page.locator('#journey-submit').click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toMatchObject({ origin_name:'Hinckley', origin_lat:52.54, origin_lon:-1.37, destination_name:'Coleshill Parkway', destination_lat:52.516 });
  expect(searched).toEqual([]);                                                       // nothing looked up again
  expect(asked.length).toBeLessThan(8);                                               // not one request per letter
  // Next time, an empty box offers the places used.
  await page.locator('#journey-close').click();
  await page.locator('#journey-planner').click();
  await origin.fill('');
  await origin.focus();
  const offered = page.locator('#journey-origin-suggest');
  await expect(offered).toContainText('My location');
  await expect(offered).toContainText('Coleshill Parkway');
  await expect(offered).toContainText('Hinckley');
});

test('a journey can be planned to arrive by a time', async ({ page }) => {
  const sent = [];
  await page.route('**/api/journeys/plan', route => { sent.push(route.request().postDataJSON()); return route.fallback(); });
  await page.locator('#journey-planner').click();
  await page.locator('#journey-origin').fill('Milton Keynes');
  await page.locator('#journey-destination').fill('London');
  await page.locator('#journey-when-kind').selectOption('arrive');
  await page.locator('#journey-submit').click();
  await expect(page.locator('#watch-toast')).toContainText('Choose the time you want to arrive by');   // needs a time
  expect(sent).toHaveLength(0);
  await page.locator('#journey-time').fill('09:00');
  await page.locator('#journey-submit').click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].arrive_by).toBe(true);
  expect(sent[0].depart_at).toMatch(/T09:00$/);
  await page.locator('#journey-now').click();
  await expect(page.locator('#journey-when-kind')).toHaveValue('leave');                           // Now means leaving now
});

test('opening the planner never pulls the cursor out of the box being typed in', async ({ page }) => {
  // The planner puts the cursor in From a moment after it opens; someone
  // quicker (or a slow phone) is already in To by then, and their typing
  // must stay there, not land on the end of From ("Milton KeynesLondon").
  await page.locator('#journey-planner').click();
  await page.locator('#journey-destination').focus();
  await page.waitForTimeout(300);
  await expect(page.locator('#journey-destination')).toBeFocused();
  await page.keyboard.type('London');
  await expect(page.locator('#journey-destination')).toHaveValue('London');
});

test('driving planner resolves places and renders a traffic-aware car route', async ({ page }) => {
  await page.locator('#journey-planner').click();
  await expect(page.locator('#journey-dialog')).toBeVisible();
  await expect(page.locator('#journey-dialog')).toContainText('DRIVING ROUTES');
  await expect(page.locator('#journey-mode')).toHaveValue('car');
  await page.locator('#journey-origin').fill('Milton Keynes');
  await page.locator('#journey-destination').fill('London');
  await page.locator('#journey-submit').click();
  await expect(page.locator('#journey-results .journey-issue-summary')).toContainText('1 incident on this route');
  await expect(page.locator('#journey-results')).toContainText('Milton Keynes → Milton Keynes Central • London → London Euston');
  await expect(page.locator('#journey-results')).toContainText('1 hr 6 min • 88.3 km');
  await expect(page.locator('#journey-results')).toContainText('M1 lane closure');
  await expect(page.locator('#journey-results')).toContainText('Busy roads add 3 min');
  await page.locator('.journey-show-map').click();
  await expect(page.locator('#journey-dialog')).not.toBeVisible();
  await expect(page.locator('#map')).toHaveAttribute('data-journey-route-points','3');
  await expect(page.locator('#journey-route-clear')).toBeVisible();
  // Only the route: the search, chips and map buttons step aside.
  await expect(page.locator('#journey-route-bar')).toBeVisible();
  await expect(page.locator('.layer-chips')).toBeHidden();
  await expect(page.locator('#search')).toBeHidden();
  await page.locator('#journey-route-back').click();
  await expect(page.locator('#journey-dialog')).toBeVisible();
  await expect(page.locator('#journey-results .journey-option')).not.toHaveCount(0);
  // Leaving the planner from the route list takes the route off the map.
  await page.locator('#journey-close').click();
  await expect(page.locator('#map')).not.toHaveAttribute('data-journey-route-points');
  await expect(page.locator('#map .journey-route-line')).toHaveCount(0);
  await page.locator('#directions-fab').click();
  await expect(page.locator('#journey-results .journey-option')).not.toHaveCount(0);
  await page.locator('.journey-show-map').first().click();
  await page.locator('#journey-route-clear').click();
  await expect(page.locator('#map')).not.toHaveAttribute('data-journey-route-points');
  await expect(page.locator('.layer-chips')).toBeVisible();
});

test('the page starts without errors when the map settings are built into it', async ({ page }) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.reload();
  await expect(page.locator('#map')).toHaveAttribute('data-map-provider', /.+/);
  await page.waitForTimeout(500);
  expect(errors).toEqual([]);
});

test('a first visit starts with trains on; a quiet view says so and offers to zoom out', async ({ page }) => {
  await page.evaluate(() => { sessionStorage.setItem('__firstVisitTest', '1'); localStorage.removeItem('radar.seen'); });
  await page.reload();
  await expect(page.locator('[data-layer-chip="train"]')).toHaveAttribute('aria-pressed', 'true');
  expect(await page.evaluate(() => localStorage.getItem('radar.seen'))).toBe('1');
  await expect(page.locator('#empty-map-hint')).toBeHidden();
  await page.evaluate(() => { sessionStorage.removeItem('__firstVisitTest'); });
});

test('Directions says it is part of Radar+ until you have it; feed health is hidden from customers', async ({ page }) => {
  await expect(page.locator('#directions-fab .plus-tag')).toBeHidden();             // the fixture account has Radar+
  await page.evaluate(() => document.body.classList.remove('has-plus'));
  await expect(page.locator('#directions-fab .plus-tag')).toHaveText('Plus');
  await expect(page.locator('.data-feeds-admin')).toBeHidden();
  await page.goto('/?debug=1');
  await expect(page.locator('body')).toHaveClass(/radar-debug/);
  await page.evaluate(() => localStorage.removeItem('radar.debug'));
});

test('a Directions button on the map opens the planner', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  const fab = page.locator('#directions-fab');
  await expect(fab).toBeVisible();
  await expect(fab).toContainText('Directions');
  expect((await fab.boundingBox()).height).toBeLessThanOrEqual(44);
  // An empty map says how to fill it; the credits fold into an "i".
  await expect(page.locator('#empty-map-hint')).toBeVisible();
  const credits = page.locator('.leaflet-control-attribution');
  if (await credits.count()) await expect(credits).toHaveClass(/is-folded/);
  await page.locator('.layer-chips button:visible', { hasText: 'Trains' }).first().click();
  await expect(page.locator('#empty-map-hint')).toBeHidden();
  await page.locator('.layer-chips button:visible', { hasText: 'Trains' }).first().click();
  await page.screenshot({ path: test.info().outputPath('directions-fab.png') });
  await fab.click();
  await expect(page.locator('#journey-dialog')).toBeVisible();
  await expect(page.locator('[data-journey-mode="transit"]')).toBeVisible();
});

test('train planner finds journeys with changes, platforms and live delays', async ({ page }) => {
  let sent = null;
  await page.route('**/api/journeys/plan', async route => {
    sent = JSON.parse(route.request().postData() || '{}');
    await route.fulfill({ json: { status:'ok', provider:'Network Rail timetable', journeys:[
      { type:'1 change', changes:1, departs:'2026-12-01T10:00:00+00:00', arrives:'2026-12-01T10:55:00+00:00', duration_minutes:55,
        walk_to_station_minutes:0, walk_from_station_minutes:6, legs:[
        { headcode:'1N10', operator:'East Midlands Railway', origin:'Leicester', destination:'Nuneaton', from_crs:'LEI', to_crs:'NUN',
          departs:'2026-12-01T10:00:00+00:00', arrives:'2026-12-01T10:30:00+00:00', platform:'4', towards:'Birmingham New Street', stops:3, running:true, delay_minutes:4 },
        { headcode:'2C40', operator:'West Midlands Trains', origin:'Nuneaton', destination:'Coventry', from_crs:'NUN', to_crs:'COV',
          departs:'2026-12-01T10:38:00+00:00', arrives:'2026-12-01T10:55:00+00:00', platform:'6', towards:'Coventry', stops:1 } ] },
      { type:'Direct', changes:0, also_at:['2026-12-01T11:15:00+00:00','2026-12-01T12:15:00+00:00'], departs:'2026-12-01T10:15:00+00:00', arrives:'2026-12-01T11:00:00+00:00', duration_minutes:45,
        walk_to_station_minutes:0, walk_from_station_minutes:0, legs:[
        { headcode:'1C99', operator:'CrossCountry', origin:'Leicester', destination:'Coventry', from_crs:'LEI', to_crs:'COV',
          departs:'2026-12-01T10:15:00+00:00', arrives:'2026-12-01T11:00:00+00:00', platform:'2', towards:'Bournemouth', stops:2, cancelled:true } ] } ] } });
  });
  await page.locator('#journey-planner').click();
  await page.locator('[data-journey-mode="transit"]').click();
  await page.locator('[data-journey-use="bus"]').click();          // trains only
  await expect(page.locator('#journey-mode')).toHaveValue('train');
  await expect(page.locator('#journey-dialog')).toContainText('TRAIN JOURNEYS');
  await page.locator('#journey-origin').fill('Leicester');
  await page.locator('#journey-destination').fill('Coventry');
  await page.locator('#journey-day').selectOption({ index: 1 });      // tomorrow
  await page.locator('#journey-time').fill('07:45');
  await page.locator('#journey-submit').click();
  const cards = page.locator('.rail-journey');
  await expect(cards).toHaveCount(2);
  await expect(cards.first()).toContainText('1 change');
  await expect(cards.first()).toContainText('Platform 4');
  await expect(cards.first()).toContainText('Change at Nuneaton · 8 min');
  await expect(cards.first()).toContainText('4 min late');
  await expect(cards.first()).toContainText('Walk from Coventry');
  await expect(cards.nth(1)).toContainText('Direct');
  await expect(cards.nth(1)).toContainText('Cancelled');
  await expect(cards.nth(1).locator('.journey-also')).toHaveText('Also at 11:15 & 12:15');
  expect(sent.mode).toBe('train');
  expect(sent.depart_at).toMatch(/^\d{4}-\d{2}-\d{2}T07:45$/);
  await expect(page.locator('.journey-result-head')).toContainText('Leaving Tomorrow 07:45');
});

test('train journeys show at once, and their fares and notices fill in after, keeping the one chosen', async ({ page }) => {
  let sent = null, release;
  const held = new Promise(resolve => { release = resolve; });
  const leg = { mode:'train', headcode:'1M20', operator:'Avanti West Coast', from:'Nuneaton', to:'Glasgow Central', from_crs:'NUN', to_crs:'GLC',
    departs:'2026-12-01T10:21:00+00:00', arrives:'2026-12-01T14:35:00+00:00', platform:'1', towards:'Glasgow Central', stops:6 };
  const journey = { type:'Direct', changes:0, departs:leg.departs, arrives:leg.arrives, duration_minutes:254, legs:[leg] };
  await page.route('**/api/journeys/plan', route => {
    sent = route.request().postDataJSON();
    return route.fulfill({ json:{ status:'ok', provider:'Network Rail timetable', journeys:[journey], extras:'tok123' } });
  });
  await page.route('**/api/journeys/extras/tok123', async route => {
    await held;
    return route.fulfill({ json:{ status:'ok', journeys:[{ ...journey, alerts:1,
      legs:[{ ...leg, alerts:[{ text:'Disruption between Preston and Lancaster', kind:'rail' }] }],
      fares:{ from:'Nuneaton', to:'Glasgow Central', tickets:[{ name:'Off-Peak Single', pence:9050, route:'Any permitted' }] } }] } });
  });
  await page.locator('#journey-planner').click();
  await page.locator('[data-journey-mode="transit"]').click();
  await page.locator('[data-journey-use="bus"]').click();
  await page.locator('#journey-origin').fill('Nuneaton');
  await page.locator('#journey-destination').fill('Glasgow Central');
  await page.locator('#journey-submit').click();
  const card = page.locator('.rail-journey').first();
  await expect(card).toContainText('Direct');                                 // the journey, before any fare
  await expect(card).toHaveClass(/is-loading-extras/);
  await expect(card.locator('.journey-fares')).toHaveCount(0);
  expect(sent.extras_later).toBe(true);
  release();
  await expect(card.locator('.journey-fares summary')).toContainText('£90.50');
  await expect(card).not.toHaveClass(/is-loading-extras/);
  await expect(card).toContainText('Preston and Lancaster');
  await expect(card).toHaveClass(/is-selected/);
});

test('bus + train journeys show walks, buses and trains door to door', async ({ page }) => {
  let sent = null;
  await page.route('**/api/journeys/plan', async route => {
    sent = JSON.parse(route.request().postData() || '{}');
    await route.fulfill({ json: { status:'ok', note:'Bus times for the West Midlands are still loading, so some buses there may be missing. Try again in a few minutes.', journeys:[
      { type:'Bus + Train', changes:1, departs:'2026-12-01T09:57:00+00:00', arrives:'2026-12-01T11:05:00+00:00', duration_minutes:68, legs:[
        { mode:'walk', minutes:5, to:'Barwell Road', path:[[52.57,-1.41],[52.565,-1.405]] },
        { mode:'bus', route:'9', operator:'Arriva Midlands', towards:'Railway Station', from:'Barwell Road', to:'Station Road',
          departs:'2026-12-01T10:02:00+00:00', arrives:'2026-12-01T10:12:00+00:00', stops:6, path:[[52.565,-1.405],[52.55,-1.39],[52.5368,-1.3712]],
          live:true, delay_minutes:4, early_minutes:0, stops_away:3,
          alerts:[{ text:'Castle Street stop closed: use the stop opposite', kind:'bus' }] },
        { mode:'walk', minutes:2, from:'Station Road', to:'Hinckley', path:[[52.5368,-1.3712],[52.5363,-1.3730]] },
        { mode:'train', headcode:'1N10', operator:'East Midlands Railway', towards:'Birmingham New Street', from:'Hinckley', to:'Birmingham New Street',
          departs:'2026-12-01T10:21:00+00:00', arrives:'2026-12-01T11:05:00+00:00', platform:'1', running:true, path:[[52.5363,-1.3730],[52.52,-1.47],[52.4785,-1.8985]],
          alerts:[{ text:'Reduced CrossCountry service on some routes today', why:'There is a shortage of CrossCountry train crew available today.', where:'Between Leeds and Bristol Temple Meads', ticket:'If your train is cancelled, you can use another train company within two hours.', link:'https://www.nationalrail.co.uk/service-disruptions/reduced-xc-20261127/', kind:'rail', now_only:true }] } ],
        fares:{ from:'Hinckley', to:'Birmingham New Street', railcard:'16-25 Railcard', tickets:[
          { name:'Anytime Day Single', pence:1940, route:'Via Nuneaton', railcard_pence:1290 },
          { name:'Off-Peak Day Single', pence:1720, route:'Via Nuneaton', railcard_pence:1145, railcard_minimum:1200 },
          { name:'Advance Single', pence:650, route:'XC Only', advance:true }] },
        alerts:1 } ] } });
  });
  await page.locator('#journey-planner').click();
  await page.locator('[data-journey-mode="transit"]').click();
  await expect(page.locator('#journey-dialog')).toContainText('PUBLIC TRANSPORT');
  await expect(page.locator('[data-journey-use="bus"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('[data-journey-use="train"]')).toHaveAttribute('aria-pressed','true');
  await page.locator('#journey-railcard').selectOption('YNG');
  await page.locator('#journey-origin').fill('Barwell');
  await page.locator('#journey-destination').fill('Birmingham');
  await page.locator('#journey-submit').click();
  await expect(page.locator('.journey-result-head strong')).toHaveText('1 journey option');
  await expect(page.locator('.journey-note')).toContainText('West Midlands are still loading');
  const card = page.locator('.transit-journey').first();
  await expect(card).toContainText('Bus + Train · 1 change');
  await expect(card.locator('.journey-chip.is-bus')).toContainText('9');
  await expect(card.locator('.journey-chip.is-train')).toContainText('Train');
  await expect(card).toContainText('Walk 2 min');
  await expect(card).toContainText('from Station Road to Hinckley');
  await expect(card).toContainText('Get off at Birmingham New Street');
  await expect(card).toContainText('Platform 1');
  expect(sent.mode).toBe('transit');
  // What is happening now: the bus on the road, and a notice on its route.
  await expect(card.locator('.journey-leg.is-bus .journey-live')).toHaveText('4 min late');
  await expect(card.locator('.journey-leg.is-bus .journey-live-where')).toHaveText('3 stops away');
  await expect(card.locator('.journey-leg.is-bus .journey-alerts')).toContainText('Castle Street stop closed');
  await expect(card.locator('.journey-alert-badge')).toHaveText('1 notice on this journey');
  // A rail notice says what, why and where, with National Rail's page.
  const rail = card.locator('.journey-leg.is-train .journey-alerts li');
  await expect(rail.locator('strong')).toHaveText('Reduced CrossCountry service on some routes today');
  await expect(rail.locator('.journey-alert-why')).toHaveText('There is a shortage of CrossCountry train crew available today.');
  await expect(rail.locator('.journey-alert-later')).toHaveText('In force now – may be over by then. Check before you travel.');
  await expect(rail.locator('.journey-alert-where summary')).toHaveText(['Routes affected','Your ticket']);
  await rail.locator('.journey-alert-ticket summary').click();
  await expect(rail.locator('.journey-alert-ticket')).toContainText('use another train company within two hours');
  await expect(rail.locator('a')).toHaveAttribute('href','https://www.nationalrail.co.uk/service-disruptions/reduced-xc-20261127/');
  // The train fare with the railcard chosen: the cheapest walk-up ticket, Advance, every one on tap.
  expect(sent.railcard).toBe('YNG');
  await expect(card.locator('.journey-fares summary')).toContainText('Train fare from £11.45 with 16-25 Railcard');
  await expect(card.locator('.journey-fares summary')).toContainText('Off-Peak Day Single');
  await expect(card.locator('.journey-fare-advance')).toHaveText('Advance from £6.50');
  await card.locator('.journey-fares summary').click();
  await expect(card.locator('.journey-fares li')).toHaveText([/Anytime Day Single.*Via Nuneaton.*£12\.90.*£19\.40/, /Off-Peak Day Single.*£11\.45.*£17\.20.*£12\.00 minimum at peak times/, /Advance Single.*one booked train.*£6\.50.*no discount/]);
  // The route is on a map straight away, with no tap: walk, bus, walk, train.
  await expect(card).toHaveClass(/is-selected/);
  await expect(page.locator('#journey-map')).toHaveAttribute('data-route-points','10');
  await expect(page.locator('#journey-map .journey-route-line')).toHaveCount(4);
  await page.locator('.journey-show-map').click();
  await expect(page.locator('#journey-dialog')).not.toBeVisible();
  await expect(page.locator('#map')).toHaveAttribute('data-journey-route-points','10');
});

test('Station Board opens a real fixture station and departure', async ({ page }) => {
  await page.locator('#station-boards').click();
  await expect(page.locator('#detail-title')).toContainText('Milton Keynes Central');
  await expect(page.locator('#detail-placeboard [data-board-tab="departures"]')).toHaveAttribute('aria-selected','true');
  await expect(page.locator('#detail-placeboard')).toContainText('Manchester Piccadilly');
  await expect(page.locator('#detail-placeboard [data-live-id="train-live-1"]')).toHaveClass(/is-live/);
  await expect(page.locator('#detail-placeboard [data-live-id="train-live-1"] .board-fare')).toHaveText('from £45.60');
  // Arrivals are one tap away rather than squeezed into a second column.
  await expect(page.locator('#detail-placeboard [data-board-list="arrivals"]')).toBeHidden();
  await page.locator('#detail-placeboard [data-board-tab="arrivals"]').click();
  await expect(page.locator('#detail-placeboard [data-board-list="arrivals"]')).toContainText('Birmingham New Street');
  await page.locator('#detail-placeboard [data-board-tab="departures"]').click();
  await page.locator('#detail-placeboard [data-live-id="train-live-1"]').click();
  await expect(page.locator('#detail-title')).toContainText('London Express');
  await expect(page.locator('#detail-intelligence')).toContainText('Rolling stock');
  await expect(page.locator('#detail-intelligence')).toContainText('Class 43');
  await expect(page.locator('.rolling-stock-card')).toHaveAttribute('data-livery-theme', 'intercity');
  await expect(page.locator('.rolling-stock-card')).toContainText('InterCity');
  await expect(page.locator('.transport-run-card')).toHaveAttribute('data-livery-theme', 'east-midlands');
  await expect(page.locator('#detail-panel')).toHaveClass(/operator-theme-train/);
  await expect(page.locator('#detail-operator')).toContainText('Fixture Rail');
});

test('station snapshot remains readable on a small phone and in landscape', async ({ page }) => {
  await page.emulateMedia({ reducedMotion:'reduce' });
  await page.setViewportSize({width:375,height:667});
  await page.locator('#station-boards').click();
  await expect(page.locator('.station-live-snapshot')).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  const portrait=await page.locator('.station-live-snapshot').boundingBox();
  expect(portrait.x).toBeGreaterThanOrEqual(0);
  expect(portrait.x+portrait.width).toBeLessThanOrEqual(375);
  await page.setViewportSize({width:667,height:375});
  await expect(page.locator('.station-live-snapshot')).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});

test('scheduled station-board train opens its published route without a live marker', async ({ page }) => {
  await page.locator('#station-boards').click();
  await expect(page.locator('#detail-placeboard [data-train-uid="C99999"]')).toHaveClass(/board-clickable/);
  await page.locator('#detail-placeboard [data-train-uid="C99999"]').click();
  await expect(page.locator('#detail-title')).toContainText('1Z80');
  await expect(page.locator('#detail-intelligence')).toContainText('Coventry');
  await expect(page.locator('#detail-intelligence')).toContainText('Timetable only · not live on the map');
  // Passenger calling points alone are not railway geometry. An unresolved
  // route must never be rendered as straight station-to-station chords.
  await expect(page.locator('.train-published-route-guide')).toHaveCount(0);
  await expect(page.locator('#map')).not.toHaveAttribute('data-selected-rail-route-points');
});

test('Share live page works directly from a selected activity', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el=>el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await page.locator('#share-activity').click();
  await expect.poll(()=>page.evaluate(()=>window.__sharedPayload?.url || '')).toContain('/live/train-live-1');
  await expect.poll(()=>page.evaluate(()=>window.__sharedPayload?.text || '')).toContain('London Express');
});

test('clicking a bus stop opens live timetable information', async ({ page }) => {
  await page.locator('.useful-details summary').click();
  await page.locator('#place-mode').selectOption('all');
  const stop = page.locator('.place-marker.place-bus_stop');
  await expect(stop).toBeVisible();
  await stop.evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toContainText('Central Station Stop A');
  await expect(page.locator('#detail-placeboard')).toContainText('Live predicted buses');
  await expect(page.locator('#detail-placeboard')).toContainText('City Centre');
});

test('a bus stop board reads time, route, where to and how soon', async ({ page }) => {
  await page.route('**/api/places/bus*490000077A/board*', route => route.fulfill({ json: { board: { mode:'published_timetable', rows:[
    { clock:'08:12', route:'148', destination:"St Margaret's Bus Station, Leicester", via:'Earl Shilton', operator:'Stagecoach Midlands', minutes:7, trip_id:'t1' },
    { clock:'09:18', route:'158', destination:'Nuneaton Bus Station', operator:'Arriva Midlands', minutes:73, trip_id:'t2' } ] } } }));
  await page.locator('.useful-details summary').click();
  await page.locator('#place-mode').selectOption('all');
  const stop = page.locator('.place-marker.place-bus_stop');
  await stop.evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const rows = page.locator('#detail-placeboard .bus-board-row');
  await expect(rows).toHaveCount(2);
  await expect(page.locator('#detail-placeboard')).toContainText('Next buses');
  await expect(rows.first().locator('.bus-board-route')).toHaveText('148');
  await expect(rows.first()).toContainText("to St Margaret's Bus Station, Leicester");
  await expect(rows.first()).toContainText('via Earl Shilton · Stagecoach Midlands');
  await expect(rows.first().locator('.bus-board-soon')).toHaveText('in 7 min');
  await expect(rows.nth(1).locator('.bus-board-soon')).toHaveText('');     // over an hour: the time says it
});

test('a bus stop opened after a train shows nothing of that train, and no half-finished subtitle', async ({ page }) => {
  const body = JSON.parse(require('fs').readFileSync(require('path').join(__dirname, 'fixtures', 'places.json'), 'utf8'));
  for (const row of body.places) if (row.place_type === 'bus_stop') row.subtitle = 'adj';
  await page.route(url => new URL(url).pathname === '/api/places', route => route.fulfill({ json: body }));
  await page.route('**/api/places/bus*490000077A/board*', route => route.fulfill({ json: { board: { mode:'published_timetable', note:null, rows:[
    { clock:'08:12', route:'148', destination:'Coventry', operator:'Stagecoach Midlands', minutes:7, trip_id:'t1' } ] } } }));
  // What a train panel leaves behind: its "usually" line.
  await page.evaluate(() => { const box = document.getElementById('detail-usually'); box.textContent = 'Usually: on time on 7 of the last 11 days we saw it.'; box.classList.remove('hidden'); });
  await page.locator('.useful-details summary').click();
  await page.locator('#place-mode').selectOption('all');
  const stop = page.locator('.place-marker.place-bus_stop');
  await stop.evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-placeboard .bus-board-row')).toHaveCount(1);
  await expect(page.locator('#detail-usually')).toBeHidden();
  await expect(page.locator('#detail-subtitle')).toHaveText('Bus stop');
  await expect(page.locator('#detail-placeboard .board-note')).toHaveCount(0);
});

test('a bus stop panel puts the times first and Save under them', async ({ page }) => {
  await page.route('**/api/places/bus*490000077A/board*', route => route.fulfill({ json: { board: { mode:'published_timetable', rows:[
    { clock:'08:12', route:'148', destination:'Coventry', operator:'Stagecoach Midlands', minutes:7, trip_id:'t1' } ] } } }));
  await page.locator('.useful-details summary').click();
  await page.locator('#place-mode').selectOption('all');
  await page.locator('.place-marker.place-bus_stop').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-placeboard .bus-board-row')).toHaveCount(1);
  await expect(page.locator('#save-place')).toBeHidden();
  const save = page.locator('#detail-placeboard [data-station-save]');
  await expect(save).toHaveText('Save stop');
  const [rowY, saveY] = await Promise.all([page.locator('#detail-placeboard .bus-board-row').boundingBox(), save.boundingBox()]);
  expect(saveY.y).toBeGreaterThan(rowY.y);
  await save.click();
  await expect(save).toHaveText('Saved ✓');
});

test('a live bus on the stop board counts down and says where it is now', async ({ page }) => {
  await page.route('**/api/places/bus*490000077A/board*', route => route.fulfill({ json: { board: { mode:'published_timetable', rows:[
    { clock:'08:12', route:'158', destination:'Hinckley', operator:'Arriva Midlands', minutes:7, trip_id:'t1', status:'Live • Scheduled',
      live_vehicle_id:'bus-live-7', now_at:'Attleborough Lister Road', late_minutes:3, live_minutes:10, at_stop:false },
    { clock:'08:40', route:'48', destination:'Coventry', operator:'Stagecoach', minutes:35, trip_id:'t2', status:'Live • Scheduled',
      live_vehicle_id:'bus-live-8', at_stop:true, live_minutes:0 } ] } } }));
  await page.locator('.useful-details summary').click();
  await page.locator('#place-mode').selectOption('all');
  await page.locator('.place-marker.place-bus_stop').evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const rows = page.locator('#detail-placeboard .board-row');
  await expect(rows.first()).toContainText('10 min away');
  await expect(rows.first().locator('.bus-now-at')).toHaveText('Now at Attleborough Lister Road, 3 min late');
  await expect(rows.nth(1)).toContainText('At the stop');
});

test('no live traffic speeds are offered now TomTom is off', async ({ page }) => {
  // TomTom's free terms are for evaluation only and there is no open source of live speeds.
  for (const id of ['#traffic-quick', '#traffic-style', '#traffic-legend']) await expect(page.locator(id)).toHaveCount(0);
  await expect(page.locator('[data-sub-action="traffic"]')).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('TomTom');
});

test('Roads asks the server for roadworks and live incidents in view, not a picture overlay', async ({ page }) => {
  // One Roads layer: planned roadworks and unplanned incidents together.
  await expect(page.locator('[data-layer-toggle="incident"]')).toHaveCount(0);
  await page.locator('[data-layer-toggle="road"]').click();
  await expect(page.locator('[data-layer-toggle="road"]')).toHaveAttribute('aria-pressed','true');
  await expect.poll(() => page.evaluate(() => window.__fixtureSocketMessages.filter(row => row.action === 'viewport').at(-1)?.types)).toEqual(expect.arrayContaining(['road','incident']));
  await expect(page.locator('#map')).not.toHaveAttribute('data-traffic','incidents');
  await expect(page.locator('#watch-toast')).toContainText('Zoom in to see live incidents');
});

test('mobile viewport keeps core navigation, map, and details usable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator('#map')).toBeVisible();
  await expect(page.locator('#workspace-shell')).toBeVisible();
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-sidebar')).toBeVisible();
  const box = await page.locator('#detail-sidebar').boundingBox();
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  expect(box.height).toBeLessThan(500);
  expect(await page.locator('.transport-run-card').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  // Flat mobile layout: details are a full-width bottom sheet that leaves
  // the upper map visible, and navigation is a bottom tab bar.
  expect(box.width).toBe(390);
  expect(box.y).toBeGreaterThanOrEqual(300);
  const tabBar = await page.locator('.workspace-rail').boundingBox();
  expect(tabBar.height).toBeLessThanOrEqual(72);
  expect(tabBar.y + tabBar.height).toBeGreaterThanOrEqual(840);
  const mapBox = await page.locator('#map').boundingBox();
  expect(mapBox.y + mapBox.height).toBeGreaterThan(820);
  await page.locator('#detail-close').click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/is-empty/);
  await page.locator('[data-workspace="cool"]').click();
  expect(await page.locator('.cool-filter').evaluateAll(cards => cards.every(card => card.scrollWidth <= card.clientWidth))).toBe(true);
});

test('tapping bare map on mobile minimizes train details but keeps its route visible', async ({ page }) => {
  await page.setViewportSize({width:390,height:844});
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el=>el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await expect(page.locator('#detail-sidebar')).not.toHaveClass(/is-empty/);
  await expect(page.locator('#detail-route-view')).toBeVisible();
  await expect(page.locator('.train-published-route-guide')).toHaveCount(1);
  await page.locator('#detail-sidebar').evaluate(element=>{element.scrollTop=element.scrollHeight;});
  await page.locator('#map').evaluate(element=>element.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await expect(page.locator('#detail-sidebar')).toHaveClass(/route-view/);
  await expect(page.locator('#detail-sidebar')).toHaveAttribute('data-detail-view','route');
  await expect(page.locator('#detail-route-peek')).toBeVisible();
  await expect(page.locator('.train-published-route-guide')).toHaveCount(1);
  await expect(page.locator('#workspace-shell')).toHaveClass(/collapsed/);
  const peek=await page.locator('#detail-sidebar').boundingBox();
  expect(peek.height).toBeLessThanOrEqual(66);
  await page.locator('#detail-route-restore').click();
  await expect(page.locator('#detail-sidebar')).not.toHaveClass(/route-view/);
  await expect(page.locator('#detail-panel')).toBeVisible();
  await expect(page.locator('.train-published-route-guide')).toHaveCount(1);
  await page.locator('#detail-route-view').click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/route-view/);
  await expect.poll(async()=>Number(await page.locator('#map').getAttribute('data-map-zoom'))).toBeGreaterThanOrEqual(8);
  await expect(page.locator('.marker-wrap-train')).toHaveCount(1);
  await page.evaluate(()=>window.__fixtureSocket.onmessage?.({data:JSON.stringify({
    ...window.__fixtureSnapshot,
    activities:window.__fixtureSnapshot.activities.filter(row=>row.type!=='train'),
  })}));
  await expect(page.locator('.train-published-route-guide')).toHaveCount(1);
  await expect(page.locator('.marker-wrap-train')).toHaveCount(1);
  await page.locator('#detail-route-close').click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/is-empty/);
  await expect(page.locator('.train-published-route-guide')).toHaveCount(0);
});

test('the railway network is drawn with the train layer and cleared without it', async ({ page }) => {
  const requests = [];
  page.on('request', request => { const url = new URL(request.url()); if (url.pathname.startsWith('/api/rail/lines/')) requests.push(url.pathname); });
  await expect(page.locator('#map')).not.toHaveAttribute('data-rail-lines', /[1-9]/);
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-rail-lines', '2');
  expect(requests).toContain('/api/rail/lines/national');
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-rail-lines', '0');
});

test('a railway tile that fails on zoom-in keeps the lines drawn and is asked again', async ({ page }) => {
  let detailAsks = 0;
  await page.route('**/api/rail/lines/1/**', route => {
    detailAsks += 1;
    if (detailAsks === 1) return route.fulfill({ status:503, body:'restarting' });
    return route.fulfill({ json:{ level:1, lines:[{ id:'d1', points:[[52.48,-2.05],[52.49,-1.99]] }, { id:'d2', points:[[52.47,-2.04],[52.45,-2.01]] }, { id:'d3', points:[[52.44,-2.0],[52.42,-1.98]] }] } });
  });
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-rail-lines', '2');
  await page.evaluate(() => {
    const map = window.__stubMap;
    map.getContainer = map.getContainer || (() => map._container);
    map.getBounds = () => ({ getWest:()=>-2.2, getSouth:()=>52.3, getEast:()=>-2.1, getNorth:()=>52.4, contains:()=>true });
    map.setView([52.35, -2.15], 10);
    map.fire('zoomend');
  });
  await expect.poll(() => detailAsks).toBeGreaterThanOrEqual(1);
  // The failed tile is not "no railway here": the national lines stay drawn.
  await expect(page.locator('#map')).toHaveAttribute('data-rail-lines', '2');
  // ...and it is asked again, then the detailed lines replace them.
  await expect(page.locator('#map')).toHaveAttribute('data-rail-lines', '3', { timeout:8000 });
  expect(detailAsks).toBe(2);
});

test('line status tries again by itself before showing an error', async ({ page }) => {
  let asks = 0;
  await page.route('**/api/rail/status', route => {
    asks += 1;
    if (asks === 1) return route.fulfill({ status:502, body:'bad gateway' });
    return route.fulfill({ json:{ operators:[{ operator:'Fixture Rail', status:'good', label:'Good service', running:4, late:0, cancelled:0, worst:[] }] } });
  });
  await page.locator('[data-layer-chip="train"]').click();
  await page.locator('[data-sub-action="line-status"]').first().click();
  await expect(page.locator('.line-status-row')).toHaveCount(1, { timeout:8000 });
  await expect(page.getByText('Line status couldn’t load right now.')).toHaveCount(0);
  expect(asks).toBe(2);
});

test('a fresh load starts with no map filters, whatever was left on last time', async ({ page }) => {
  await page.evaluate(() => {
    localStorage.setItem('uk-radar-aircraft-filter', 'military');
    localStorage.setItem('uk-radar-map-filters', JSON.stringify({ train:'late', bus:'coaches', road:'closures' }));
  });
  await page.reload();
  await expect(page.locator('[data-aircraft-filter="military"]')).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('[data-aircraft-filter=""]')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('[data-map-filter="train:late"]')).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('[data-map-filter="road:closures"]')).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('#aircraft-drawer-count')).toBeHidden();
  expect(await page.evaluate(() => [localStorage.getItem('uk-radar-aircraft-filter'), localStorage.getItem('uk-radar-map-filters')])).toEqual([null, null]);
  // A filter chosen now is not kept for the next visit either.
  await page.evaluate(() => document.querySelector('[data-aircraft-filter="helicopters"]').click());
  await page.reload();
  await expect(page.locator('[data-aircraft-filter="helicopters"]')).toHaveAttribute('aria-pressed', 'false');
});

test('train markers show punctuality only when lateness is known', async ({ page }) => {
  await page.locator('[data-layer-chip="train"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'train-live-1');
    const late = { ...first, id:'train-late', name:'1K31', delay_minutes:8, lat:52.3, lon:-1.2 };
    const onTime = { ...first, id:'train-on-time', name:'1P32', delay_minutes:0, lat:52.5, lon:-1.4 };
    const unknown = { ...first, id:'train-unknown', name:'1P34', delay_minutes:null, lat:52.7, lon:-1.6 };
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[late,onTime,unknown], stream:{ ...window.__fixtureSnapshot.stream, selected_types:['train'] } }) });
  });
  await expect(page.locator('.marker-wrap-train')).toHaveCount(3);
  await expect(page.locator('.train-punctuality.is-very-late')).toHaveCount(1);
  await expect(page.locator('.train-punctuality.is-on-time')).toHaveCount(1);
  await expect(page.locator('.train-punctuality')).toHaveCount(2);
});

test('rail stations appear with the train layer and go when it is turned off', async ({ page }) => {
  const placeModes = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname === '/api/places') placeModes.push(url.searchParams.get('mode'));
  });
  await expect(page.locator('.station-marker')).toHaveCount(0);
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('.station-marker').first()).toBeAttached();
  expect(placeModes).toContain('rail');
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('.station-marker')).toHaveCount(0);
});

test('a lost station request is tried again, so the stations still appear', async ({ page }) => {
  // A phone on weak signal lost the one /api/places request and the map
  // showed the railway at Hinckley with no station until it was moved.
  let failed = 0;
  await page.route(url => new URL(url).pathname === '/api/places', route => {
    if (failed < 2) { failed += 1; return route.abort('failed'); }
    return route.fallback();
  });
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('.station-marker').first()).toBeAttached({ timeout: 10000 });
  expect(failed).toBe(2);
});

test('the train journey shows where the train is, platforms and expected times', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{
    available:true, source:'Live railway and timetable data',
    runs:[{ headcode:'1A23', origin:'Leicester', destination:'Birmingham New Street', delay_minutes:4, delay_source:'signalling',
      calling_points:[
        { name:'Leicester', scheduled:'19:50', platform:'4A', event:'Stops', state:'passed' },
        { name:'Nuneaton', scheduled:'20:09', expected:'20:13', platform:'6', event:'Stops', state:'next' },
        { name:'Coleshill Parkway', scheduled:'20:25', expected:'20:29', platform:'1', event:'Stops', state:'upcoming' },
        { name:'Birmingham New Street', scheduled:'20:38', expected:'20:42', platform:'10A', event:'Stops', state:'upcoming' },
      ] }],
  } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const stops = page.locator('.train-full-route.has-progress > li');
  await expect(stops).toHaveCount(5);
  await expect(stops.nth(1)).toHaveClass(/train-here/);
  await expect(stops.nth(2)).toContainText('Nuneaton');
  await expect(stops.nth(2)).toContainText('Platform 6');
  await expect(stops.nth(2).locator('.stop-late')).toHaveText('20:13');
  await expect(stops.nth(0).locator('.stop-late')).toHaveCount(0);
  await expect(page.locator('#detail-fields [data-field="Status"] strong')).toHaveText('4 min late');
  // "Next" is the next station it calls at, from its stops.
  await expect(page.locator('#detail-fields [data-field="Next"] strong')).toHaveText('Nuneaton');
});

test('the train panel shows fares between stops still ahead, with the railcard chosen', async ({ page }) => {
  await page.evaluate(()=>localStorage.setItem('radar.railcard','YNG'));
  const asked = [];
  await page.route('**/api/rail/fares?*', route => {
    const url = new URL(route.request().url());
    asked.push([url.searchParams.get('origin'), url.searchParams.get('destination'), url.searchParams.get('railcard')]);
    return route.fulfill({ json: { from:url.searchParams.get('origin'), to:url.searchParams.get('destination'), railcard:'16-25 Railcard', tickets:[
      { name:'Anytime Day Single', pence:1100, railcard_pence:730 }, { name:'Off-Peak Day Single', pence:900, railcard_pence:595 }] } });
  });
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{
    available:true, source:'Live railway and timetable data',
    runs:[{ headcode:'1A23', origin:'Leicester', destination:'Birmingham New Street', calling_points:[
        { name:'Leicester', scheduled:'19:50', state:'passed' },
        { name:'Nuneaton', scheduled:'20:09', state:'next' },
        { name:'Coleshill Parkway', scheduled:'20:25', state:'upcoming' },
        { name:'Birmingham New Street', scheduled:'20:38', state:'upcoming' } ] }],
  } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const box = page.locator('[data-train-fares]');
  await expect(box.locator('summary')).toHaveText('Fares on this train');
  await expect(box.locator('[data-fare-from] option')).toHaveText(['Nuneaton','Coleshill Parkway']);       // not passed, not the last stop
  await box.locator('summary').click();
  await expect(box.locator('.journey-fares summary')).toContainText('Train fare from £5.95 with 16-25 Railcard');
  expect(asked[0]).toEqual(['Nuneaton','Birmingham New Street','YNG']);
  await box.locator('[data-fare-from]').selectOption('Coleshill Parkway');
  await expect(box.locator('[data-fare-to] option')).toHaveText(['Birmingham New Street']);
  await expect.poll(()=>asked.length).toBe(2);
  expect(asked[1]).toEqual(['Coleshill Parkway','Birmingham New Street','YNG']);
});

test('map chips switch layers in step with the panel switches', async ({ page }) => {
  const chip = page.locator('[data-layer-chip="train"]');
  await expect(chip).toHaveAttribute('aria-pressed', 'false');
  await chip.click();
  await expect(chip).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('[data-layer-toggle="train"]')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.marker-wrap-train').first()).toBeAttached();
  await page.locator('[data-layer-toggle="train"]').click();
  await expect(chip).toHaveAttribute('aria-pressed', 'false');
});

test('the map row is layer switches only; the everyday answers are at the top of the Map panel', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await expect(page.locator('.layer-chips [data-job]')).toHaveCount(0);
  await expect(page.locator('.layer-chips .layer-chip').first()).toHaveText('Trains');
  await expect(page.locator('#map-layers-open')).toBeHidden();
  // On the map, Map closes the panel; tapped again it opens it with "Near you" first.
  await page.locator('[data-workspace="useful"]').click();
  await expect(page.locator('#workspace-shell')).toHaveClass(/collapsed/);
  await page.locator('[data-workspace="useful"]').click();
  await expect(page.locator('#workspace-shell')).not.toHaveClass(/collapsed/);
  await expect(page.locator('.near-you')).toBeVisible();
  await expect(page.locator('.near-you .job-row strong')).toHaveText(['What’s that?','Planes above you','Trains near you','Your next bus','My journey']);
  await page.locator('[data-job="bus"]').click();
  await expect(page.locator('#detail-title')).toContainText('Central Station Stop A');
});

test('mobile tabs put an open detail sheet away', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await page.locator('[data-job="bus"]').click();
  await expect(page.locator('#detail-sidebar')).not.toHaveClass(/is-empty/);
  await page.locator('[data-workspace="settings"]').click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/is-empty/);
  await expect(page.locator('[data-workspace-panel="settings"]')).toBeVisible();
});

test('double tapping the mobile map zooms towards the tapped point', async ({ page }) => {
  await page.setViewportSize({width:390,height:844});
  await expect(page.locator('#map')).toHaveAttribute('data-map-zoom','6');
  await page.locator('#map').evaluate(element=>element.dispatchEvent(new MouseEvent('dblclick',{bubbles:true,cancelable:true})));
  await expect(page.locator('#map')).toHaveAttribute('data-map-zoom','7');
});

test('mobile first visit can find a bus, save the stop, and reach simple alerts', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await expect(page.locator('[data-cool-view="missions"]')).toHaveCount(0);
  for (const selector of ['[data-job="bus"]','[data-job="planes"]']) {
    const box=await page.locator(selector).boundingBox();
    // Rows in the Map panel's "Near you" list: comfortably tappable.
    expect(box.height).toBeGreaterThanOrEqual(44);
    expect(box.height).toBeLessThanOrEqual(80);
    expect(box.x+box.width).toBeLessThanOrEqual(390);
  }
  await page.locator('[data-job="bus"]').click();
  await expect(page.locator('#detail-title')).toContainText('Central Station Stop A');
  await expect(page.locator('#detail-placeboard')).toContainText('City Centre');
  await page.locator('#detail-placeboard [data-station-save]').click();
  await page.locator('[data-workspace="live"]').click();
  await expect(page.locator('[data-workspace-panel="live"] .experience-hero')).toContainText('Saved');
  await expect(page.locator('#saved-places-list')).toContainText('Central Station Stop A');
  await expect(page.locator('#passing-next')).toContainText('City Centre');
  await expect(page.locator('.commute-alert-card')).toContainText('Travel alerts');
  await expect(page.locator('.alert-options')).not.toHaveAttribute('open','');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});

test('on a phone, planes above you opens a list and keeps the map in view', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  await page.locator('[data-job="planes"]').click();
  await expect(page.locator('#detail-title')).toHaveText(/Planes above you|Nearest planes/);
  await expect(page.locator('#detail-subtitle')).toContainText('25 miles');
  await expect(page.locator('#workspace-shell')).toHaveClass(/collapsed/);
  await expect(page.locator('#nearby-note')).toBeVisible();
  await page.locator('[data-job-plane]').first().click();
  await expect(page.locator('#detail-title')).not.toHaveText(/Planes above you|Nearest planes/);
});

test.describe('on a touch screen', () => {
  test.use({ hasTouch:true, isMobile:true, viewport:{ width:390, height:844 } });

  test('tapping a train opens one panel and no floating map card', async ({ page }) => {
    await page.locator('[data-layer-chip="train"]').click();
    const marker = page.locator('.marker-bubble.marker-train').first();
    await marker.evaluate(el => el.closest('.leaflet-marker-icon').dispatchEvent(new MouseEvent('mouseenter')));
    await marker.evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
    await expect(page.locator('#detail-title')).toContainText('London Express');
    await expect(page.locator('.activity-tooltip')).toHaveCount(0);
  });

  test('Post on X hands the phone share sheet the picture, the words and the link', async ({ page }) => {
    await page.addInitScript(() => {
      Object.defineProperty(Navigator.prototype, 'canShare', { configurable:true, value:data => Boolean(data?.files?.length) });
    });
    await page.route('**/api/share/**', route => route.fulfill({ json:{ near:'Near Milton Keynes', sensitive:false } }));
    await page.route('**/live/**/card.png?fit=post*', route => route.fulfill({ contentType:'image/jpeg', body:Buffer.from([0xff, 0xd8, 0xff, 0xd9]) }));
    await page.reload();
    await page.locator('[data-layer-chip="train"]').click();
    const cardLoaded = page.waitForResponse(response => response.url().includes('/card.png'));
    await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
    await cardLoaded;
    await page.waitForTimeout(50);
    await page.locator('#post-x').click();
    // The page's share sheet is the fixture's stand-in, which keeps what it was given.
    await expect.poll(() => page.evaluate(() => Boolean(window.__sharedPayload?.files))).toBe(true);
    const shared = await page.evaluate(() => ({ text:window.__sharedPayload.text, files:window.__sharedPayload.files.map(f => ({ name:f.name, type:f.type, size:f.size })) }));
    expect(shared.files).toEqual([expect.objectContaining({ type:'image/jpeg', size:4 })]);
    expect(shared.text).toMatch(/^🚆 Live now: .+\n\n#trainspotting https?:\/\/[^ ]+\/live\/train-live-1$/s);
    expect(shared.text).toContain('Near Milton Keynes');
  });
});

test('tapping a railway line lists the trains on that stretch in order', async ({ page }) => {
  await page.route(url => new URL(url).pathname === '/api/rail/line', route => route.fulfill({ json:{
    found:true, from:'MILTON KEYNES CENTRAL', to:'Northampton', length_km:24.6,
    points:[[52.03,-0.77],[52.23,-0.9]],
    trains:[
      { id:'train-live-1', name:'1A23', destination:'Manchester Piccadilly', operator:'Fixture Rail', delay_minutes:12, cancelled:false, along_km:3.1 },
      { id:'train-other', name:'2N40', destination:'Northampton', operator:'Fixture Rail', delay_minutes:0, cancelled:false, along_km:9.4 },
    ],
  } }));
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-rail-lines', /[1-9]/);
  await page.locator('#map').evaluate(element=>element.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await expect(page.locator('#detail-title')).toHaveText('Milton Keynes Central – Northampton');
  await expect(page.locator('#detail-subtitle')).toContainText('2 trains on this line');
  await expect(page.locator('.line-train strong')).toHaveText(['1A23','2N40']);
  await expect(page.locator('.line-train').first()).toContainText('12 min late');
  await expect(page.locator('.line-train').nth(1)).toContainText('On time');
  await expect(page.locator('#map')).toHaveAttribute('data-rail-line-view','2');
  await page.locator('[data-line-train="train-live-1"]').click();
  await expect(page.locator('#detail-title')).not.toHaveText('Milton Keynes Central – Northampton');
  await expect(page.locator('#map')).not.toHaveAttribute('data-rail-line-view', /./);
});

test('a second row under the chips offers options for the layer switched on last', async ({ page }) => {
  const row = page.locator('#sub-chips');
  await expect(row).toBeHidden();
  await page.locator('[data-layer-chip="train"]').click();
  await expect(row).toBeVisible();
  await expect(row.locator('.sub-chip:visible')).toHaveText(['Late only','Track sections','Line status','Nearest station']);
  // Late only hides trains that are on time (the fixture trains have no delay).
  await expect(page.locator('.marker-wrap-train').first()).toBeAttached();
  await row.locator('[data-late-only]').click();
  await expect(row.locator('[data-late-only]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('.marker-wrap-train')).toHaveCount(0);
  await row.locator('[data-late-only]').click();
  await expect(page.locator('.marker-wrap-train').first()).toBeAttached();
  // Switching buses on shows the bus options; aircraft and roads have theirs.
  await page.locator('[data-layer-chip="bus"]').click();
  await expect(row.locator('.sub-chip:visible')).toHaveText(['Next bus','Bus stops','Disruptions']);
  await row.locator('[data-sub-action="bus-disruptions"]').click();
  await expect(page.locator('#detail-title')).toHaveText('Bus disruptions');
  await expect(page.locator('#detail-subtitle')).toHaveText('1 in this area');
  await expect(page.locator('[data-bus-disruption="bods-sx:fixture-closure"]')).toContainText('Bus stop closed');
  await expect(page.locator('[data-bus-disruption="bods-sx:fixture-closure"]')).toContainText('Queens Road · Until 18:00');
  await page.locator('[data-layer-chip="aircraft"]').click();
  await expect(row.locator('.sub-chip:visible')).toHaveText(['Above me','Airports','Military']);
  // Military is a shortcut for the same filter in the Filter drawer.
  await row.locator('[data-sub-action="military"]').click();
  await expect(row.locator('[data-sub-action="military"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('Military');
  await expect(page.locator('#aircraft-drawer-count')).toHaveText('1');
  await row.locator('[data-sub-action="military"]').click();
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('Filter');
  await expect(page.locator('#aircraft-drawer-count')).toBeHidden();
  // The less-used tools are in the Filter drawer instead.
  await page.locator('#aircraft-drawer-tab').click();
  await expect(page.locator('#aircraft-drawer .drawer-more button:visible')).toHaveText(['Trains near me','Point at the sky','Camera view']);
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('[data-layer-chip="road"]').click();
  await expect(row.locator('.sub-chip:visible')).toHaveText(['Closures','New','My journey']);
  // Turning the latest layer off falls back to another one that is still on.
  await page.locator('[data-layer-chip="road"]').click();
  await expect(row.locator('.sub-chip:visible').first()).toHaveText('Late only');
  for (const type of ['train','bus','aircraft']) await page.locator(`[data-layer-chip="${type}"]`).click();
  await expect(row).toBeHidden();
});

test('on a phone the option row sits just under the layer chips', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.locator('[data-layer-chip="train"]').click();
  const chips = await page.locator('.layer-chips').boundingBox();
  const sub = await page.locator('#sub-chips').boundingBox();
  expect(sub.y).toBeGreaterThanOrEqual(chips.y + chips.height);
  expect(sub.y - (chips.y + chips.height)).toBeLessThan(16);
});

test('Late only also shows the stretches where trains are running late', async ({ page }) => {
  await expect(page.locator('#sub-chips [data-late-only]')).toBeHidden();
  await page.locator('[data-layer-chip="train"]').click();
  await page.locator('#sub-chips [data-late-only]').click();
  await expect(page.locator('#sub-chips [data-late-only]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('#detail-title')).toHaveText('Delays now');
  await expect(page.locator('.delay-spot')).toHaveCount(2);
  await expect(page.locator('.delay-spot').first()).toContainText('Milton Keynes Central – Northampton');
  await expect(page.locator('.delay-spot').first()).toContainText('3 late, about 18 min · 1 cancelled');
  await expect(page.locator('#map')).toHaveAttribute('data-delay-hotspots','2');
  await page.locator('[data-layer-chip="train"]').click();
  await expect(page.locator('#sub-chips [data-late-only]')).toBeHidden();
  await expect(page.locator('#map')).not.toHaveAttribute('data-delay-hotspots', /./);
});

test('station boards strike out cancelled trains and flag platform changes', async ({ page }) => {
  await page.route('**/api/places/rail*MKC/board*', route => route.fulfill({ json:{ board:{ mode:'network_rail', departures:[
    { scheduled:'10:14', expected:'10:14', destination:'Manchester Piccadilly', platform:'4', status:'Cancelled', cancelled:true, headcode:'1A23', train_uid:'C12345', service_date:'2026-10-05' },
    { scheduled:'10:32', expected:'10:32', destination:'Birmingham New Street', platform:'5', booked_platform:'2', platform_changed:true, status:'Scheduled', headcode:'1Z80', train_uid:'C99999', service_date:'2026-10-05' },
  ], arrivals:[] } } }));
  await page.locator('#station-boards').click();
  const cancelled = page.locator('#detail-placeboard .board-row').first();
  await expect(cancelled).toHaveClass(/is-cancelled/);
  await expect(cancelled.locator('.board-status')).toHaveText('Cancelled');
  await expect(page.locator('#detail-placeboard .platform-changed')).toHaveText('Platform 5 (was 2)');
});

test('a cancelled train is drawn struck through and says so', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'train-live-1');
    const cancelled = { ...first, id:'train-cancelled', name:'1K40', delay_minutes:9, cancelled_at:new Date().toISOString(), lat:52.3, lon:-1.2 };
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[cancelled], stream:{ ...window.__fixtureSnapshot.stream, selected_types:['train'] } }) });
  });
  await expect(page.locator('.marker-bubble.marker-train.is-cancelled')).toHaveCount(1);
  await expect(page.locator('.marker-bubble.marker-train.is-cancelled .train-punctuality')).toHaveCount(0);
});

test('a moving aircraft glides to its new position instead of being redrawn', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await waitForViewportRequestsToSettle(page);
  // The fixture clock is frozen; planes now move between reports as time
  // passes, so each report comes 10 s after the last and time then moves on.
  const move = step => page.evaluate(step => {
    const base = Date.parse('2026-10-05T10:01:00Z') + step * 10000;
    Date.now = () => base;
    const next = structuredClone(window.__fixtureSnapshot);
    for (const row of next.activities.filter(item => ['aircraft','sar'].includes(item.type))) {
      row.lat += 0.05 * step; row.lon += 0.05 * step; row.last_updated = new Date(base).toISOString();
    }
    window.__fixtureSocket.onmessage({ data: JSON.stringify(next) });
    setTimeout(() => { Date.now = () => base + 6000; }, 50);
  }, step);
  await move(1);
  await expect.poll(() => page.evaluate(() => window.__leafletStats.markerMoves)).toBeGreaterThan(0);
  await page.waitForTimeout(1200);
  const before = await page.evaluate(() => ({ moves: window.__leafletStats.markerMoves, icons: window.__leafletStats.markerIconUpdates }));
  await move(2);
  await expect.poll(() => page.evaluate(() => window.__leafletStats.markerMoves)).toBeGreaterThan(before.moves);
  await page.waitForTimeout(1200);
  expect(await page.evaluate(() => window.__leafletStats.markerIconUpdates)).toBe(before.icons);
});

test('the nearby limit is a small pill that can be closed from the map', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  await page.locator('[data-job="planes"]').click();
  const pill = page.locator('#nearby-note');
  await expect(pill).toBeVisible();
  await expect(pill).toHaveText(/Aircraft within 25 miles of you/);
  await expect(pill).not.toContainText('live matches');
  const box = await pill.boundingBox();
  expect(box.height).toBeLessThan(48);
  await pill.locator('.nearby-note-close').click();
  await expect(pill).toBeHidden();
  await expect(page.locator('#overhead-now')).not.toHaveClass(/active/);
});

test('the stop list opens at the stop before the train and can show earlier stops', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{
    available:true, runs:[{ headcode:'1A23', origin:'London Euston', destination:'Manchester Piccadilly', calling_points:[
      { name:'London Euston', scheduled:'10:00', state:'passed' },
      { name:'Watford Junction', scheduled:'10:15', state:'passed' },
      { name:'Milton Keynes Central', scheduled:'10:35', state:'passed' },
      { name:'Rugby', scheduled:'10:55', state:'passed' },
      { name:'Stoke-on-Trent', scheduled:'11:40', expected:'11:44', state:'next' },
      { name:'Manchester Piccadilly', scheduled:'12:10', expected:'12:14', state:'upcoming' },
    ] }] } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const list = page.locator('#detail-intelligence .train-full-route');
  await expect(list.locator('[data-show-earlier]')).toHaveText('Show 3 earlier stops');
  await expect(list.locator('li:visible strong')).toHaveText(['Rugby','Stoke-on-Trent','Manchester Piccadilly']);
  await expect(list.locator('.train-here')).toBeVisible();
  await list.locator('[data-show-earlier]').click();
  await expect(list.locator('li:visible strong')).toHaveText(['London Euston','Watford Junction','Milton Keynes Central','Rugby','Stoke-on-Trent','Manchester Piccadilly']);
  await expect(list.locator('[data-show-earlier]')).toHaveText('Hide earlier stops');
});

test('a train status sits in one compact row of chips', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'train-live-1');
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[{ ...first, delay_minutes:12, next_location:'Rugby' }] }) });
  });
  // The update is drawn on the next animation frame: wait for it.
  await expect(page.locator('.marker-bubble.marker-train')).toHaveCount(1);
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const status = page.locator('#detail-fields [data-field="Status"]');
  await expect(status).toHaveText(/12 min late/);
  await expect(status).toHaveAttribute('data-tone','bad');
  const box = await page.locator('#detail-fields').boundingBox();
  expect(box.height).toBeLessThan(44);
});

test('an open page reloads itself when a newer version is published', async ({ page }) => {
  let loads = 0;
  page.on('load', () => { loads += 1; });
  const fs = require('fs');
  const html = fs.readFileSync(require('path').join(__dirname, '..', 'app/static/index.html'), 'utf8');
  await page.route(url => new URL(url).pathname === '/', route => route.fulfill({ contentType:'text/html', body: html.replace(/app\.js\?v=\d+/, 'app.js?v=99999') }));
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await expect.poll(() => loads).toBeGreaterThan(0);
});

test('trains near you is one tap and lists what is passing', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await page.locator('[data-job="trains"]').click();
  await expect(page.locator('#detail-title')).toHaveText('Trains near you');
  await expect(page.locator('[data-line-train="train-live-1"]')).toContainText('400 m away');
  await expect(page.locator('[data-line-train="train-live-1"]')).toContainText('6 min late');
  await expect(page.locator('[data-layer-toggle="train"]')).toHaveAttribute('aria-pressed','true');
  await page.locator('[data-line-train="train-live-1"]').click();
  await expect(page.locator('#detail-title')).not.toHaveText('Trains near you');
});

test('my journey is remembered and runs again in one tap', async ({ page }) => {
  await page.locator('[data-job="journey"]').click();
  await page.locator('#journey-origin').fill('Milton Keynes');
  await page.locator('#journey-destination').fill('London');
  await page.locator('#journey-submit').click();
  await expect(page.locator('#journey-results .journey-issue-summary')).toContainText('1 incident on this route');
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.locator('[data-job="journey"]').click();
  await expect(page.locator('#journey-destination')).toHaveValue('London');
  await expect(page.locator('#journey-results .journey-issue-summary')).toContainText('1 incident on this route');
});

test('a late train says where the delay built up', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { detail:{ available:true, runs:[{ headcode:'1A23',
    delay_explanation:{ late:12, grew_by:8, between:['RUGBY','Nuneaton'], others_late:3 },
    calling_points:[{ name:'Rugby', scheduled:'10:00', state:'passed' },{ name:'Nuneaton', scheduled:'10:15', expected:'10:27', state:'next' }] }] } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const why = page.locator('.delay-why');
  await expect(why).toContainText('12 min late.');
  await expect(why).toContainText('Most of it (8 min) was lost between Rugby and Nuneaton.');
  await expect(why).toContainText('3 other trains nearby are late too');
});

test('light aircraft and business jets are not mistaken for military types', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'aircraft-live-1');
    const plane = (id, name, model, code, lat) => ({ ...first, id, name, vehicle_ref:name, aircraft_model:model, aircraft_type_code:code, subtitle:`${name} • ${code}`, lat, cool_category:null, cool_score:0, cool_label:null });
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[
      plane('ac-c172','GBJXZ','','C172',52.1), plane('ac-f150','GAVGE','','F150',52.3), plane('ac-hawker','GOMHC','Hawker 800XP','H25B',52.5),
    ] }) });
  });
  await expect(page.locator('.aerial-map-marker')).toHaveCount(3);
  await expect(page.locator('.aerial-map-marker').filter({ hasText:'C-17' })).toHaveCount(0);
  await expect(page.locator('.aerial-map-marker').filter({ hasText:'CESSNA 172' })).toHaveClass(/aircraft-shape-propeller/);
  await expect(page.locator('.aircraft-shape-fastjet')).toHaveCount(0);
  await expect(page.locator('.aircraft-shape-heavy')).toHaveCount(0);
});

test('an incident says what it means for a driver, not the feed wording', async ({ page }) => {
  await page.locator('[data-layer-toggle="road"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const crash = { kind:'event', id:'nh:crash1', type:'incident', name:'M1 — accident', subtitle:'raw', lat:52.05, lon:-0.75,
      category:'Unplanned road incident / disruption', status:'Active', road:'M1', source:'National Highways', source_id:'crash1',
      last_updated:new Date().toISOString(), position_method:'static', position_label:'x',
      impact:{ title:'Crash · M1', what:'Crash', where:'M1 northbound between J14 and J15', impact:'2 lanes closed · Delays of about 20 min',
        when:'Started 25 min ago', why:null, note:'Two vehicles involved. Recovery on scene.', active:true, rank:4 } };
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[crash], stream:{ ...window.__fixtureSnapshot.stream, selected_types:['incident'] } }) });
  });
  // The update is drawn on the next animation frame: wait for it.
  await expect(page.locator('#map')).toHaveAttribute('data-activity-count', '1');
  await page.locator('.marker-bubble.marker-incident').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toHaveText('Crash · M1');
  await expect(page.locator('#detail-subtitle')).toHaveText('M1 northbound between J14 and J15');
  await expect(page.locator('#detail-fields [data-field="Impact"]')).toContainText('Delays of about 20 min');
  await expect(page.locator('#detail-fields [data-field="Impact"]')).toHaveAttribute('data-tone','bad');
  await expect(page.locator('#detail-fields [data-field="When"]')).toContainText('Started 25 min ago');
  await expect(page.locator('.traffic-note')).toContainText('Recovery on scene');
  await expect(page.locator('#detail-panel')).not.toContainText('Unplanned road incident / disruption');
});

test('a selected bus shows its route on the map and no stop codes', async ({ page }) => {
  await page.locator('[data-layer-toggle="bus"]').click();
  await page.locator('.marker-bubble.marker-bus').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-intelligence .bus-stops')).toBeVisible();
  await expect(page.locator('#map')).toHaveAttribute('data-bus-route-stops','3');
  await expect(page.locator('#map')).toHaveAttribute('data-bus-route-geometry','gtfs-shape');
  await expect(page.locator('#detail-intelligence')).not.toContainText('leidtgwt');
  await expect(page.locator('#detail-intelligence')).toContainText('10:06');
  await expect(page.locator('#map')).toHaveAttribute('data-map-context','bus');      // street map for buses
  // Closing the panel closes the route with it, so stale geometry is never
  // left behind on the map.
  await page.locator('#detail-close').click();
  await expect(page.locator('#map')).not.toHaveAttribute('data-bus-route-stops', /./);
  await expect(page.locator('#map')).not.toHaveAttribute('data-bus-route-kept', /./);
  // Buses can still be switched off and on without retaining old geometry.
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('#map')).not.toHaveAttribute('data-bus-route-stops', /./);
  await page.locator('[data-layer-toggle="bus"]').click();
  await page.locator('.marker-bubble.marker-bus').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#map')).toHaveAttribute('data-bus-route-stops','3');
  await page.locator('#detail-close').click();
  await expect(page.locator('#map')).not.toHaveAttribute('data-bus-route-stops', /./);
  await expect(page.locator('#map')).not.toHaveAttribute('data-bus-route-kept', /./);
  await expect(page.locator('#map')).not.toHaveAttribute('data-bus-route-geometry', /./);
});

test('a bus shows where it is going and its via under its icon', async ({ page }) => {
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('.marker-bus').first()).toBeVisible();
  await page.evaluate(() => {
    const bus = window.__fixtureSnapshot.activities.find(row => row.id === 'bus-live-7');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{ upsert:[{...bus,id:'bus:ARBB:4',name:'Bus 4',route:'4',destination:"St Margaret's Bus Station",via:'Blaby',lat:Number(bus.lat)+0.01,last_updated:'2026-10-05T10:02:00Z'}], remove:[] },
      stream:{transport:'delta',upserts:1,removals:0,selected_types:['bus']},
      sources:window.__fixtureSnapshot.sources, summary:window.__fixtureSnapshot.summary,
    })});
  });
  const tag = page.locator('.bus-route-tag', { hasText: 'via Blaby' });
  await expect(tag).toHaveCount(1);
  await expect(tag.locator('.bus-destination')).toHaveText("St Margaret's via Blaby");
  // A bare "Bus Station" or "Co-operative" says which town.
  await page.evaluate(() => {
    const bus = window.__fixtureSnapshot.activities.find(row => row.id === 'bus-live-7');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{ upsert:[
        {...bus,id:'bus:AMID:71',name:'Bus 7',route:'7',destination:'Bus Station',destination_town:'Hinckley',lat:Number(bus.lat)+0.02,last_updated:'2026-10-05T10:02:00Z'},
        {...bus,id:'bus:AMID:72',name:'Bus 7',route:'7',destination:'Co-operative',destination_town:'Hinckley',lat:Number(bus.lat)+0.03,last_updated:'2026-10-05T10:02:00Z'}], remove:[] },
      stream:{transport:'delta',upserts:2,removals:0,selected_types:['bus']},
      sources:window.__fixtureSnapshot.sources, summary:window.__fixtureSnapshot.summary,
    })});
  });
  await expect(page.locator('.bus-destination', { hasText: 'Hinckley Bus Station' })).toHaveCount(1);
  await expect(page.locator('.bus-destination', { hasText: 'Co-operative, Hinckley' })).toHaveCount(1);
});

test('quick-answer lists never show a previous station board underneath', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await page.locator('[data-job="bus"]').click();
  await expect(page.locator('#detail-placeboard')).toContainText('City Centre');
  await page.locator('[data-job="trains"]').click();
  await expect(page.locator('#detail-title')).toHaveText('Trains near you');
  await expect(page.locator('#detail-placeboard')).toBeHidden();
});

test('common civil helicopters such as the Robinson R44 get the helicopter icon', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'aircraft-live-1');
    const heli = (id, name, code, lat) => ({ ...first, id, name, vehicle_ref:name, aircraft_model:'', aircraft_type_code:code, subtitle:`${name} • ${code}`, lat, cool_category:null, cool_score:0, cool_label:null });
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[heli('h1','G-INDX','R44',52.1), heli('h2','G-HEMS','EC35',52.3), heli('h3','G-CABI','G2CA',52.5)] }) });
  });
  await expect(page.locator('.aerial-map-marker')).toHaveCount(3);
  await expect(page.locator('.aircraft-shape-helicopter')).toHaveCount(3);
});

test('an everyday train is drawn, not shown in an example photo', async ({ page }) => {
  let mediaCalls = 0;
  await page.route('**/api/activity/train-live-1/media', route => { mediaCalls += 1; return route.fulfill({ json:{ ok:true, title:'GWR 800 004 at Reading.jpg', thumbnail_url:'https://upload.wikimedia.org/fixture-gwr.jpg' } }); });
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-wrap-train .marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).not.toHaveText('Nothing selected');
  await page.waitForTimeout(800);
  await expect(page.locator('#detail-photo img')).toHaveCount(0);
  expect(mediaCalls).toBe(0);
});

test('an aircraft gets one stable exact Planespotters photo in one request', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  const asked = [];
  await page.route('**/api/activity/**/media**', route => { asked.push(route.request().url()); return route.fulfill({ json:{ ok:true, title:'Aircraft photo', thumbnail_url:'https://t.plnspttrs.net/fixture-exact.jpg', thumbnail_width:420, thumbnail_height:280, page_url:'https://www.planespotters.net/photo/123/example?utm_source=api', artist:'© A Spotter', license:'linked thumbnail', source:'Planespotters.net', match_kind:'exact_airframe' } }); });
  await page.locator('[data-job="planes"]').click();
  await page.locator('[data-job-plane]').first().click();
  const photo=page.locator('#detail-photo img');
  await expect(photo).toBeVisible();
  await expect(photo).toHaveAttribute('src','https://t.plnspttrs.net/fixture-exact.jpg');
  await page.waitForTimeout(1200);
  await expect(photo).toHaveAttribute('src','https://t.plnspttrs.net/fixture-exact.jpg');
  await expect(page.locator('#detail-photo')).toContainText('© A Spotter');
  expect(asked.length).toBe(1);
  expect(asked[0]).toContain('kind=aircraft');
});

test('roadworks are coloured by how serious they are, new ones pulse, closures run along the road', async ({ page }) => {
  await page.locator('[data-layer-toggle="road"]').evaluate(el => el.click());
  await page.evaluate(() => window.__stubMap.setZoom(11));
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const snapshot = JSON.parse(JSON.stringify(window.__fixtureSnapshot));
    const now = new Date().toISOString(), old = new Date(Date.now() - 5 * 3600e3).toISOString();
    const road = (id, level, extra) => ({ id, kind:'event', type:'road', name:`${id} works`, road:'M1', lat:52.05, lon:-0.75,
      position_method:'static', source:'National Highways', last_updated:now, first_seen:old,
      impact:{ title:'Lane closure · M1', what:'Lane closure', level, active:level!=='planned', rank:{severe:3,major:2,minor:1,planned:0}[level], worth_showing:true }, ...extra });
    snapshot.activities.push(
      road('nh:closed', 'severe', { lat:52.06, details:{ line:[[52.06,-0.76],[52.07,-0.75],[52.08,-0.74]] } }),
      road('nh:lanes', 'major', { lat:52.10, first_seen:now }),
      road('nh:tonight', 'planned', { lat:52.14 }));
    window.__fixtureSocket.onmessage({ data: JSON.stringify(snapshot) });
  });
  await expect(page.locator('.marker-road.sev-severe')).toHaveCount(1);
  await expect(page.locator('.marker-road.sev-major.is-new')).toHaveCount(1);       // appeared in the last hour
  await expect(page.locator('.marker-road.sev-planned')).toHaveCount(0);            // the default is what is happening now
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('#aircraft-drawer button[data-map-filter="road:all"]').click();
  await expect(page.locator('.marker-road.sev-planned:not(.is-new)')).toHaveCount(1);
  await expect(page.locator('.leaflet-path.event-line.sev-severe')).toHaveCount(1);  // drawn along the road
});

test('the worst roadworks, incidents and floods in view lead a card that opens to the top three', async ({ page }) => {
  await page.locator('[data-layer-toggle="road"]').evaluate(el => el.click());          // roadworks and incidents
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const snapshot = JSON.parse(JSON.stringify(window.__fixtureSnapshot));
    const now = new Date().toISOString(), old = new Date(Date.now() - 5 * 3600e3).toISOString();
    const ev = (id, type, what, level, extra) => ({ id, kind:'event', type, name:id, road:'M1', lat:52.05, lon:-0.75, position_method:'static',
      source:'National Highways', last_updated:now, first_seen:old,
      impact:{ title:`${what} · M1`, what, where:'M1 northbound J14 to J15', when:'Until 06:00', level, active:level!=='planned', worth_showing:true }, ...extra });
    snapshot.activities = snapshot.activities.filter(a => a.kind !== 'event').concat([
      ev('nh:lanes', 'road', 'Lane closure', 'major'),
      ev('nh:closed', 'road', 'Road closed', 'severe'),
      ev('nh:crash', 'incident', 'Crash', 'severe', { first_seen: now }),
      ev('nh:tonight', 'road', 'Lane closure', 'planned'),
    ]);
    window.__fixtureSocket.onmessage({ data: JSON.stringify(snapshot) });
  });
  const brief = page.locator('#event-brief');
  await expect(brief).toHaveClass(/sev-severe/);
  // Worst first; among equals, the new one first.
  await expect(brief.locator('.event-brief-head')).toContainText('1 crash, 1 road closure, 1 lane closure in view');   // tonight's works wait
  await expect(brief.locator('.event-brief-head')).toContainText('1 new');
  await brief.locator('[data-event-brief-toggle]').click();
  await expect(brief.locator('.event-brief-row')).toHaveCount(3);
  await expect(brief.locator('.event-brief-row').first()).toContainText('Crash · M1');
  await expect(brief.locator('.event-brief-row').first().locator('em')).toHaveText('New');
  await expect(brief.locator('.event-brief-row').nth(1)).toContainText('M1 northbound J14 to J15 · Until 06:00');
  await brief.locator('.event-brief-row').first().click();
  await expect(page.locator('#detail-title')).toBeVisible();
  await expect(brief).toHaveClass(/hidden/);                                                   // steps aside while open
});

test('a roadworks panel leads with how serious it is and how long it has left, and can be saved', async ({ page }) => {
  // Every layer first: switching one makes the fixture feed resend its own snapshot.
  await page.locator('[data-layer-toggle="road"]').evaluate(el => el.click());
  await page.locator('[data-layer-toggle="flood"]').evaluate(el => { if (el.getAttribute('aria-pressed') !== 'true') el.click(); });
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const snapshot = JSON.parse(JSON.stringify(window.__fixtureSnapshot));
    const t = h => new Date(Date.now() + h * 3600e3).toISOString();
    snapshot.activities.push({ id:'nh:shut', kind:'event', type:'road', name:'M1 closed', road:'M1', lat:52.05, lon:-0.75,
      position_method:'static', source:'National Highways', last_updated:t(0), first_seen:t(-0.25),
      impact:{ title:'Road closed · M1', what:'Road closed', where:'M1 southbound J15 to J14', when:'Until 06:00', level:'severe', active:true, rank:3,
               starts_at:t(-1), ends_at:t(3), worth_showing:true } });
    snapshot.activities.push({ id:'ea:flood-1', kind:'event', type:'flood', name:'River Soar at Leicester', severity:'Flood warning',
      lat:52.62, lon:-1.14, position_method:'static', source:'Environment Agency', last_updated:t(0), first_seen:t(-10) });
    window.__fixtureSocket.onmessage({ data: JSON.stringify(snapshot) });
  });
  await page.locator('.marker-road.sev-severe').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const hero = page.locator('#detail-insight .event-hero.sev-severe');
  await expect(hero).toContainText('Road closed now');
  await expect(hero).toContainText('Clears in 3 h');
  await expect(hero).toContainText('Reported 15 min ago');
  await expect(hero.locator('em')).toHaveText('New');
  await expect(hero.locator('.event-hero-bar b')).toHaveAttribute('style', /width:2[45]%/);   // an hour into four
  await expect(page.locator('#follow')).toBeVisible();
  // A flood says what its warning level means, in the Environment Agency's words.
  await page.locator('#detail-close').click();
  await page.locator('.marker-flood.sev-major').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-insight .event-hero.sev-major')).toContainText('Flood warning');
  await expect(page.locator('#detail-insight .event-hero')).toContainText('Flooding is expected. Act now');
});

test('Roads narrows to closures, crashes, roadworks, what is coming, what is new, motorways or buses', async ({ page }) => {
  await page.locator('[data-layer-chip="road"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const now = new Date().toISOString(), old = new Date(Date.now() - 5 * 3600e3).toISOString();
    const ev = (id, type, road, source, impact, extra) => ({ id, kind:'event', type, name:id, road, lat:52.05, lon:-0.75, position_method:'static',
      source, last_updated:now, first_seen:old, impact:{ worth_showing:true, active:true, ...impact }, ...extra });
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[
      ev('closed', 'road', 'M1', 'National Highways', { what:'Road closed', level:'severe' }),
      ev('lanes', 'road', 'A14', 'National Highways', { what:'Lane closure', level:'major' }, { first_seen:now }),
      ev('crash', 'incident', 'M6', 'National Highways', { what:'Crash', level:'severe' }),
      ev('stop', 'incident', null, 'BODS', { what:'Bus stop closed', level:'minor' }, { details:{ bus_disruption:true } }),
      ev('local', 'road', 'B4114', 'Street Manager', { what:'Temporary traffic lights', level:'minor' }),
      ev('tonight', 'road', 'M1', 'National Highways', { what:'Lane closure', level:'planned', active:false, starts_soon:true }),
    ] }) });
  });
  const count = () => page.locator('#map').getAttribute('data-activity-count');
  await expect.poll(count).toBe('5');                                     // happening now
  const row = page.locator('#sub-chips');
  await row.locator('[data-road-filter="closures"]').click();
  await expect.poll(count).toBe('1');
  await expect(row.locator('[data-road-filter="closures"]')).toHaveAttribute('aria-pressed', 'true');
  await row.locator('[data-road-filter="new"]').click();
  await expect.poll(count).toBe('1');                                     // the lane closure, reported just now
  await row.locator('[data-road-filter="new"]').click();
  await expect.poll(count).toBe('5');
  await page.locator('#aircraft-drawer-tab').click();
  const pick = async (filter, expected) => { await page.locator(`#aircraft-drawer button[data-map-filter="road:${filter}"]`).click(); await expect.poll(count).toBe(expected); };
  await pick('crashes', '1');
  await pick('works', '4');
  await pick('soon', '1');
  await pick('motorways', '4');                                           // M1, A14, M6, M1 tonight
  await pick('bus', '1');
  await pick('all', '6');
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('All dates');
});

test('a photo search that fails says so and keeps the Planespotters link', async ({ page }) => {
  // It used to spin for eight seconds and then leave nothing at all.
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  await page.route('**/api/activity/**/media**', route => route.fulfill({ status:429, json:{ detail:'Too many requests' } }));
  await page.locator('[data-job="planes"]').click();
  await page.locator('[data-job-plane]').first().click();
  const box=page.locator('#detail-photo');
  await expect(box).toContainText('Photo search did not finish');
  await expect(box.locator('a[href^="https://www.planespotters.net/hex/"]')).toBeVisible();
  await page.waitForTimeout(1500);
  await expect(box).toContainText('Photo search did not finish');       // no spinner coming back
});

test('saving a train turns phone alerts on for it, with a test alert to prove it', async ({ page }) => {
  const posted = [];
  await page.route('**/api/alerts/subscribe', route => { posted.push(route.request().postDataJSON()); return route.fulfill({ json:{ ok:true } }); });
  let tests = 0;
  await page.route('**/api/alerts/test', route => { tests += 1; return route.fulfill({ json:{ ok:true } }); });
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-wrap-train .marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await page.locator('#follow').click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0].preferences.mode).toBe('trains-only');
  await expect(page.locator('#watch-toast')).toContainText('Your phone will tell you');
  await page.locator('[data-workspace="live"]').click();
  await expect(page.locator('#commute-alert-state')).toHaveText('ON');
  await expect(page.locator('#commute-alert-summary')).toContainText('Your saved trains: late, cancelled, platform or formation changes');
  await page.locator('#commute-alert-test').click();
  await expect.poll(() => tests).toBe(1);
});

test('a Special train says why it is special, and there is one Share button', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const snapshot = JSON.parse(JSON.stringify(window.__fixtureSnapshot));
    const train = snapshot.activities.find(row => row.id === 'train-live-1');
    Object.assign(train, { headcode:'1Z64', name:'1Z64', cool_score:72, cool_candidate:true, cool_badge:'SPECIAL', cool_subtype:'special-passenger', cool_category:'rail', cool_explanation:'Special passenger train.' });
    window.__fixtureSocket.onmessage({ data: JSON.stringify(snapshot) });
  });
  await page.locator('.marker-wrap-train .marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-operator')).toContainText('1Z64');        // the code is on the operator line, the heading is the route
  await expect(page.locator('.special-why')).toContainText('a Z in the headcode marks a one-off working');
  await expect(page.locator('.detail-actions button:visible', { hasText: /^Share$/ })).toHaveCount(1);
});

test('saved stations and trains are answered at the top of the Map panel', async ({ page }) => {
  await expect(page.locator('#yours')).toBeHidden();
  await page.route('**/api/trains/status**', route => route.fulfill({ json:{ trains:[
    { found:true, id:'nr:1L56', name:'1L56', destination:'CAMBRIDGE', cancelled:false, arrived:false, delay_minutes:16, platform:'4', platform_changed:true, booked_platform:'2', alerts:[] },
    { found:false },
  ] } }));
  await page.evaluate(() => localStorage.setItem('ukRadarFollowed', JSON.stringify(['nr:1L56','nr:9Z99'])));
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout: 5000 });
  const train = page.locator('[data-yours-train="nr:1L56"]');
  await expect(train.locator('strong')).toHaveText('1L56 to Cambridge');
  await expect(train.locator('small')).toHaveText('16 min late · now platform 4');
  await expect(train.locator('small')).toHaveClass(/is-late/);
  await expect(page.locator('[data-yours-train]')).toHaveCount(1);
  // Saving a station adds its next departure.
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  const station = page.locator('[data-yours-place]').first();
  await expect(station.locator('strong')).toHaveText('Milton Keynes Central');
  await expect(station.locator('small')).toContainText('10:14 Manchester Piccadilly · Plat 4 · On time · then 10:32');
  await page.locator('#detail-close').click();
  await station.click();
  await expect(page.locator('#detail-title')).toContainText('Milton Keynes Central');
});

test('on a phone the app opens with your saved things showing, not a bare map', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.reload();
  await expect(page.locator('#workspace-shell')).toHaveClass(/collapsed/);
  await page.route('**/api/trains/status**', route => route.fulfill({ json:{ trains:[{ found:true, id:'nr:1L56', name:'1L56', destination:'CAMBRIDGE', cancelled:true, arrived:false, delay_minutes:null, alerts:[] }] } }));
  await page.evaluate(() => localStorage.setItem('ukRadarFollowed', JSON.stringify(['nr:1L56'])));
  await page.reload();
  await expect(page.locator('#workspace-shell')).not.toHaveClass(/collapsed/);
  await expect(page.locator('[data-yours-train] small')).toHaveText('Cancelled');
  await expect(page.locator('#yours')).toBeInViewport();
});

test('Line status grades every operator and opens its late trains', async ({ page }) => {
  await page.route('**/api/rail/status', route => route.fulfill({ json:{ operators:[
    { operator:'Northern', status:'severe', label:'Severe delays', running:10, late:5, cancelled:1, average_delay:25, worst:[{ id:'train-live-1', name:'1A23', destination:'LEEDS', delay_minutes:31 }] },
    { operator:'Southern', status:'good', label:'Good service', running:10, late:0, cancelled:0, average_delay:0, worst:[] },
  ] } }));
  await page.locator('[data-layer-chip="train"]').click();
  await page.locator('[data-sub-action="line-status"]').click();
  await expect(page.locator('#detail-title')).toHaveText('Line status');
  await expect(page.locator('#detail-subtitle')).toHaveText('1 operator with delays');
  const northern = page.locator('.line-status-row').first();
  await expect(northern).toContainText('Northern');
  await expect(northern).toContainText('5 of 10 late · about 25 min · 1 cancelled');
  await expect(northern).toContainText('Severe delays');
  await expect(northern.locator('.line-status-worst')).toBeHidden();
  await northern.locator('[data-line-operator]').click();
  await expect(northern.locator('.line-status-train')).toContainText('31 min late');
});

test('the line status board shares UK rail right now, and its page opens the board', async ({ page, context }) => {
  await context.route('https://x.com/**', route => route.fulfill({ body:'ok' }));
  await page.route('**/api/rail/status', route => route.fulfill({ json:{ operators:[
    { operator:'Northern', status:'severe', label:'Severe delays', running:20, late:12, cancelled:0, average_delay:25, worst:[] },
  ] } }));
  const post = '🚆 UK rail at 19:25: 40% of trains on time. Worst: Northern, 12 of 20 trains late. #UKRail #trainspotting';
  await page.route('**/api/rail/league', route => route.fulfill({ json:{ post, clock:'19:25' } }));
  const leagueLoaded = page.waitForResponse(response => response.url().includes('/api/rail/league'));
  await page.goto('/?view=line-status');                 // the "right now" page links here
  await expect(page.locator('#detail-title')).toHaveText('Line status');
  await expect(page.locator('[data-layer-toggle="train"]')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.league-share')).toContainText('UK rail right now');
  await leagueLoaded;
  const [xPost] = await Promise.all([page.waitForEvent('popup'), page.locator('[data-league-x]').click()]);
  await xPost.waitForURL(/x\.com/);
  const url = new URL(xPost.url());
  expect(url.searchParams.get('text')).toBe(post);
  expect(url.searchParams.get('url')).toMatch(/\/rail-now\?at=\d{12}$/);
  await xPost.close();
  await page.locator('[data-league-share]').click();
  await expect.poll(() => page.evaluate(() => window.__sharedPayload?.url || '')).toMatch(/\/rail-now\?at=\d{12}$/);
  expect(await page.evaluate(() => window.__sharedPayload.text)).toBe(post);
});

test('spotter alerts switch on from Discover with the place and distance', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.04,longitude:-0.76}});}}}));
  const posted = [];
  await page.route('**/api/alerts/subscribe', route => { posted.push(route.request().postDataJSON()); return route.fulfill({ json:{ ok:true } }); });
  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.spotter-fold > summary').click();          // set-up sits under the finds
  await expect(page.locator('#spotter-state')).toHaveText('OFF');
  await page.locator('#spotter-radius').selectOption('25');
  await page.locator('#spotter-toggle').click();
  await expect(page.locator('#spotter-state')).toHaveText('ON');
  expect(posted[0].preferences.spotter).toEqual({ lat:52.04, lon:-0.76, radius_miles:25, kinds:['steam','test','loco','military'] });
  // Unticking one updates what is watched straight away.
  await page.locator('[data-spotter-kind="military"]').uncheck();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1].preferences.spotter.kinds).toEqual(['steam','test','loco']);
  await expect(page.locator('#spotter-note')).toContainText('On within 25 miles');
  await page.locator('#spotter-toggle').click();
  await expect(page.locator('#spotter-state')).toHaveText('OFF');
  expect(posted[2].preferences.spotter).toBeNull();
});

test('a drive reads as a drive: time, distance and main roads, routes before the watch box', async ({ page }) => {
  await page.locator('[data-job="journey"]').click();
  await page.locator('#journey-origin').fill('Milton Keynes');
  await page.locator('#journey-destination').fill('London');
  await page.locator('#journey-submit').click();
  const results = page.locator('#journey-results');
  await expect(results.locator('.journey-result-head strong')).toHaveText('1 route');
  await expect(results.locator('.journey-note')).toContainText('Times use typical speeds');
  const card = results.locator('.journey-option').first();
  await expect(card.locator('.journey-option-head strong')).toHaveText('1 hr 6 min • 88.3 km');
  await expect(card).toContainText('via M1');
  await expect(card).toContainText('Busy roads add 3 min');
  await expect(card).not.toContainText('Direct');
  await expect(card.locator('.journey-legs')).toHaveCount(0);              // the one drive leg is the heading
  // Train sorting, "fewest changes" and the operator line are not for drives.
  await expect(results.locator('.journey-sort')).toHaveCount(0);
  await expect(results.locator('.journey-comparison')).toHaveCount(0);
  await expect(results.locator('.journey-truth')).toHaveCount(0);
  // The route first; the offer to watch it after.
  const order = await results.evaluate(box => [...box.children].map(child => child.className));
  expect(order.findIndex(name => name.includes('journey-options'))).toBeLessThan(order.findIndex(name => name.includes('journey-watch')));
});

test('a drive can be watched, so the phone warns before leaving', async ({ page }) => {
  const posted = [];
  await page.route('**/api/alerts/subscribe', route => { posted.push(route.request().postDataJSON()); return route.fulfill({ json:{ ok:true } }); });
  await page.locator('[data-job="journey"]').click();
  await page.locator('#journey-origin').fill('Milton Keynes');
  await page.locator('#journey-destination').fill('London');
  await page.locator('#journey-submit').click();
  await expect(page.locator('.journey-watch')).toContainText('Warn me before I leave');
  await page.locator('#journey-watch-time').fill('08:15');
  await page.locator('[data-journey-watch="on"]').click();
  await expect(page.locator('.journey-watch')).toContainText('Watching your drive to London');
  await expect(page.locator('.journey-watch')).toContainText('before 08:15');
  const journey = posted[0].preferences.journey;
  expect(journey.leave_minutes).toBe(495);
  expect(journey.points).toEqual([[52.034,-0.774],[51.8,-0.5],[51.528,-0.134]]);
  await page.locator('[data-journey-watch="off"]').click();
  await expect(page.locator('.journey-watch')).toContainText('Warn me before I leave');
  expect(posted[1].preferences.journey).toBeNull();
});

test('when to leave works out the minutes from where you are, walking or driving', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.54,longitude:-1.37}});}}}));
  const asked = [];
  await page.route('**/api/leave/estimate**', route => {
    const url = new URL(route.request().url());
    asked.push(url.searchParams.get('station'));
    const far = url.searchParams.get('station') === 'Stafford';
    return route.fulfill({ json: far
      ? { station:'Stafford', crs:'STA', km:62, walk_minutes:1075, drive_minutes:58, drive_source:'traffic', suggest:'drive', minutes:58 }
      : { station:'Nuneaton', crs:'NUN', km:1.2, walk_minutes:21, drive_minutes:9, drive_source:'estimate', suggest:'walk', minutes:21 } });
  });
  const pageNow = await page.evaluate(() => Date.now());               // the page's own (fixed) clock
  const soon = minutes => new Date(pageNow + minutes * 60000).toISOString();
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json:{ detail:{ available:true, runs:[{ headcode:'1A23',
    calling_points:[{ name:'Nuneaton', scheduled:soon(40), state:'next' },{ name:'Stafford', scheduled:soon(70) },{ name:'Crewe', scheduled:soon(95) }] }] } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-wrap-train .marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const plan = page.locator('details.leave-plan');
  await plan.locator('summary').click();
  // Close by: the walk is chosen and filled in.
  await expect(plan.locator('[data-leave-how="walk"]')).toHaveAttribute('aria-pressed', 'true');
  await expect(plan.locator('[data-leave-minutes]')).toHaveValue('21');
  await expect(plan.locator('.leave-estimate')).toContainText('1.2 km to Nuneaton');
  // The decision first: a 21 minute walk to a train in 40 minutes.
  await expect(plan.locator('[data-leave-decision]')).toHaveText(/^Leave in 1[89] min to catch the \d\d:\d\d from Nuneaton$/);
  await expect(plan.locator('summary')).toHaveText(/Leave in 1[89] min/);
  await plan.locator('[data-leave-how="drive"]').click();
  await expect(plan.locator('[data-leave-minutes]')).toHaveValue('9');
  // Another stop: worked out again; far away, so driving.
  await plan.locator('[data-leave-stop]').selectOption('1');
  await expect(plan.locator('[data-leave-minutes]')).toHaveValue('58');
  await expect(plan.locator('[data-leave-how="drive"]')).toHaveAttribute('aria-pressed', 'true');
  await expect(plan.locator('.leave-estimate')).toContainText('traffic expected when you set off');
  expect(asked).toEqual(['Nuneaton', 'Stafford']);
  // Typing a number still overrides it, and the decision follows.
  await plan.locator('[data-leave-minutes]').fill('45');
  await expect(plan.locator('[data-leave-how="drive"]')).toHaveAttribute('aria-pressed', 'false');
  await expect(plan.locator('[data-leave-decision]')).toHaveText(/^Leave in 2[45] min to catch the \d\d:\d\d from Stafford$/);
});

test('a train panel can tell you when to leave for it', async ({ page }) => {
  const posted = [];
  await page.route('**/api/alerts/subscribe', route => { posted.push(route.request().postDataJSON()); return route.fulfill({ json:{ ok:true } }); });
  const pageNow = await page.evaluate(() => Date.now());               // the page's own (fixed) clock
  const soon = minutes => new Date(pageNow + minutes * 60000).toISOString();
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json:{ detail:{ available:true, runs:[{ headcode:'1A23',
    calling_points:[{ name:'Rugby', scheduled:soon(-10), state:'passed' },{ name:'Nuneaton', scheduled:soon(40), state:'next' },{ name:'Stafford', scheduled:soon(70) },{ name:'Crewe', scheduled:soon(95) }] }] } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-wrap-train .marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const plan = page.locator('details.leave-plan');
  await plan.locator('summary').click();
  // Stops already passed, and the final stop, are not offered.
  await expect(plan.locator('[data-leave-stop] option')).toHaveCount(2);
  await plan.locator('[data-leave-stop]').selectOption('1');
  await plan.locator('[data-leave-minutes]').fill('20');
  await plan.locator('[data-leave-set]').click();
  await expect(page.locator('p.leave-plan.is-set')).toContainText('from Stafford, allowing 20 min');
  await expect(page.locator('p.leave-plan.is-set strong')).toHaveText(/^Leave at \d\d:\d\d \(in (49|50) min\)$/);
  const saved = posted.at(-1).preferences.leave_plans;
  expect(saved).toHaveLength(1);
  expect(saved[0]).toMatchObject({ train_id:'train-live-1', station:'Stafford', minutes:20 });
  await expect(page.locator('#follow')).toHaveText('Saved ✓');
  await page.locator('[data-leave-cancel]').click();
  await expect(page.locator('details.leave-plan')).toBeVisible();
  expect(posted.at(-1).preferences.leave_plans).toEqual([]);
});

test('pointing the phone at the sky names the aircraft in that direction', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  // One aircraft 10 km due east at 10,000 ft: about 17 degrees above the horizon.
  await page.route('**/api/aircraft/nearby**', route => route.fulfill({ json:{ checked:1, radius_miles:50, activities:[
    { kind:'vehicle', id:'aircraft:east', type:'aircraft', name:'EZY12AB', lat:54.11, lon:-2.297, altitude_ft:10000, aircraft_model:'Airbus A320', bearing:270, source:'ADSB.lol', last_updated:new Date().toISOString() },
  ] } }));
  const point = (heading, beta) => page.evaluate(([h, b]) => { const e = new Event('deviceorientation'); e.webkitCompassHeading = h; e.beta = b; window.dispatchEvent(e); }, [heading, beta]);
  await page.locator('[data-layer-chip="aircraft"]').click();
  // Without a compass the feature says so instead of opening.
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('[data-sub-action="sky"]').click();
  await expect(page.locator('#watch-toast')).toContainText('needs a phone with a compass');
  await page.evaluate(() => { window.DeviceOrientationEvent = class extends Event {}; });
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('[data-sub-action="sky"]').click();
  await expect(page.locator('#detail-title')).toHaveText('Point at the sky');
  await expect(page.locator('.sky-match')).toContainText('EZY12AB');
  await point(88, 15);
  await expect(page.locator('[data-sky-direction]')).toHaveText('Pointing E, 15° up');
  await expect(page.locator('.sky-found')).toHaveText('That’s this one:');
  await expect(page.locator('.sky-match')).toContainText('Airbus A320 · 10,000 ft');
  await page.waitForTimeout(450);
  await point(270, 40);
  await expect(page.locator('[data-sky-direction]')).toHaveText('Pointing W, 40° up');
  await expect(page.locator('.sky-pointer')).toContainText('Nothing in that direction. The closest to where you’re pointing is to the E, 17° up');
  await expect(page.locator('.sky-found')).toHaveCount(0);
});

test('a board says which platform a train usually uses before it is announced', async ({ page }) => {
  await page.route('**/api/places/rail*MKC/board*', route => route.fulfill({ json:{ board:{ mode:'network_rail', departures:[
    { scheduled:'10:14', expected:'10:14', destination:'Manchester Piccadilly', status:'Scheduled', headcode:'1A23', train_uid:'C12345', service_date:'2026-10-05', usual_platform:{ platform:'6', seen:8, of:10 } },
    { scheduled:'10:32', expected:'10:32', destination:'Birmingham New Street', platform:'5', status:'Scheduled', headcode:'1B01', train_uid:'C22222', service_date:'2026-10-05', usual_platform:{ platform:'7', seen:4, of:5 } },
  ], arrivals:[] } } }));
  await page.locator('#station-boards').click();
  const rows = page.locator('#detail-placeboard .board-row');
  await expect(rows.nth(0).locator('.usual-platform')).toHaveText('Usually platform 6 (8 of last 10)');
  await expect(rows.nth(1)).toContainText('Platform 5');
  await expect(rows.nth(1).locator('.usual-platform')).toHaveText('usually 7 (4 of last 5)');
});

test('the camera view labels the aircraft, train and bus in the direction the phone faces', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  // An aircraft 10 km due east at 10,000 ft (about 17 degrees up), a train 1 km north, a bus 300 m south.
  await page.route('**/api/aircraft/nearby**', route => route.fulfill({ json:{ checked:1, radius_miles:50, activities:[
    { kind:'vehicle', id:'aircraft:east', type:'aircraft', name:'EZY12AB', lat:54.11, lon:-2.297, altitude_ft:10000, aircraft_model:'Airbus A320', bearing:270, source:'ADSB.lol', last_updated:new Date().toISOString() },
  ] } }));
  await page.route('**/api/around**', route => route.fulfill({ json:{ vehicles:[
    { id:'nr:north', type:'train', name:'1A23', destination:'LEEDS', operator:'Northern', delay_minutes:6, lat:54.119, lon:-2.45 },
    { id:'bus:south', type:'bus', name:'Bus 7', destination:'City Centre', operator:'Stagecoach', lat:54.1073, lon:-2.45 },
  ] } }));
  await page.locator('[data-layer-chip="aircraft"]').click();
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('[data-sub-action="camera"]:visible').click();
  await expect(page.locator('#watch-toast')).toContainText('needs a phone with a camera and a compass');
  await page.evaluate(() => {
    window.DeviceOrientationEvent = class extends Event {};
    const stream = document.createElement('canvas').captureStream();
    Object.defineProperty(navigator, 'mediaDevices', { configurable:true, value:{ getUserMedia: async () => stream } });
  });
  const face = (heading, beta) => page.evaluate(([h, b]) => { for (let i = 0; i < 25; i += 1) { const e = new Event('deviceorientation'); e.webkitCompassHeading = h; e.beta = b; window.dispatchEvent(e); } }, [heading, beta]);
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('[data-sub-action="camera"]:visible').click();
  await expect(page.locator('#ar-view')).toBeVisible();
  // Facing east and tilted up at the aircraft: it is labelled near the middle of the screen.
  await face(90, 107);
  await expect(page.locator('#ar-direction')).toHaveText('Looking E, 17° up');
  const plane = page.locator('.ar-label.ar-aircraft');
  await expect(plane).toContainText('EZY12AB');
  await expect(plane).toContainText('Airbus A320');
  await expect(plane).toContainText('10,000 ft · Level');
  await expect(plane.locator('b')).toContainText('away');
  const size = page.viewportSize(), box = await plane.boundingBox();
  expect(Math.abs(box.x + box.width / 2 - size.width / 2)).toBeLessThan(40);
  expect(Math.abs(box.y + box.height / 2 - size.height / 2)).toBeLessThan(40);
  await expect(page.locator('.ar-label.ar-train')).toHaveCount(0);
  // Opened from Aircraft, so trains and buses are switched on in the view.
  await page.locator('[data-ar-kind="train"]').click();
  await page.locator('[data-ar-kind="bus"]').click();
  // Facing north at the horizon: the train, not the plane or the bus behind you.
  await face(0, 90);
  await expect(page.locator('.ar-label.ar-train')).toContainText('1A23');
  await expect(page.locator('.ar-label.ar-train')).toContainText('To Leeds');
  await expect(page.locator('.ar-label.ar-train')).toContainText('6 min late');
  await expect(page.locator('.ar-label.ar-train')).toContainText('Northern');
  await expect(page.locator('.ar-label.ar-train').locator('b')).toContainText('away');
  await expect(page.locator('.ar-label')).toHaveCount(1);
  await face(180, 90);
  await expect(page.locator('.ar-label.ar-bus')).toContainText('Bus 7');
  await expect(page.locator('.ar-label.ar-bus')).toContainText('to City Centre');
  await page.locator('#ar-close').click();
  await expect(page.locator('#ar-view')).toBeHidden();
});

test('the camera view shows only what it was opened from, until more is switched on', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  let aircraftAsked = 0;
  // A plane and a train both due north, so both would be in view.
  await page.route('**/api/aircraft/nearby**', route => { aircraftAsked += 1; return route.fulfill({ json:{ checked:1, radius_miles:50, activities:[
    { kind:'vehicle', id:'aircraft:north', type:'aircraft', name:'EZY12AB', lat:54.2, lon:-2.45, altitude_ft:3000, aircraft_model:'Airbus A320', source:'ADSB.lol', last_updated:new Date().toISOString() } ] } }); });
  await page.route('**/api/around**', route => route.fulfill({ json:{ vehicles:[
    { id:'nr:north', type:'train', name:'1A23', destination:'LEEDS', operator:'Northern', lat:54.119, lon:-2.45 },
    { id:'bus:north', type:'bus', name:'Bus 7', destination:'City Centre', operator:'Stagecoach', lat:54.113, lon:-2.4495 } ] } }));
  await page.evaluate(() => {
    window.DeviceOrientationEvent = class extends Event {};
    const stream = document.createElement('canvas').captureStream();
    Object.defineProperty(navigator, 'mediaDevices', { configurable:true, value:{ getUserMedia: async () => stream } });
  });
  const face = (heading, beta) => page.evaluate(([h, b]) => { for (let i = 0; i < 25; i += 1) { const e = new Event('deviceorientation'); e.webkitCompassHeading = h; e.beta = b; window.dispatchEvent(e); } }, [heading, beta]);
  await page.locator('[data-layer-chip="train"]').click();
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('[data-sub-action="camera"]:visible').click();
  await face(0, 90);
  await expect(page.locator('.ar-label.ar-train')).toHaveCount(1);
  await expect(page.locator('.ar-label')).toHaveCount(1);
  await expect(page.locator('[data-ar-kind="train"]')).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('[data-ar-kind="aircraft"]')).toHaveAttribute('aria-pressed','false');
  expect(aircraftAsked).toBe(0);
  await page.locator('[data-ar-kind="bus"]').click();
  await expect(page.locator('.ar-label.ar-bus')).toHaveCount(1);
  await page.locator('[data-ar-kind="aircraft"]').click();
  await expect(page.locator('.ar-label.ar-aircraft')).toHaveCount(1);
  await page.locator('[data-ar-kind="train"]').click();
  await expect(page.locator('.ar-label.ar-train')).toHaveCount(0);
});

test('the Saved tab says plainly whether alerts are on, and why they failed if they did', async ({ page }) => {
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  await page.locator('[data-workspace="live"]').click();
  const summary = page.locator('#commute-alert-summary');
  await expect(summary).toContainText('Alerts are off.');
  await expect(summary).toContainText('Saving a station does not turn them on');
  await expect(page.locator('#commute-alert-enable')).toHaveText('Turn alerts on for Milton Keynes Central');
  // The server refuses: the reason is shown and stays on the page.
  await page.route('**/api/alerts/subscribe', route => route.fulfill({ status:400, json:{ detail:'Unsupported browser push endpoint' } }));
  await page.locator('#commute-alert-enable').click();
  await expect(page.locator('#commute-alert-note')).toHaveClass(/is-problem/);
  await expect(page.locator('#commute-alert-note')).toContainText('Unsupported browser push endpoint');
  await expect(page.locator('#commute-alert-state')).toHaveText('OFF');
  // It works: on, with what will be sent, a test button and a way to turn it off.
  await page.unroute('**/api/alerts/subscribe');
  await page.locator('#commute-alert-enable').click();
  await expect(summary).toContainText('Alerts are on for this phone.');
  await expect(page.locator('#commute-alert-note')).not.toHaveClass(/is-problem/);
  await expect(page.locator('#commute-alert-test')).toBeVisible();
  await page.locator('#commute-alert-disable').click();
  await expect(summary).toContainText('Alerts are off.');
});

test('tapping a saved place chooses it for the departures and alerts below; Map opens it', async ({ page }) => {
  await page.evaluate(() => localStorage.setItem('ukRadarMyRadarV1', localStorage.getItem('ukRadarMyRadarV1') || ''));
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await page.locator('[data-job="bus"]').click();
  await expect(page.locator('#detail-title')).toContainText('Central Station Stop A');
  await page.locator('#detail-placeboard [data-station-save]').click();
  await page.locator('#detail-close').click();
  await page.locator('[data-workspace="live"]').click();
  const rows = page.locator('#saved-places-list .saved-place-row');
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toHaveClass(/is-chosen/);
  await rows.nth(1).locator('[data-saved-place]').click();
  await expect(rows.nth(1)).toHaveClass(/is-chosen/);
  await expect(page.locator('#passing-next-place')).toHaveValue(await page.locator('#commute-alert-place').inputValue());
  await expect(page.locator('#commute-alert-enable')).toContainText('Central Station Stop A');
  await expect(page.locator('#passing-next .passing-next-label')).toContainText('Next buses from Central Station Stop A');
  // The detail panel did not open a separate timetable.
  await expect(page.locator('#detail-panel')).not.toHaveClass(/has-selection/);
  await rows.nth(0).locator('[data-saved-place-map]').click();
  await expect(page.locator('#detail-title')).toContainText('Milton Keynes Central');
});

test('a saved plane that is out of range is still listed, and says so', async ({ page }) => {
  await page.evaluate(() => {
    localStorage.setItem('ukRadarFollowed', JSON.stringify(['aircraft:400abc']));
    localStorage.setItem('ukRadarFollowedInfoV1', JSON.stringify({ 'aircraft:400abc':{ type:'aircraft', name:'BAW12K', detail:'Airbus A320neo' } }));
  });
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout: 5000 });
  await page.locator('[data-workspace="live"]').click();
  const row = page.locator('#my-radar-list .my-radar-saved');
  await expect(row).toContainText('BAW12K');
  await expect(row).toContainText('Airbus A320neo · Not in range right now');
  await row.locator('[data-unsave]').click();
  await expect(page.locator('#my-radar-list')).toContainText('Nothing saved yet');
});

test('pinching the interface does not zoom the page', async ({ page }) => {
  const prevented = await page.evaluate(() => {
    const out = {};
    const gesture = new Event('gesturestart', { cancelable:true, bubbles:true }); document.body.dispatchEvent(gesture); out.gesture = gesture.defaultPrevented;
    const fire = target => { const e = new Event('touchmove', { cancelable:true, bubbles:true }); e.touches = [{}, {}]; target.dispatchEvent(e); return e.defaultPrevented; };
    out.chips = fire(document.querySelector('.layer-chips'));
    out.map = fire(document.querySelector('#map'));
    const one = new Event('touchmove', { cancelable:true, bubbles:true }); one.touches = [{}]; document.querySelector('.layer-chips').dispatchEvent(one); out.scroll = one.defaultPrevented;
    return out;
  });
  expect(prevented).toEqual({ gesture:true, chips:true, map:false, scroll:false });
});

test('on a phone the tab bar, map credits and locate button do not overlap', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout: 5000 });
  // The tab bar is 64px plus the iPhone home-bar inset (none in this browser).
  expect(await page.evaluate(() => [...document.styleSheets].some(sheet => { try { return [...sheet.cssRules].some(rule => rule.cssText.includes('--nav-h: calc(64px + env(safe-area-inset-bottom')); } catch { return false; } }))).toBe(true);
  const nav = await page.locator('.workspace-rail').boundingBox();
  const locate = await page.locator('#recenter').boundingBox();
  expect(Math.round(nav.y + nav.height)).toBe(844);
  expect(locate.y + locate.height).toBeLessThanOrEqual(nav.y - 26);
  for (const tab of await page.locator('.workspace-rail .workspace-tab:visible').all()) {
    const box = await tab.boundingBox();
    expect(box.y).toBeGreaterThanOrEqual(nav.y);
    expect(box.y + box.height).toBeLessThanOrEqual(nav.y + nav.height + 0.5);
  }
});

test('the camera view opens straight away and finds your location while it runs', async ({ page }) => {
  // Location arrives late (as it can on a phone); the view must not give up.
  await page.evaluate(() => {
    let watcher = null;
    window.__deliverFix = () => watcher?.({ coords:{ latitude:54.11, longitude:-2.45 } });
    Object.defineProperty(navigator,'geolocation',{configurable:true,value:{
      getCurrentPosition(){}, watchPosition(success){ watcher = success; return 7; }, clearWatch(){},
    }});
    window.DeviceOrientationEvent = class extends Event {};
    const stream = document.createElement('canvas').captureStream();
    Object.defineProperty(navigator, 'mediaDevices', { configurable:true, value:{ getUserMedia: async () => stream } });
  });
  await page.route('**/api/around**', route => route.fulfill({ json:{ vehicles:[
    { id:'nr:north', type:'train', name:'1A23', destination:'LEEDS', operator:'Northern', lat:54.119, lon:-2.45 } ] } }));
  // Straight from the Map panel, without choosing a layer first.
  await page.locator('[data-job="camera"]').click();
  await expect(page.locator('#ar-view')).toBeVisible();
  await expect(page.locator('#ar-direction')).toHaveText('Finding your location…');
  for (const kind of ['train','bus','aircraft']) await expect(page.locator(`[data-ar-kind="${kind}"]`)).toHaveAttribute('aria-pressed','true');
  await page.waitForTimeout(9000);  // longer than the old 8-second give-up
  await expect(page.locator('#ar-view')).toBeVisible();
  await page.evaluate(() => window.__deliverFix());
  await page.evaluate(() => { for (let i = 0; i < 25; i += 1) { const e = new Event('deviceorientation'); e.webkitCompassHeading = 0; e.beta = 90; window.dispatchEvent(e); } });
  await expect(page.locator('#ar-direction')).toHaveText('Looking N, 0° up');
  await expect(page.locator('.ar-label.ar-train')).toContainText('1A23');
  await expect(page.locator('.ar-label.ar-train')).toContainText('To Leeds');
});

test('the Weather layer shows the rain radar with its time, scale and credit, and can play back', async ({ page }) => {
  const frames = ['20261115T1145','20261115T1200','20261115T1215'].map(key => ({ key, time:`${key.slice(0,4)}-${key.slice(4,6)}-${key.slice(6,8)}T${key.slice(9,11)}:${key.slice(11,13)}:00Z` }));
  await page.route('**/api/weather/radar', route => route.fulfill({ json:{ available:true, frames, bounds:[[49.4,-11.5],[61.2,2.6]], attribution:'Rain radar: EUMETNET OPERA, CC BY 4.0' } }));
  await page.route('**/api/weather/radar/*.png', route => route.fulfill({ contentType:'image/png', body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==','base64') }));
  await expect(page.locator('#radar-key')).toBeHidden();
  await page.locator('[data-layer-chip="weather"]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-rain-radar','20261115T1215');
  await expect(page.locator('.leaflet-image-layer')).toHaveAttribute('src','/api/weather/radar/20261115T1215.png');
  await expect(page.locator('#radar-key')).toBeVisible();
  await expect(page.locator('#radar-time')).toContainText('Rain radar');
  await expect(page.locator('#radar-credit')).toHaveText('EUMETNET OPERA, CC BY 4.0');
  const row = page.locator('#sub-chips');
  await expect(row.locator('.sub-chip:visible')).toHaveText(['Rain radar','Play last 2 hours']);
  // Playback starts two hours back and ends on the latest frame.
  await row.locator('[data-sub-action="radar-play"]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-rain-radar','20261115T1145');
  await expect(page.locator('#radar-time')).toContainText('Rain at');
  await expect(page.locator('#map')).toHaveAttribute('data-rain-radar','20261115T1215', { timeout:5000 });
  await expect(row.locator('[data-sub-action="radar-play"]')).toHaveAttribute('aria-pressed','false');
  // Rain radar can be switched off on its own, and goes with the Weather layer.
  await row.locator('[data-sub-action="radar"]').click();
  await expect(page.locator('.leaflet-image-layer')).toHaveCount(0);
  await expect(page.locator('#radar-key')).toBeHidden();
  await row.locator('[data-sub-action="radar"]').click();
  await expect(page.locator('.leaflet-image-layer')).toHaveCount(1);
  await page.locator('[data-layer-chip="weather"]').click();
  await expect(page.locator('.leaflet-image-layer')).toHaveCount(0);
  await expect(page.locator('#map')).not.toHaveAttribute('data-rain-radar', /./);
});

test('a station page link opens that station in the app', async ({ page }) => {
  await page.route('**/api/places/rail-station*MKC/board**', route => route.fulfill({ json:{
    place:{ id:'rail-station:MKC', kind:'place', place_type:'rail_station', name:'Milton Keynes Central', crs:'MKC', lat:52.034, lon:-0.774 },
    board:{ mode:'network_rail', departures:[{ scheduled:'10:14', expected:'10:14', destination:'Manchester Piccadilly', platform:'4', status:'On time', headcode:'1A23' }], arrivals:[] } } }));
  await page.goto('/?place=rail-station:MKC');
  await expect(page.locator('#detail-title')).toContainText('Milton Keynes Central', { timeout:8000 });
  expect(new URL(page.url()).search).toBe('');
});

test('Radar+ offers monthly or yearly with a free trial, and tracks the checkout', async ({ page }) => {
  const checkouts = [];
  await page.route('**/api/billing/status', route => route.fulfill({ json:{ enabled:true, plan:'free', plus:false, features:[], price_display:'£3.99/month',
    yearly_available:true, yearly_price_display:'£24.99/year', trial_days:7 } }));
  await page.route('**/api/billing/checkout**', route => { checkouts.push(new URL(route.request().url()).searchParams.get('period')); return route.fulfill({ status:503, json:{ detail:'Test stop' } }); });
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.evaluate(() => document.getElementById('radar-plus')?.click());
  await expect(page.locator('#plus-trial')).toHaveText('Free for 7 days, then charged unless you cancel. Cancel any time.');
  await expect(page.locator('#radar-plus-yearly')).toHaveText('£24.99/year · best value');
  await expect(page.locator('#radar-plus-checkout')).toHaveText('£3.99/month');
  await page.locator('#radar-plus-yearly').click();
  await expect.poll(() => checkouts).toEqual(['year']);
  await page.locator('#radar-plus-checkout').click();
  await expect.poll(() => checkouts).toEqual(['year','month']);
});

test('without Radar+, spotter alerts point to Radar+ once it can be bought', async ({ page }) => {
  await page.route('**/api/billing/status', route => route.fulfill({ json:{ enabled:true, plan:'free', plus:false, features:[], price_display:'£3.99/month', trial_days:7 } }));
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.04,longitude:-0.76}});}}}));
  let subscribed = 0;
  await page.route('**/api/alerts/subscribe', route => { subscribed += 1; return route.fulfill({ json:{ ok:true } }); });
  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.spotter-fold > summary').click();
  await page.locator('#spotter-toggle').click();
  await expect(page.locator('#watch-toast')).toContainText('Spotter alerts are part of Radar+');
  await expect(page.locator('#plus-dialog')).toHaveAttribute('open', '');
  expect(subscribed).toBe(0);
});

test('on an iPhone in Safari, alerts say up front they need the Home Screen app', async ({ page }) => {
  const iphone = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
  await page.addInitScript(ua => Object.defineProperty(navigator, 'userAgent', { get: () => ua }), iphone);
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  await page.locator('[data-workspace="live"]').click();
  const savedHint = page.locator('.commute-alert-card [data-install-hint]');
  await expect(savedHint).toBeVisible();
  await expect(savedHint).toContainText('Alerts need Radar on your Home Screen');
  await expect(savedHint).toContainText('Add to Home Screen');
  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.spotter-fold > summary').click();
  await expect(page.locator('#spotter-card [data-install-hint]')).toBeVisible();
  // Tapping turn-on says the same instead of failing quietly.
  await page.locator('#spotter-toggle').click();
  await expect(page.locator('#watch-toast')).toContainText('Home Screen');
});

test('on a computer or Android, no Home Screen message is shown', async ({ page }) => {
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  await page.locator('[data-workspace="live"]').click();
  await expect(page.locator('.commute-alert-card [data-install-hint]')).toBeHidden();
});

test('Google Tag Manager loads only after analytics are allowed, and never for advertising', async ({ page }) => {
  const fs = require('fs');
  const html = fs.readFileSync(require('path').join(__dirname, '..', 'app/static/index.html'), 'utf8')
    .replace('{{GTM_CONTAINER_ID}}', 'GTM-N2JVR3QZ').replace('{{GA4_MEASUREMENT_ID}}', '');
  await page.route('https://radar.test/', route => route.fulfill({ contentType:'text/html', body:html }));
  const loaded = [];
  await page.route('https://www.googletagmanager.com/**', route => { loaded.push(route.request().url()); return route.fulfill({ contentType:'text/javascript', body:'' }); });
  await page.evaluate(()=>{ try{ localStorage.removeItem('ukRadarAnalyticsConsentV1'); }catch{} });
  await page.goto('https://radar.test/');
  await expect(page.locator('#analytics-consent')).toBeVisible();
  expect(loaded).toEqual([]);
  await page.locator('#analytics-accept').click();
  await expect.poll(()=>loaded.length).toBe(1);
  expect(loaded[0]).toContain('gtm.js?id=GTM-N2JVR3QZ');
  const layer = await page.evaluate(()=>window.dataLayer.map(row=>row.event || (row[0]==='consent' ? row[2] : null)).filter(Boolean));
  expect(layer).toContainEqual(expect.objectContaining({ ad_storage:'denied', ad_personalization:'denied' }));
  expect(layer).toContain('gtm.js');
});

test('with Roads on, Traffic cameras are in the Filter drawer', async ({ page }) => {
  await page.locator('[data-layer-chip="road"]').click();
  await page.locator('#aircraft-drawer-tab').click();
  const chip = page.locator('#aircraft-drawer .drawer-more [data-sub-action="webcams"]');
  await expect(chip).toBeVisible();
  await chip.click();
  await expect(chip).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.camera-map-marker')).toHaveCount(1);
});

test('free visitors see which features are Radar+ before they tap; subscribers do not', async ({ page }) => {
  await expect(page.locator('#live-webcams')).not.toHaveClass(/needs-plus/);   // fixture visitor has Radar+
  await page.route('**/api/billing/status', route => route.fulfill({ json:{ enabled:true, plan:'free', plus:false, features:[], price_display:'£3.99/month', trial_days:7 } }));
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  for (const id of ['#live-webcams', '#journey-planner', '#track-activity']) await expect(page.locator(id)).toHaveClass(/needs-plus/);
  const label = await page.locator('#live-webcams strong').evaluate(el => getComputedStyle(el, '::after').content);
  expect(label).toBe('"Radar+"');
  await expect(page.locator('#station-boards')).not.toHaveClass(/needs-plus/);
});

test('a free visitor gets one journey plan today, then is asked, after the answer', async ({ page }) => {
  await page.route('**/api/billing/status', route => route.fulfill({ json:{ enabled:true, plan:'free', plus:false, features:[], price_display:'£3.99/month', trial_days:7,
    tastes:{ journey_planner:{ uses:1 }, live_cameras:{ minutes:15, started:false } } } }));
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  // "Try free" where a taste is left, "Radar+" where today's is used.
  await expect(page.locator('#journey-planner')).toHaveClass(/can-taste/);
  expect(await page.locator('#live-webcams strong').evaluate(el => getComputedStyle(el, '::after').content)).toBe('"Try free"');
  await page.route('**/api/journeys/plan', route => route.fulfill({ json:{ status:'unavailable', available:false, itineraries:[], message:'Driving routes are temporarily unavailable.', taste:{ feature:'journey_planner', uses:0 } } }));
  await page.locator('#journey-planner').click();
  await expect(page.locator('#journey-dialog')).toBeVisible();                      // not the Radar+ prompt
  await page.locator('#journey-origin').fill('Milton Keynes');
  await page.locator('#journey-destination').fill('London');
  await page.locator('#journey-submit').click();
  await expect(page.locator('#journey-results .taste-note')).toContainText('That was today’s free journey plan');
  await expect(page.locator('#journey-results .taste-note')).toContainText('Try it free for 7 days');
  await expect(page.locator('#journey-planner')).not.toHaveClass(/can-taste/);    // used: Radar+ again
});

test('a train panel says how many other people are watching it right now', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await waitForViewportRequestsToSettle(page);
  const send = count => page.evaluate(count => {
    const snapshot = JSON.parse(JSON.stringify(window.__fixtureSnapshot));
    snapshot.activities.find(row => row.id === 'train-live-1').tracking_count = count;
    window.__fixtureSocket.onmessage({ data: JSON.stringify(snapshot) });
  }, count);
  await send(1);                                                     // just this visitor
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-social')).toBeHidden();
  await send(4);
  await expect(page.locator('#detail-social')).toHaveText('3 other people are watching this train right now');
  await send(2);
  await expect(page.locator('#detail-social')).toHaveText('1 other person is watching this train right now');
});

test('a subscriber can put Radar+ on another device with a one-time code', async ({ page }) => {
  await page.route('**/api/billing/device-code', route => route.fulfill({ json:{ code:'ABCD-2345', expires_in:600 } }));
  await page.evaluate(() => document.getElementById('radar-plus')?.click());
  await expect(page.locator('#radar-plus-have')).toBeHidden();
  await page.locator('#radar-plus-device').click();
  await expect(page.locator('#radar-plus-code')).toHaveText('ABCD-2345');

  // The other device: no Radar+ yet, types the code.
  let plus = false; const typed = [];
  await page.route('**/api/billing/status', route => route.fulfill({ json: plus
    ? { enabled:true, plan:'plus', plus:true, subscription_status:'active', price_display:'£3.99/month', features:['traffic_pro','live_cameras'] }
    : { enabled:true, plan:'free', plus:false, features:[], price_display:'£3.99/month' } }));
  await page.route('**/api/billing/device-link', route => { typed.push(route.request().postDataJSON().code); plus = true; return route.fulfill({ json:{ ok:true } }); });
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.evaluate(() => document.getElementById('radar-plus')?.click());
  await page.locator('#radar-plus-have summary').click();
  await page.locator('#radar-plus-link-code').fill('abcd 2345');
  await page.locator('#radar-plus-link button[type="submit"]').click();
  await expect(page.locator('#watch-toast')).toContainText('Radar+ is now on for this device');
  expect(typed).toEqual(['abcd 2345']);
  await expect(page.locator('#radar-plus-device')).toBeVisible();
});

test('a military jet with no airline still says what it is under its callsign', async ({ page }) => {
  await page.locator('[data-layer-chip="aircraft"]').click();
  await page.locator('.aerial-map-marker.aerial-aircraft').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-subtitle')).toHaveText(/(Eurofighter Typhoon • ZK001|Boeing CH-47 Chinook • ZH900)/);
});

test('train alerts offer stations, not bus stops', async ({ page }) => {
  await page.locator('#station-boards').click();
  await page.locator('[data-station-save]').click();
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:52.036,longitude:-0.772}});}}}));
  await page.locator('[data-job="bus"]').click();
  await expect(page.locator('#detail-title')).toContainText('Central Station Stop A');
  await page.locator('#detail-placeboard [data-station-save]').click();
  await page.locator('#detail-close').click();
  await page.locator('[data-workspace="live"]').click();
  const places = page.locator('#commute-alert-place option');
  await page.locator('#commute-alert-mode').selectOption('driving');
  await expect(places).toHaveText(['Milton Keynes Central', 'Central Station Stop A']);
  await page.locator('#commute-alert-mode').selectOption('train');
  await expect(places).toHaveText(['Milton Keynes Central']);
});

test('if Radar+ cannot be checked for a moment, it says so and keeps trying instead of going blank', async ({ page }) => {
  let fail = true;
  await page.route('**/api/billing/status', route => fail
    ? route.fulfill({ status:502, body:'Bad gateway' })
    : route.fulfill({ json:{ enabled:true, plan:'free', plus:false, features:[], price_display:'£3.99/month', portal_login_url:'https://billing.stripe.com/p/login/test123' } }));
  await page.evaluate(() => document.getElementById('radar-plus')?.click());
  await expect(page.locator('#plus-note')).toHaveText('Couldn’t check Radar+ just now. Trying again…');
  fail = false;
  await page.evaluate(() => document.getElementById('plus-close')?.click());
  await page.evaluate(() => document.getElementById('radar-plus')?.click());
  // Back: and a subscriber on this device without Radar+ can still cancel, by email.
  await expect(page.locator('#radar-plus-portal-login')).toBeVisible();
  await expect(page.locator('#radar-plus-portal-login')).toHaveAttribute('href', 'https://billing.stripe.com/p/login/test123');
});

test('the Radar+ box fits a computer screen with nothing cut off', async ({ page }) => {
  await page.setViewportSize({ width:1024, height:900 });
  await page.route('**/api/billing/status', route => route.fulfill({ json:{ enabled:true, plan:'free', plus:false, features:[], price_display:'£3.99/month', yearly_available:true, yearly_price_display:'£24.99/year', trial_days:7 } }));
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await page.evaluate(() => document.getElementById('radar-plus')?.click());
  await page.locator('#radar-plus-have summary').click();   // the code box open: it pushed the card past the edge
  await expect(page.locator('#radar-plus-link-code')).toBeVisible();
  const overflow = await page.evaluate(() => {
    const shell = document.querySelector('#plus-dialog .plus-shell');
    const card = document.querySelector('#plan-cards .highlight');
    return { shell: shell.scrollWidth - shell.clientWidth, card: card.scrollWidth - card.clientWidth };
  });
  expect(overflow).toEqual({ shell:0, card:0 });
});

test('search shows results as you type, and a bus route number finds the nearest buses on it', async ({ page }) => {
  await page.locator('#search').pressSequentially('5');      // no Enter, one character
  await expect(page.locator('#search-results .search-result').first()).toContainText('Bus 5');
  await expect(page.locator('#search-results')).toContainText('To Nuneaton');
  const asked = page.searchLog.at(-1);
  expect(asked.q).toBe('5');
  expect(Number(asked.lat)).not.toBeNaN();                  // sent where the map is looking
  await page.locator('#search').fill('77');
  await expect(page.locator('#search-results')).toContainText('No buses on route 77 are reporting right now.');
});

test('typing in search does not empty the map', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await expect(page.locator('.marker-wrap-train').first()).toBeAttached();
  const trains = await page.locator('.marker-wrap-train').count();
  await page.locator('#search').fill('Market Bosworth');
  await page.waitForTimeout(100);
  await expect(page.locator('.marker-wrap-train')).toHaveCount(trains);
});

test('buses show their route number on the map, and where they are going once zoomed in', async ({ page }) => {
  await page.locator('[data-layer-chip="bus"]').click();
  const tag = page.locator('.marker-wrap-bus .bus-route-tag').first();
  await expect(tag).toContainText('7');
  await expect(tag.locator('.bus-destination')).toHaveCount(0);   // no destination known yet
  await page.evaluate(() => {
    const snapshot = JSON.parse(JSON.stringify(window.__fixtureSnapshot));
    for (const row of snapshot.activities) if (row.id === 'bus-live-7') { row.destination = 'NUNEATON BUS STATION STAND 4'; row.last_updated = '2026-10-05T10:00:30Z'; }
    window.__fixtureSocket.onmessage({ data: JSON.stringify(snapshot) });
  });
  const where = page.locator('.marker-wrap-bus .bus-route-tag .bus-destination').first();
  await expect(where).toHaveCount(1);
  await expect(where).toBeHidden();                               // zoomed out: just the number
  await page.evaluate(() => document.getElementById('map').classList.add('show-bus-destinations'));
  await expect(where).toBeVisible();
  await expect(where).toHaveText('Nuneaton');                     // tidied: no "Bus Station Stand 4"
});

test('a bus whose route is not known yet has no tag, never the word "Bus" or its registration', async ({ page }) => {
  await page.locator('[data-layer-chip="bus"]').click();
  await expect(page.locator('.marker-wrap-bus .bus-route-tag').first()).toContainText('7');
  const tagged = await page.locator('.marker-wrap-bus .bus-route-tag').count();
  await page.evaluate(() => {
    const snapshot = JSON.parse(JSON.stringify(window.__fixtureSnapshot));
    const bus = snapshot.activities.find((row) => row.id === 'bus-live-7');
    const routeless = (id, name, dlat) => ({ ...bus, id, name, route: null, destination: null, lat: bus.lat + dlat, last_updated: '2026-10-05T10:00:30Z' });
    snapshot.activities.push(routeless('bus:3105', 'Bus', 0.004), routeless('bus:RX25TDV', 'RX25TDV', -0.004));
    window.__fixtureSocket.onmessage({ data: JSON.stringify(snapshot) });
  });
  await expect.poll(() => page.locator('.marker-wrap-bus').count()).toBeGreaterThan(tagged);
  await expect(page.locator('.marker-wrap-bus .bus-route-tag')).toHaveCount(tagged);
  for (const text of ['Bus', 'RX25T']) await expect(page.locator('.marker-wrap-bus .bus-route-tag', { hasText: new RegExp(`^${text}$`) })).toHaveCount(0);
});

test('trains show a compact destination label at useful street zoom', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  const destination = page.locator('.marker-wrap-train .train-destination-tag').first();
  await expect(destination).toContainText('to');
  await expect(destination).toBeHidden();
  await page.evaluate(() => document.getElementById('map').classList.add('show-train-destinations'));
  await expect(destination).toBeVisible();
  await expect(destination).toContainText(/Euston|Manchester/i);
});

test('tapping a bus shows no photo and does not ask for one', async ({ page }) => {
  const asked = [];
  page.on('request', request => { if (request.url().includes('/media')) asked.push(request.url()); });
  await page.locator('[data-layer-chip="bus"]').click();
  await page.locator('.marker-wrap-bus .marker-bubble').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toContainText('Bus');
  await page.waitForTimeout(300);
  expect(asked).toEqual([]);
  await expect(page.locator('#detail-photo')).toBeHidden();
});

test('a map link with a place and a layer opens the map there with that layer on', async ({ page }) => {
  await page.goto('/?lat=52.831&lon=-1.328&zoom=11&layer=aircraft');
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout: 5000 });
  await expect(page.locator('[data-layer-chip="aircraft"]')).toHaveAttribute('aria-pressed', 'true');
  expect(new URL(page.url()).search).toBe('');
});

test('airports can be switched off and on from the Aircraft chips, and stay off after a reload', async ({ page }) => {
  await page.route('**/api/airports*', route => route.fulfill({ json:[{ name:'East Midlands', iata:'EMA', lat:52.83, lon:-1.33, path:'/airport/east-midlands-ema' }] }));
  await page.locator('[data-layer-chip="aircraft"]').click();
  const chip = page.locator('[data-sub-action="airports"]');
  await expect(page.locator('.airport-marker')).toHaveText('EMA');
  await expect(chip).toHaveAttribute('aria-pressed','true');
  await chip.click();
  await expect(chip).toHaveAttribute('aria-pressed','false');
  await expect(page.locator('.airport-marker')).toHaveCount(0);
  await page.reload();
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  if(await page.locator('[data-layer-chip="aircraft"]').getAttribute('aria-pressed')!=='true')await page.locator('[data-layer-chip="aircraft"]').click();
  await expect(chip).toHaveAttribute('aria-pressed','false');
  await expect(page.locator('.airport-marker')).toHaveCount(0);
  await chip.click();
  await expect(page.locator('.airport-marker')).toHaveText('EMA');
});

test('tapping an airport shows its planes in the app, grouped, each one tappable', async ({ page }) => {
  await page.route('**/api/airports*', route => route.fulfill({ json:[{ name:'East Midlands', iata:'EMA', lat:52.83, lon:-1.33, path:'/airport/east-midlands-ema' }] }));
  await page.route('**/api/aircraft/nearby**', route => route.fulfill({ json:{ source:'test', checked:2, radius_miles:50, activities:[
    { kind:'vehicle', id:'aircraft:aaa111', type:'aircraft', name:'RYR12', lat:52.80, lon:-1.25, altitude_ft:3000, vertical_rate_fpm:-700, origin:'DUB', destination:'EMA', aircraft_type_code:'B738', status:'Airborne', source:'test', last_updated:new Date().toISOString() },
    { kind:'vehicle', id:'aircraft:bbb222', type:'aircraft', name:'BAW6B', lat:52.85, lon:-1.40, altitude_ft:23000, vertical_rate_fpm:0, origin:'SFO', destination:'LHR', aircraft_type_code:'B772', status:'Airborne', source:'test', last_updated:new Date().toISOString() },
  ] } }));
  await page.locator('[data-layer-chip="aircraft"]').click();
  await expect(page.locator('.airport-marker')).toHaveText('EMA');
  // Count the planes once the map has finished drawing them.
  await waitForViewportRequestsToSettle(page);
  await expect(page.locator('.aerial-map-marker').first()).toBeAttached();
  const aircraftBeforeAirport=await page.locator('.aerial-map-marker').count();
  await page.locator('.airport-marker').evaluate(el => el.closest('.leaflet-marker-icon, .airport-marker-wrap')?.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-title')).toHaveText('East Midlands Airport');
  await expect(page.locator('#detail-subtitle')).toHaveText('1 arriving · 0 leaving · 0 on the ground · 1 overhead');
  await expect(page.locator('#detail-insight .airport-group').first()).toContainText('Arriving');
  await page.locator('#detail-insight [data-job-plane="aircraft:aaa111"]').click();
  await expect(page.locator('#detail-title')).toContainText('RYR12');
  await page.locator('#nearby-note .nearby-note-close').click();
  await expect.poll(()=>page.locator('.aerial-map-marker').count()).toBe(aircraftBeforeAirport);
});

test('the airport list says a plane is landing or on the runway, not "0 ft" or "on the ground" at 122 kt', async ({ page }) => {
  // East Midlands is 306 ft up: on its runway a plane reports about 300 ft.
  await page.route('**/api/airports*', route => route.fulfill({ json:[{ name:'East Midlands', iata:'EMA', lat:52.8311, lon:-1.3281, elevation_ft:306, path:'/airport/east-midlands-ema' }] }));
  const plane = extra => ({ kind:'vehicle', type:'aircraft', aircraft_type_code:'A320', speed_unit:'kt', status:'Airborne', source:'test', last_updated:new Date().toISOString(), ...extra });
  await page.route('**/api/aircraft/nearby**', route => route.fulfill({ json:{ source:'test', checked:3, radius_miles:50, activities:[
    plane({ id:'aircraft:roll1', name:'EZY72GD', lat:52.829, lon:-1.320, altitude_ft:300, vertical_rate_fpm:0, speed:122 }),
    plane({ id:'aircraft:final1', name:'BAW1', lat:52.835, lon:-1.360, altitude_ft:500, vertical_rate_fpm:-700, speed:135 }),
    plane({ id:'aircraft:park1', name:'TOM9', lat:52.832, lon:-1.330, altitude_ft:null, vertical_rate_fpm:null, speed:0, status:'On ground' }),
    plane({ id:'aircraft:twr1', name:'EGNX TWR', lat:52.831, lon:-1.328, altitude_ft:null, vertical_rate_fpm:null, speed:0, status:'On ground', aircraft_type_code:'TWR' }),
  ] } }));
  await page.locator('[data-layer-chip="aircraft"]').click();
  await expect(page.locator('.airport-marker')).toHaveText('EMA');
  await page.locator('.airport-marker').evaluate(el => el.closest('.leaflet-marker-icon, .airport-marker-wrap')?.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-subtitle')).toHaveText('1 arriving · 0 leaving · 1 on the ground · 0 overhead');
  const row = id => page.locator(`#detail-insight [data-job-plane="${id}"]`);
  await expect(row('aircraft:roll1')).toContainText('on the runway at 122 kt');
  await expect(row('aircraft:final1')).toContainText('landing at 135 kt');
  // Parked planes and the tower transmitter are left out.
  await expect(row('aircraft:park1')).toHaveCount(0);
  await expect(row('aircraft:twr1')).toHaveCount(0);
  await expect(page.locator('#detail-insight')).not.toContainText(/\b(300|500) ft\b/);
});

test('the airport panel says which runways are in use and the wind', async ({ page }) => {
  await page.route('**/api/airports*', route => route.fulfill({ json:[{ name:'East Midlands', iata:'EMA', lat:52.8311, lon:-1.3281, elevation_ft:306, path:'/airport/east-midlands-ema' }] }));
  await page.route('**/api/airports/EMA/runways', route => route.fulfill({ json:{ landing:'27', departing:'27', basis:'traffic', summary:'Using runway 27 · Wind from 250° at 12 kt' } }));
  await page.route('**/api/aircraft/nearby**', route => route.fulfill({ json:{ source:'test', checked:0, radius_miles:50, activities:[] } }));
  await page.locator('[data-layer-chip="aircraft"]').click();
  await expect(page.locator('.airport-marker')).toHaveText('EMA');
  await page.locator('.airport-marker').evaluate(el => el.closest('.leaflet-marker-icon, .airport-marker-wrap')?.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-insight .airport-runways')).toContainText('Using runway 27 · Wind from 250° at 12 kt');
});

test('an airport page link opens that airport in the app, not the default map', async ({ page }) => {
  await page.route('**/api/airports*', route => route.fulfill({ json:[{ name:'East Midlands', iata:'EMA', lat:52.83, lon:-1.33, path:'/airport/east-midlands-ema' }] }));
  await page.goto('/?airport=EMA');
  await expect(page.locator('#mode-pill')).toHaveText(/LIVE|FIXTURE/, { timeout:5000 });
  await expect(page.locator('#detail-title')).toHaveText('East Midlands Airport');
  await expect(page.locator('[data-layer-chip="aircraft"]')).toHaveAttribute('aria-pressed', 'true');
});

test('a station panel links to its station page, and More lists every page type', async ({ page }) => {
  await page.locator('#station-boards').click();
  await expect(page.locator('.station-page-button')).toHaveAttribute('href', '/station/s-mkc');
  await page.locator('[data-workspace="settings"]').click();
  for (const path of ['/stations','/railway-lines','/airports','/operators','/discover-archive'])
    await expect(page.locator(`.browse-links a[href="${path}"]`)).toBeVisible();
});

test('a station board opens with the timetable first and the stats below it', async ({ page }) => {
  await page.locator('#station-boards').click();
  await expect(page.locator('#detail-placeboard .board-switch')).toBeVisible();
  const order = await page.evaluate(() => {
    const board = document.querySelector('#detail-placeboard');
    const tabs = board.querySelector('.board-switch'), stats = board.querySelector('.station-live-snapshot');
    return stats ? Boolean(tabs.compareDocumentPosition(stats) & Node.DOCUMENT_POSITION_FOLLOWING) : true;
  });
  expect(order).toBe(true);
});

test('a freight train says what it is carrying, how heavy it is and how fast it may run', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json:{ activity:'train-live-1', detail:{ available:true, source:'Live railway and timetable data',
    runs:[{ headcode:'6M00', origin:'Humber Oil Refinery', destination:'Kingsbury Oil Sidings', status:'On time',
      freight:{ category:'B7', cargo:'Petroleum products', tonnes:3200, traction:'Diesel', max_mph:60 },
      calling_points:[{ name:'Humber Oil Refinery', scheduled:'14:05', event:'Stops' },{ name:'Kingsbury Oil Sidings', scheduled:'19:59', event:'Stops' }] }] } } }));
  await page.goto('/?open=train-live-1');
  const card = page.locator('.freight-card');
  await expect(card.locator('.freight-cargo')).toHaveText('Petroleum products');
  await expect(card).toContainText('3,200');
  await expect(card).toContainText('tonnes');
  await expect(card).toContainText('Diesel');
  await expect(card).toContainText('60 mph');
  // Drawn as an oil train: tank wagons behind a locomotive, labelled as an illustration.
  const drawn = page.locator('.train-formation.is-freight');
  await expect(drawn).toContainText('Petroleum products train');
  await expect(drawn.locator('.coach')).toHaveCount(6);
  await expect(drawn).toContainText('Illustration');
  await page.locator('#detail-panel').screenshot({ path: process.env.FREIGHT_SHOT || '/dev/null' }).catch(() => {});
  // Nobody boards a freight train.
  await expect(page.locator('.leave-plan')).toHaveCount(0);
});

test('a freight train is drawn with a wagon icon, unlike a passenger train', async ({ page }) => {
  await page.locator('[data-layer-toggle="train"]').click();
  await expect(page.locator('.marker-train').first()).toBeVisible();
  await expect(page.locator('.marker-freight')).toHaveCount(0);
  await page.evaluate(() => {
    const train = window.__fixtureSnapshot.activities.find(row => row.id === 'train-live-1');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{ upsert:[{...train,id:'freight-6m87',name:'6M87',headcode:'6M87',operator:'Freightliner',lat:Number(train.lat)+0.02,last_updated:'2026-10-05T10:02:00Z'}], remove:[] },
      stream:{transport:'delta',upserts:1,removals:0,selected_types:['train']},
      sources:window.__fixtureSnapshot.sources, summary:window.__fixtureSnapshot.summary,
    })});
  });
  const freight = page.locator('.marker-freight');
  await expect(freight).toHaveCount(1);
  await expect(freight).toHaveAttribute('title', /^Freight train/);
  // Its own colour, not the operator's livery, so it stands out.
  await expect(freight).not.toHaveAttribute('style', /background/);
  await expect(page.locator('.marker-train:not(.marker-freight)').first()).toBeVisible();
});

test('a National Express coach is drawn as a coach and offers a way to book', async ({ page }) => {
  await page.route('**/api/activity/bus%3ANATX%3ABV24ZFM/bus', route => route.fulfill({ json:{ activity:'bus:NATX:BV24ZFM', detail:{ mode:'matched_timetable', route:'460', destination:'Coventry Pool Meadow', operator:'National Express',
    stops:[{name:'London Victoria Coach Station',clock:'20:30',state:'passed'},{name:'Coventry Pool Meadow',clock:'22:45',state:'upcoming'}] } } }));
  await page.locator('[data-layer-toggle="bus"]').click();
  await expect(page.locator('.marker-bus').first()).toBeVisible();
  await page.evaluate(() => {
    const bus = window.__fixtureSnapshot.activities.find(row => row.id === 'bus-live-7');
    window.__fixtureSocket.onmessage({data:JSON.stringify({
      activity_delta:{ upsert:[{...bus,id:'bus:NATX:BV24ZFM',name:'National Express 460',operator:'NATX',route:'460',destination:'Coventry Pool Meadow Bus Station',lat:Number(bus.lat)+0.01,last_updated:'2026-10-05T10:02:00Z'}], remove:[] },
      stream:{transport:'delta',upserts:1,removals:0,selected_types:['bus']},
      sources:window.__fixtureSnapshot.sources, summary:window.__fixtureSnapshot.summary,
    })});
  });
  const coach = page.locator('.marker-coach');
  await expect(coach).toHaveCount(1);
  await expect(coach).toHaveAttribute('title', /^National Express coach/);
  await expect(page.locator('.marker-bus:not(.marker-coach)').first()).toBeVisible();
  // Open it as a shared link would.
  const coachRow = await page.evaluate(() => window.__fixtureSnapshot.activities.find(row => row.id === 'bus-live-7'));
  await page.route('**/api/activity/bus%3ANATX%3ABV24ZFM', route => route.fulfill({ json:{...coachRow,id:'bus:NATX:BV24ZFM',name:'National Express 460',operator:'NATX',route:'460',destination:'Coventry Pool Meadow Bus Station'} }));
  await page.goto('/?open=bus:NATX:BV24ZFM');
  await expect(page.locator('#detail-title')).toContainText('National Express 460');
  // The coach picture is a slim side view, not a poster.
  const picture = await page.locator('.bus-profile-stage img').boundingBox();
  expect(picture.height).toBeLessThanOrEqual(56);
  await expect(page.locator('.bus-profile-card header')).not.toContainText('coachcoach');
  const book = page.locator('.coach-book a');
  await expect(book).toHaveText('Book on National Express');
  await expect(book).toHaveAttribute('href', '/go/national-express');
  await expect(page.locator('.coach-book small')).toContainText('Tickets are sold by National Express');
});

test('a station board has a Freight tab for freight passing through', async ({ page }) => {
  await page.route(/\/api\/places\/rail(%3A|:)MKC\/board/, route => route.fulfill({ json:{ board:{ mode:'live', departures:[{ expected:'10:14', scheduled:'10:14', destination:'Manchester Piccadilly', platform:'4', status:'On time', headcode:'1A23' }], arrivals:[],
    freight:[{ headcode:'4M52', origin:'LONDON GATEWAY FRGHTLINER', destination:'BASFORD HALL YARD (FL)', scheduled:'10:21', expected:'10:21', minutes:20, status:'Scheduled', passes:true, cargo:'Containers', train_uid:'F11111', service_date:'2026-10-05' }] } } }));
  await page.locator('#station-boards').click();
  const tab = page.locator('[data-board-tab="freight"]');
  await expect(tab).toContainText('Freight');
  await expect(tab).toContainText('1');
  await expect(page.locator('[data-board-list="freight"]')).toBeHidden();
  await tab.click();
  const row = page.locator('[data-board-list="freight"] .board-freight');
  await expect(row).toContainText('Basford Hall Yard');
  await expect(row).toContainText('Containers');
  await expect(row).toContainText('passes through');
  await expect(page.locator('[data-board-list="departures"]')).toBeHidden();
});

test('a passenger train 15+ minutes late says Delay Repay may be owed; on-time trains do not', async ({ page }) => {
  let delay = 22;
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json:{ activity:'train-live-1', detail:{ available:true,
    runs:[{ headcode:'1A23', origin:'Milton Keynes Central', destination:'London Euston', operator:'Avanti West Coast', delay_minutes:delay, status:`${delay} min late`,
      calling_points:[{ name:'Milton Keynes Central', scheduled:'10:14', event:'Stops' },{ name:'London Euston', scheduled:'10:51', event:'Stops' }] }] } } }));
  await page.goto('/?open=train-live-1');
  const notice = page.locator('.delay-repay');
  await expect(notice).toContainText('Running 22 min late');
  await expect(notice).toContainText('a quarter of a single fare');
  await expect(notice).toContainText('Avanti West Coast');
  await expect(notice.locator('a')).toHaveAttribute('href', '/go/delay-repay');
  delay = 3;
  await page.goto('/?open=train-live-1');
  await expect(page.locator('.transport-run-card, .rail-intelligence-shell').first()).toBeVisible();
  await expect(page.locator('.delay-repay')).toHaveCount(0);
});

test('a station board warns when buses replace trains for engineering works', async ({ page }) => {
  const today = await page.evaluate(() => { const d = new Date(Date.now()); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; });
  await page.route(/\/api\/places\/rail(%3A|:)MKC\/board/, route => route.fulfill({ json:{ board:{ mode:'network_rail', departures:[], arrivals:[],
    engineering:[{ day:today, buses:24, first:'08:10', last:'22:40', between:['MILTON KEYNES CENTRAL','NORTHAMPTON'] }],
    replacement_stops:[
      { description:'Rail replacement buses depart from stop K on Elder Gate.', lat:52.0345, lon:-0.7745 },
      { description:'Rail replacement buses depart from stop K on Elder Gate.', lat:52.0346, lon:-0.7746 },
    ] } } }));
  await page.locator('#station-boards').click();
  const notice = page.locator('.engineering-notice');
  await expect(notice).toContainText('Buses replace some trains');
  await expect(notice).toContainText('Today');
  await expect(notice).toContainText('24 replacement buses');
  await expect(notice).toContainText('08:10–22:40');
  // Where they leave from (Rail Data Marketplace), each place once, with a way to see it.
  await expect(notice.locator('.engineering-stops p')).toHaveCount(1);
  await expect(notice).toContainText('stop K on Elder Gate');
  await notice.locator('[data-replacement-stop]').click();
  await expect(page.locator('#map')).toHaveAttribute('data-map-zoom', '18');
});


test('the camera view says when a train will pass you, and points to trains out of shot', async ({ page }) => {
  await page.evaluate(()=>Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:54.11,longitude:-2.45}});}}}));
  // 2 km north, heading straight for you at about 30 m/s; a freight 1 km east with no movement estimate.
  await page.route('**/api/around**', route => route.fulfill({ json:{ vehicles:[
    { id:'nr:coming', type:'train', name:'1A23', headcode:'1A23', destination:'LEEDS', operator:'Northern', delay_minutes:0, lat:54.128, lon:-2.45, v_lat:-0.00027, v_lon:0 },
    { id:'nr:freight', type:'train', name:'6M87', headcode:'6M87', destination:'BASFORD HALL YARD', freight:true, lat:54.11, lon:-2.4346, v_lat:0, v_lon:0 },
  ] } }));
  await page.evaluate(() => {
    window.DeviceOrientationEvent = class extends Event {};
    const stream = document.createElement('canvas').captureStream();
    Object.defineProperty(navigator, 'mediaDevices', { configurable:true, value:{ getUserMedia: async () => stream } });
  });
  const face = (heading, beta) => page.evaluate(([h, b]) => { for (let i = 0; i < 25; i += 1) { const e = new Event('deviceorientation'); e.webkitCompassHeading = h; e.beta = b; window.dispatchEvent(e); } }, [heading, beta]);
  await page.locator('[data-layer-chip="train"]').click();
  await page.locator('#aircraft-drawer-tab').click();
  await page.locator('[data-sub-action="camera"]:visible').click();
  await face(0, 90);
  const coming = page.locator('.ar-label[data-ar-id="nr:coming"]');
  await expect(coming).toContainText('To Leeds');
  await expect(coming).toContainText('1A23 · Northern');
  await expect(coming).toContainText(/passes right by you in ~1 min/);
  await expect(coming).toHaveClass(/is-approaching/);
  await expect(page.locator('#ar-hint')).toContainText('Next past you: Leeds train in ~1 min, ahead.');
  // The freight is off to the right: an arrow says so.
  await expect(page.locator('.ar-edge-right')).toContainText('Freight to Basford Hall Yard');
  // Turn to face it: labelled as freight, and nothing claimed about its movement.
  await face(90, 90);
  const freight = page.locator('.ar-label[data-ar-id="nr:freight"]');
  await expect(freight).toHaveClass(/ar-freight/);
  await expect(freight).not.toHaveClass(/is-approaching/);
  await expect(page.locator('.ar-edge-left')).toContainText('To Leeds');
});

test('each aircraft carries an ATC-style data block: callsign, type, level, trend and speed', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'aircraft-live-1');
    const now = Date.now();
    const plane = (id, extra) => ({ ...first, cool_category:null, cool_score:0, cool_label:null, lat:52.2, lon:-1.4, ...extra, id });
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[
      plane('ac-cruise', { name:'BAW123', aircraft_model:'Airbus A320', aircraft_type_code:'A320', altitude_ft:35020, vertical_rate_fpm:-900, speed:452.4, speed_unit:'kt', last_updated:new Date(now-5000).toISOString() }),
      plane('ac-low', { name:'GBJXZ', aircraft_model:'', aircraft_type_code:'C172', altitude_ft:2340, vertical_rate_fpm:0, speed:96, speed_unit:'kt', lat:52.4, last_updated:new Date(now-5000).toISOString() }),
      plane('ac-old', { name:'RRR2129', aircraft_model:'Airbus A330 MRTT', aircraft_type_code:'A332', altitude_ft:275, vertical_rate_fpm:-576, speed:123, speed_unit:'kt', lat:52.6, last_updated:new Date(now-7*60000).toISOString() }),
    ] }) });
    document.getElementById('map').classList.add('show-aircraft-data');
  });
  const block = id => page.locator(`.aerial-marker-wrap`).filter({ has: page.locator(`.ac-callsign`, { hasText: id }) });
  await expect(block('BAW123').locator('.ac-type')).toHaveText('A320');
  await expect(block('BAW123').locator('.ac-data')).toHaveText('FL350 ↓ 452kt');
  await expect(block('BAW123').locator('.ac-data')).toBeVisible();
  await expect(block('GBJXZ').locator('.ac-type')).toHaveText('CESSNA 172');
  await expect(block('GBJXZ').locator('.ac-data')).toHaveText('2,300ft 96kt');
  // Not heard from for 7 minutes: faded, so an old position never looks live.
  await expect(block('RRR2129').locator('.aerial-map-marker')).toHaveClass(/is-stale/);
  await expect(block('BAW123').locator('.aerial-map-marker')).not.toHaveClass(/is-stale/);
});

test('aircraft filter drawer on the right: pulls out, filters, goes back in', async ({ page }) => {
  await expect(page.locator('#aircraft-drawer')).toBeHidden();
  await page.locator('[data-layer-chip="aircraft"]').click();
  await expect(page.locator('#aircraft-drawer-tab')).toBeVisible();
  await expect(page.locator('#aircraft-drawer-tab')).toHaveAttribute('aria-expanded', 'false');
  await page.locator('#aircraft-drawer-tab').click();
  await expect(page.locator('#aircraft-drawer-tab')).toHaveAttribute('aria-expanded', 'true');
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'aircraft-live-1');
    const air = extra => ({ ...first, cool_category:null, cool_subtype:null, cool_score:0, cool_candidate:false, cool_badge:null, cool_theme:null, last_updated:new Date(Date.now()-3000).toISOString(), ...extra });
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[
      air({ id:'f-typhoon', name:'TYPHOON1', aircraft_model:'Eurofighter Typhoon', aircraft_type_code:'EUFI', altitude_ft:18000, speed:420,
            cool_category:'air', cool_subtype:'combat-aircraft', cool_score:100, cool_candidate:true, cool_badge:'FAST JET', cool_theme:'air' }),
      air({ id:'f-a380', name:'BAW11', aircraft_model:'Airbus A380-800', aircraft_type_code:'A388', altitude_ft:36000, speed:480, lat:52.2,
            cool_category:'air', cool_subtype:'rare-airliner', cool_score:82, cool_candidate:true, cool_badge:'SUPERJUMBO', cool_theme:'air' }),
      air({ id:'f-heli', name:'HELI1', aircraft_model:'Airbus H135', aircraft_type_code:'EC35', altitude_ft:1500, speed:110, lat:52.4 }),
      air({ id:'f-a320', name:'EZY1', aircraft_model:'Airbus A320', aircraft_type_code:'A320', altitude_ft:35000, speed:450, lat:52.6 }),
    ] }) });
  });
  const shown = () => page.locator('.aerial-marker-wrap .ac-callsign');
  await expect(shown()).toHaveCount(4);
  const pick = async (label, names) => {
    await page.locator('#aircraft-drawer button[data-aircraft-filter]', { hasText:label }).click();
    await expect(shown()).toHaveText(names);
  };
  await pick('Military', ['TYPHOON1']);           // not the A380
  await pick('Big and rare', ['BAW11']);
  await pick('Helicopters', ['HELI1']);
  await pick('Below 10,000 ft', ['HELI1']);
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('Below 10,000 ft');
  await page.locator('#aircraft-drawer button[data-aircraft-filter]', { hasText:'All aircraft' }).click();
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('Filter');
  await expect(shown()).toHaveCount(4);
  expect((await shown().allTextContents()).sort()).toEqual(['BAW11', 'EZY1', 'HELI1', 'TYPHOON1']);
  // It goes back in.
  await page.locator('#aircraft-drawer-tab').click();
  await expect(page.locator('#aircraft-drawer-tab')).toHaveAttribute('aria-expanded', 'false');
});

test('the Filter drawer also filters trains, buses, roads and operators', async ({ page }) => {
  for (const layer of ['train', 'bus', 'road']) {
    const chip = page.locator(`[data-layer-chip="${layer}"]`);
    if ((await chip.getAttribute('aria-pressed')) !== 'true') await chip.click();
  }
  await waitForViewportRequestsToSettle(page);
  await page.evaluate(() => {
    const base = window.__fixtureSnapshot.activities;
    const train = base.find(row => row.id === 'train-live-1'), bus = base.find(row => row.id === 'bus-live-7');
    const now = new Date(Date.now() - 3000).toISOString();
    const t = extra => ({ ...train, cool_subtype:null, cancelled_at:null, delay_minutes:0, last_updated:now, ...extra });
    const b = extra => ({ ...bus, last_updated:now, ...extra });
    const road = extra => ({ kind:'event', type:'road', name:'Roadworks', lat:52.1, lon:-0.8, last_updated:now, ...extra });
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[
      t({ id:'tr-pass', name:'1A23', headcode:'1A23', operator:'Avanti West Coast', lat:52.05 }),
      t({ id:'tr-late', name:'1B45', headcode:'1B45', operator:'CrossCountry', delay_minutes:12, lat:52.10 }),
      t({ id:'tr-cxl', name:'2C67', headcode:'2C67', operator:'CrossCountry', cancelled_at:now, lat:52.15 }),
      t({ id:'tr-frt', name:'6M87', headcode:'6M87', operator:'Freightliner', cool_subtype:'freight', lat:52.20 }),
      // Not carrying passengers, and not freight: leaf-clearing, empty coaches, a light engine.
      t({ id:'tr-rhtt', name:'3S12', headcode:'3S12', operator:'Network Rail', lat:52.22 }),
      t({ id:'tr-ecs', name:'5Z11', headcode:'5Z11', operator:'Avanti West Coast', train_category:'EE', lat:52.24 }),
      t({ id:'tr-loco', name:'0Z10', headcode:'0Z10', operator:'GB Railfreight', lat:52.26 }),
      t({ id:'tr-eurostar', name:'9O12', headcode:'9O12', operator:'Eurostar', lat:52.28 }),
      b({ id:'bus-1', name:'Bus 7', operator:'Arriva Midlands', lat:52.03 }),
      b({ id:'coach-1', name:'National Express 420', operator:'National Express', lat:52.07 }),
      road({ id:'rd-closed', impact:{ active:true, rank:3, what:'closure' } }),
      road({ id:'rd-later', impact:{ active:false, rank:1, what:'roadworks' }, lat:52.2 }),
    ] }) });
  });
  const count = () => page.locator('#map').getAttribute('data-activity-count');
  await expect.poll(count).toBe('11');              // roads show what is happening now: not the works starting later
  await page.locator('#aircraft-drawer-tab').click();
  const pick = async (label, expected) => {
    await page.locator('#aircraft-drawer button[data-map-filter]', { hasText:label }).click();
    await expect.poll(count).toBe(expected);
  };
  await pick('Freight', '4');                       // 1 freight + 2 buses + 1 road
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('Freight');
  await pick('Cancelled', '4');
  await pick('Late (5+ min)', '5');                 // late and cancelled
  await expect(page.locator('[data-late-only]')).toHaveAttribute('aria-pressed', 'true');
  await pick('Passenger', '7');                     // 1, 2 and 9 headcodes: not 3, 5 or 0
  await pick('Coaches only', '6');
  await pick('All dates', '7');
  await pick('Closures', '6');
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('3 filters');
  await page.locator('#drawer-operator').selectOption('CrossCountry');
  await expect.poll(count).toBe('2');               // operator applies to everything
  await page.locator('#drawer-operator').selectOption('all');
  for (const label of ['All trains', 'All buses', 'Current incidents']) await page.locator('#aircraft-drawer button[data-map-filter]', { hasText:label }).click();
  await expect.poll(count).toBe('11');
  await expect(page.locator('#aircraft-drawer-label')).toHaveText('Filter');
});

test('a plane on the runway says landing, taking off or on runway, never "0ft"', async ({ page }) => {
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await waitForViewportRequestsToSettle(page);
  const send = rows => page.evaluate(rows => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'aircraft-live-1');
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities: rows.map(extra => ({
      ...first, cool_category:null, cool_score:0, cool_label:null, aircraft_model:'Airbus A320', aircraft_type_code:'A320', speed_unit:'kt', bearing:150, position_source:'ADS-B', ...extra })) }) });
  }, rows);
  const t = new Date(Date.now() - 4000).toISOString();
  await send([
    { id:'ac-roll', name:'EZY72GD', altitude_ft:0, vertical_rate_fpm:0, speed:122, lat:52.45, last_updated:t },
    { id:'ac-land', name:'BAW1', altitude_ft:75, vertical_rate_fpm:-700, speed:138, lat:52.5, last_updated:t },
    { id:'ac-taxi', name:'TOM2', altitude_ft:0, vertical_rate_fpm:0, speed:15, lat:52.55, last_updated:t },
    { id:'ac-park', name:'RYR3', altitude_ft:-25, status:'On ground', speed:0, lat:52.6, last_updated:t },
    // As at Heathrow: on the ground, no altitude, creeping at 3.8 kt.
    { id:'ac-push', name:'BAW293', altitude_ft:null, vertical_rate_fpm:null, status:'On ground', speed:3.8, lat:52.65, last_updated:t },
  ]);
  const data = name => page.locator('.aerial-marker-wrap').filter({ has: page.locator('.ac-callsign', { hasText:name }) }).locator('.ac-data');
  await expect(data('EZY72GD')).toHaveText('On runway 122kt');
  await expect(data('BAW1')).toHaveText('Landing 138kt');
  await expect(data('TOM2')).toHaveText('Taxiing 15kt');
  // Parked: left off the map.
  await expect(page.locator('.ac-callsign', { hasText:'RYR3' })).toHaveCount(0);
  await expect(data('BAW293')).toHaveText('Taxiing 4kt');
  // The next report is faster and still on the ground: a take-off roll.
  await send([{ id:'ac-roll', name:'EZY72GD', altitude_ft:0, vertical_rate_fpm:0, speed:131, lat:52.45, last_updated:new Date(Date.now()-1000).toISOString() }]);
  await expect(data('EZY72GD')).toHaveText('Taking off 131kt');
  await expect(page.locator('.ac-data').filter({ hasText:/\b0ft\b/ })).toHaveCount(0);
  // The panel says it in words, not "holding level at 0 feet".
  await page.locator('.aerial-map-marker.aerial-aircraft').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-panel')).toContainText('This Airbus A320 is taking off at 131 knots, heading south-east.');
  await expect(page.locator('#detail-panel')).toContainText(/Altitude\s*Taking off/);
  await expect(page.locator('#detail-panel')).not.toContainText(/\b0 (feet|ft)\b/);
});

test('at Birmingham a plane on the runway reads the airport height, not flying at 341 ft', async ({ page }) => {
  // Birmingham is 341 ft above sea level: on a normal day a plane on its
  // runway reports about 341 ft.
  await page.route('**/api/airports*', route => route.fulfill({ json:[
    { name:'Birmingham', iata:'BHX', lat:52.4539, lon:-1.7480, elevation_ft:341, path:'/airport/birmingham-bhx' }] }));
  await page.locator('[data-layer-toggle="aircraft"]').click();
  await waitForViewportRequestsToSettle(page);
  const send = rows => page.evaluate(rows => {
    const first = window.__fixtureSnapshot.activities.find(row => row.id === 'aircraft-live-1');
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities: rows.map(extra => ({
      ...first, cool_category:null, cool_score:0, cool_label:null, aircraft_model:'Airbus A320', aircraft_type_code:'A320', aircraft_category:null,
      speed_unit:'kt', bearing:330, position_source:'ADS-B', status:'Airborne', ...extra })) }) });
  }, rows);
  const t = new Date(Date.now() - 4000).toISOString();
  const base = Date.now() - 40000, t0 = new Date(base).toISOString(), later = seconds => new Date(base + seconds * 1000).toISOString();
  await send([
    { id:'bhx-roll', name:'EZY72GD', lat:52.4500, lon:-1.7420, altitude_ft:350, vertical_rate_fpm:0, speed:122, last_updated:t },
    { id:'bhx-final', name:'BAW9', lat:52.4790, lon:-1.7750, altitude_ft:700, vertical_rate_fpm:-700, speed:145, bearing:150, last_updated:t },
    { id:'bhx-high', name:'RYR8', lat:52.4600, lon:-1.7500, altitude_ft:1300, vertical_rate_fpm:-700, speed:170, last_updated:t },
    // A rescue helicopter low over the sea, far from any airport.
    { id:'heli-sea', name:'RESCUE1', lat:53.40, lon:-3.50, altitude_ft:75, vertical_rate_fpm:0, speed:110,
      aircraft_model:'Leonardo AW189', aircraft_type_code:'A189', aircraft_category:'Helicopter / rotorcraft', last_updated:t },
    // As live at Birmingham: no altitude sent at all, and a runway speed. Some
    // taxiing planes report a wildly wrong speed, so a first report like this
    // says only "On ground" until the next one shows how fast it moved.
    { id:'bhx-noalt', name:'EZY682G', lat:52.4560, lon:-1.7520, altitude_ft:null, vertical_rate_fpm:0, speed:122, origin:'BHX', destination:'BFS', last_updated:t0 },
    { id:'bhx-noalt2', name:'TOM5', lat:52.4480, lon:-1.7400, altitude_ft:null, vertical_rate_fpm:null, speed:118, last_updated:t0 },
    // No altitude, far from any airport: the speed alone, never "0ft" or "On runway".
    { id:'cruise-noalt', name:'NOALT1', lat:53.00, lon:-1.00, altitude_ft:null, vertical_rate_fpm:null, speed:180, last_updated:t },
  ]);
  const data = name => page.locator('.aerial-marker-wrap').filter({ has: page.locator('.ac-callsign', { hasText:name }) }).locator('.ac-data');
  await expect(data('EZY72GD')).toHaveText('On runway 122kt');
  await expect(data('BAW9')).toHaveText('Landing 145kt');
  await expect(data('RYR8')).toHaveText('1,300ft ↓ 170kt');
  await expect(data('RESCUE1')).toHaveText('Low 110kt');
  await expect(data('EZY682G')).toHaveText('On ground');
  await expect(data('TOM5')).toHaveText('On ground');
  await expect(data('NOALT1')).toHaveText('180kt');
  await send([{ id:'bhx-roll', name:'EZY72GD', lat:52.4520, lon:-1.7450, altitude_ft:350, vertical_rate_fpm:0, speed:131, last_updated:new Date(Date.now()-1000).toISOString() }]);
  await expect(data('EZY72GD')).toHaveText('Taking off 131kt');
  await page.locator('.aerial-map-marker.aerial-aircraft').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-panel')).toContainText('This Airbus A320 is taking off from Birmingham Airport at 131 knots, heading north-west.');
  await expect(page.locator('#detail-panel')).not.toContainText(/350 (feet|ft)/);
  // Next reports. EZY682G covered 1 km in 10 s: really rolling, and its route
  // is from Birmingham. TOM5 crept 120 m in 18 s while still claiming 118 kt:
  // taxiing at 13 kt, as EZY682G did live.
  await send([
    { id:'bhx-noalt', name:'EZY682G', lat:52.46378, lon:-1.75937, altitude_ft:null, vertical_rate_fpm:0, speed:128, origin:'BHX', destination:'BFS', last_updated:later(10) },
    { id:'bhx-noalt2', name:'TOM5', lat:52.44908, lon:-1.7400, altitude_ft:null, vertical_rate_fpm:null, speed:118, last_updated:later(18) },
  ]);
  await expect(data('EZY682G')).toHaveText('Taking off 128kt');
  await expect(data('TOM5')).toHaveText('Taxiing 13kt');
  await page.locator('.aerial-marker-wrap').filter({ has: page.locator('.ac-callsign', { hasText:'TOM5' }) }).locator('.aerial-map-marker')
    .evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-panel')).toContainText('13 kt (from its movement; the feed said 118)');
  await expect(page.locator('#detail-panel')).toContainText('is taxiing at Birmingham Airport at 13 knots');
});

test('a train is drawn coach by coach in its operator colours with a compact card', async ({ page }) => {
  let mediaCalls = 0;
  page.on('request', request => { if (request.url().includes('/api/activity/train-live-1/media')) mediaCalls += 1; });
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{ available:true,
    runs:[{ headcode:'1A23', operator:'CrossCountry', origin:'Cardiff Central', destination:'Nottingham', status:'On time', calling_points:[] }],
    formation:{ class:'170', name:'Turbostar', traction:'diesel', operator:'CrossCountry', coaches_known:true, usual:[2,3], source:'Darwin (National Rail)',
      coaches:[{letter:'A',first:true,toilet:null},{letter:'B',first:false,toilet:'standard'},{letter:'C',first:false,toilet:'accessible'}] } } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const drawn = page.locator('#detail-train-picture .train-formation');
  await expect(drawn).toContainText('Class 170 Turbostar');
  await expect(drawn).toContainText('3 coaches');
  await expect(drawn.locator('.profile-coach')).toHaveCount(3);
  // Coach A leads, on the right; first class and both toilets are marked.
  await expect(drawn.locator('.profile-coach small').last()).toHaveText('A');
  await expect(drawn.locator('.coach-first')).toHaveCount(1);
  await expect(drawn.locator('.coach-wc')).toHaveCount(1);
  await expect(drawn.locator('[title="Accessible toilet"]')).toHaveCount(1);
  await expect(drawn).toHaveAttribute('aria-label', 'Class 170 Turbostar, 3 coaches');
  await expect(drawn).not.toContainText('published by National Rail');
  await page.locator('#detail-panel').screenshot({ path: process.env.FORMATION_SHOT || '/dev/null' }).catch(() => {});
  expect(mediaCalls).toBe(0);
});

test('without a published formation a train is drawn at its usual class length', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{ available:true,
    runs:[{ headcode:'1A23', operator:'Avanti West Coast', status:'On time', calling_points:[] }],
    formation:{ class:'390', name:'Pendolino', traction:'electric', operator:'Avanti West Coast', coaches_known:false, usual:[9,11], coaches:[] } } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const drawn = page.locator('#detail-train-picture .train-formation');
  await expect(drawn).toContainText('usually 9 or 11 coaches');
  await expect(drawn).toHaveAttribute('aria-label', 'Class 390 Pendolino, usually 9 or 11 coaches');
  await expect(drawn).not.toContainText('Not published');
  await expect(drawn.locator('.profile-coach')).toHaveCount(11);
});

test('an allocated Turbostar shows facilities without redundant explanatory copy', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{ available:true,
    runs:[{ headcode:'1A23', operator:'CrossCountry', status:'On time', calling_points:[] }],
    formation:{ class:'170', name:'Turbostar', traction:'diesel', operator:'CrossCountry', coaches_known:true, coaches_published:false,
      usual:[2,3], units:['170106'], source:'Allocated unit profile', facilities_typical:true, facilities_basis:'allocated_unit',
      facilities:{wifi:true,bicycle_spaces:true,wheelchair_spaces:true,toilets:true},
      facilities_source:'CrossCountry fleet information', facilities_source_url:'https://www.crosscountrytrains.co.uk/travel-information/on-board/about-our-trains',
      coaches:[{letter:'A',first:false,toilet:'standard'},{letter:'B',first:false,toilet:null},{letter:'C',first:false,toilet:'accessible',bicycle:true,wheelchair_space:true}] } } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const drawn = page.locator('#detail-train-picture .train-formation');
  await expect(drawn).toContainText('Class 170 Turbostar');
  await expect(drawn).toContainText('Wi-Fi');
  await expect(drawn).toContainText('Cycle spaces');
  await expect(drawn).toContainText('Wheelchair space');
  await expect(drawn).not.toContainText('Normally provided on the allocated unit');
  await expect(drawn).not.toContainText('may change on the day');
  await expect(drawn.locator('.formation-units b')).toHaveText(['170106']);
  await expect(drawn.locator('.profile-coach small')).toHaveText(['C','B','A']);
  await expect(drawn.locator('[title="Cycle spaces"]')).toHaveCount(2); // global facility and Coach C
  await expect(drawn).not.toContainText('published by National Rail');
});

test('a CrossCountry Turbostar shows class facilities compactly when its unit is unavailable', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{ available:true,
    runs:[{ headcode:'1L54', operator:'CrossCountry', status:'Late', calling_points:[] }],
    formation:{ class:'170', name:'Turbostar', traction:'diesel', operator:'CrossCountry', coaches_known:false, coaches_published:false,
      usual:[2,3], units:[], source:'Operator class profile', facilities_typical:true, facilities_basis:'operator_class',
      facilities:{wifi:true,bicycle_spaces:true,wheelchair_spaces:true,toilets:true},
      facilities_source:'CrossCountry fleet information', facilities_source_url:'https://www.crosscountrytrains.co.uk/travel-information/on-board/about-our-trains', coaches:[] } } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const drawn = page.locator('#detail-train-picture .train-formation');
  await expect(drawn).toContainText('Wi-Fi');
  await expect(drawn).not.toContainText('Normally provided on CrossCountry Class 170 trains');
  await expect(drawn).not.toContainText('Exact coaches are not published');
  await expect(drawn.locator('.profile-coach')).toHaveCount(3);
});

test('each kind of freight gets its own wagons', async ({ page }) => {
  const kinds = { A0:'Coal', B4:'Aggregates', H9:'Containers', H2:'Cars and vans' };
  for (const [category, cargo] of Object.entries(kinds)) {
    await page.unroute('**/api/activity/train-live-1/rail');
    await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json:{ activity:'train-live-1', detail:{ available:true,
      runs:[{ headcode:'6M00', operator:'DB Cargo UK', status:'On time', freight:{ category, cargo, tonnes:1600, traction:'Diesel' }, calling_points:[] }] } } }));
    await page.goto('/?open=train-live-1');
    const drawn = page.locator('.train-formation.is-freight');
    await expect(drawn).toContainText(`${cargo} train`);
    await page.locator('#detail-panel .train-formation').screenshot({ path: process.env.FREIGHT_DIR ? `${process.env.FREIGHT_DIR}/freight-${category}.png` : '/dev/null' }).catch(() => {});
  }
});

test('a generated profile is built coach by coach with facilities under each coach', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{ available:true,
    runs:[{ headcode:'1M23', operator:'CrossCountry', status:'On time', calling_points:[] }],
    formation:{ class:'170', name:'Turbostar', traction:'diesel', operator:'CrossCountry', coaches_known:true, usual:[2,3], units:['170636','170518'],
      coaches:[{letter:'A',first:true,toilet:null},{letter:'B',toilet:'standard'},{letter:'C',toilet:'accessible'},
               {letter:'D'},{letter:'E',toilet:'standard'},{letter:'F',toilet:'accessible'}] } } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const drawn = page.locator('#detail-train-picture .train-profile-image');
  await expect(drawn.locator('.profile-coach')).toHaveCount(6);
  // Two 3-coach units: cab, middle, cab, then again. Coach A leads on the right.
  const pieces = await drawn.locator('.profile-coach img').evaluateAll(imgs => imgs.map(img => img.getAttribute('src').match(/(\d)\.webp$/)[1]).join(''));
  expect(pieces).toBe('012012');
  await expect(drawn.locator('.profile-coach small').last()).toHaveText('A');
  await expect(drawn.locator('.profile-coach').last().locator('.coach-first')).toHaveCount(1);
  await expect(drawn.locator('.profile-coach').nth(3).locator('.coach-accessible')).toHaveCount(1);   // coach C
  await expect(drawn.locator('.formation-units b')).toHaveText(['170636','170518']);
  // Each coach's label sits over its own image.
  const aligned = await drawn.locator('.profile-coach').evaluateAll(cells => cells.every(cell => {
    const img = cell.querySelector('img').getBoundingClientRect(), label = cell.querySelector('small').getBoundingClientRect();
    return Math.abs((label.left + label.right) / 2 - (img.left + img.right) / 2) < 2;
  }));
  expect(aligned).toBe(true);
  await drawn.screenshot({ path: process.env.PROFILE_SHOT || '/dev/null' }).catch(() => {});
});

test('an unpublished Pendolino is drawn at a length the class runs at', async ({ page }) => {
  await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{ available:true,
    runs:[{ headcode:'1A23', operator:'Avanti West Coast', status:'On time', calling_points:[] }],
    formation:{ class:'390', name:'Pendolino', traction:'electric', operator:'Avanti West Coast', coaches_known:false, usual:[9,11], coaches:[] } } } }));
  await page.locator('[data-layer-toggle="train"]').click();
  await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  const drawn = page.locator('#detail-train-picture .train-profile-image');
  await expect(drawn.locator('.profile-coach')).toHaveCount(11);
  await expect(drawn).toContainText('usually 9 or 11 coaches');
  await expect(drawn).not.toContainText('Not published for this train');
  await drawn.screenshot({ path: process.env.PROFILE_SHOT2 || '/dev/null' }).catch(() => {});
});

test('a station board shows official disruption messages, train problems first', async ({ page }) => {
  await page.route(/\/api\/places\/rail(%3A|:)MKC\/board/, route => route.fulfill({ json:{ board:{ mode:'network_rail', departures:[], arrivals:[],
    station_notices:[
      { category:'Train service', severity:'Minor', text:'Reduced service between Crewe and Stafford.', link:'https://www.nationalrail.co.uk/disruptions/crewe-20261125/' },
      { category:'Station', severity:'Normal', text:'The lift serving platform 12 is out of order.', link:null },
      { category:'Station', severity:'Normal', text:'<img src=x onerror=alert(1)>', link:'javascript:alert(1)' },
    ] } } }));
  await page.locator('#station-boards').click();
  const notices = page.locator('.station-notices');
  await expect(notices.locator('li')).toHaveCount(3);
  await expect(notices.locator('li').first()).toContainText('Reduced service between Crewe and Stafford.');
  await expect(notices.locator('li').first().locator('a')).toHaveAttribute('href', 'https://www.nationalrail.co.uk/disruptions/crewe-20261125/');
  // Text is never markup, and only https links are offered.
  await expect(notices.locator('img')).toHaveCount(0);
  await expect(notices.locator('li').nth(2).locator('a')).toHaveCount(0);
});

for (const [cls, operator, usual, pieces] of [
  ['150','Northern',[2],2],['150','Transport for Wales',[2],2],['150','Great Western Railway',[2],2],
  ['377','Southern',[4],4],['745','Greater Anglia',[12],0],
]) {
  test(`class ${cls} ${operator} is drawn from its generated profile`, async ({ page }) => {
    await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json: { activity:'train-live-1', detail:{ available:true,
      runs:[{ headcode:'2A23', operator, status:'On time', calling_points:[] }],
      formation:{ class:cls, name:null, traction:'electric', operator, coaches_known:false, usual, coaches:[] } } } }));
    await page.locator('[data-layer-toggle="train"]').click();
    await page.locator('.marker-bubble.marker-train').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
    const drawn = page.locator('#detail-train-picture .train-profile-image');
    await expect(drawn).toBeVisible();
    if (pieces) await expect(drawn.locator('.profile-coach')).toHaveCount(pieces);
    else await expect(drawn.locator('.train-profile-stage img')).toHaveAttribute('src', /class-745-greater-anglia\.webp$/);
    await expect.poll(() => drawn.locator('img').evaluateAll(imgs => imgs.every(i => i.complete && i.naturalWidth > 0))).toBe(true);
    const slug=operator.toLowerCase().replace(/[^a-z0-9]+/g,'-');
    await drawn.screenshot({ path: process.env.PROFILE_DIR ? `${process.env.PROFILE_DIR}/p-${cls}-${slug}.png` : '/dev/null' }).catch(() => {});
  });
}

test('a freight train shows the operator usual locomotive and container wagons for general merchandise', async ({ page }) => {
  const draw = async (operator, category, cargo) => {
    await page.unroute('**/api/activity/train-live-1/rail');
    await page.route('**/api/activity/train-live-1/rail', route => route.fulfill({ json:{ activity:'train-live-1', detail:{ available:true,
      runs:[{ headcode:'4M00', operator, status:'On time', freight:{ category, cargo, tonnes:1200, traction:'Diesel' }, calling_points:[] }] } } }));
    await page.goto('/?open=train-live-1');
    const drawn = page.locator('.train-formation.is-freight');
    await expect(drawn).toBeVisible();
    return drawn.locator('img').evaluateAll(imgs => imgs.map(i => i.getAttribute('src').split('/').pop()));
  };
  const gbrf = await draw('GB Railfreight', 'J8', 'General merchandise');
  expect(gbrf[0]).toBe('freight-class-66-gbrf.webp');
  expect(gbrf.slice(1).every(src => src === 'freight-wagon-intermodal.webp')).toBe(true);
  expect((await draw(null, 'J8', 'General merchandise'))[0]).toBe('freight-class-66-db-cargo.webp');
  // Colas has no picture: its locomotive stays drawn in Colas colours, not another company's.
  expect((await draw('Colas Rail', 'B4', 'Aggregates')).some(src => /class-66/.test(src))).toBe(false);
});

test('a bus journey says where it runs and always ends at its final stop and town', async ({ page }) => {
  await page.route('**/api/activity/bus-live-7/bus', route => route.fulfill({ json:{ activity:'bus-live-7', detail:{ mode:'matched_timetable', route:'4', destination:'Leicester', operator:'Arriva Midlands',
    origin:'Lutterworth Bus Station', final_stop:"St Margaret's Bus Station, Leicester", final_clock:'11:40',
    stops:[{name:'Lutterworth Bus Station',clock:'10:30',state:'passed'},{name:'Broughton Astley',clock:'10:45',state:'next'},{name:'Blaby',clock:'11:05',state:'upcoming'},
      {name:"St Margaret's Bus Station",clock:'11:40',state:'upcoming',after_gap:true}] } } }));
  await page.goto('/?open=bus-live-7');
  const head = page.locator('.transport-route-head');
  await expect(head.locator('strong')).toHaveText('Route 4');
  // Said once, under the title, with towns (not repeated under "Route 4").
  await expect(page.locator('#detail-subtitle')).toHaveText("Lutterworth Bus Station → St Margaret's Bus Station, Leicester");
  await expect(head.locator('.transport-route-ends')).toHaveCount(0);
  await expect(page.locator('.bus-stops li.stops-gap')).toHaveText(/More stops/);
  await expect(page.locator('.bus-stops li').last()).toContainText("St Margaret's Bus Station, Leicester");
  await expect(page.locator('.bus-stops li').last()).toContainText('11:40');
  await page.locator('#detail-intelligence').screenshot({ path: test.info().outputPath('bus-route.png') });
});

test('a late train says so at the top of its card, with the times it will really run', async ({ page }) => {
  const leg = { headcode:'1C40', operator:'East Midlands Railway', origin:'Leicester', destination:'Market Harborough', from_crs:'LEI', to_crs:'MHR',
    departs:'2026-12-02T08:13:00+00:00', arrives:'2026-12-02T08:26:00+00:00', platform:'3', towards:'St Pancras International', stops:1, running:true, delay_minutes:37 };
  await page.route('**/api/journeys/plan', route => route.fulfill({ json:{ status:'ok', provider:'Network Rail timetable', journeys:[
    { type:'Direct', changes:0, departs:'2026-12-02T08:41:00+00:00', arrives:'2026-12-02T09:07:00+00:00', duration_minutes:26, first_to_leave:false,
      legs:[{ ...leg, headcode:'1C42', departs:'2026-12-02T08:41:00+00:00', arrives:'2026-12-02T08:54:00+00:00', delay_minutes:0 }] },
    { type:'Direct', changes:0, departs:'2026-12-02T08:12:00+00:00', arrives:'2026-12-02T08:38:00+00:00', duration_minutes:26, delay_minutes:37,
      expected_departs:'2026-12-02T08:49:00+00:00', expected_arrives:'2026-12-02T09:15:00+00:00', legs:[leg] },
  ] } }));
  await page.locator('#journey-planner').click();
  await page.locator('[data-journey-mode="transit"]').click();
  await page.locator('[data-journey-use="bus"]').click();
  await page.locator('#journey-origin').fill('Leicester');
  await page.locator('#journey-destination').fill('Market Harborough');
  await page.locator('#journey-submit').click();
  const cards = page.locator('.rail-journey');
  await expect(cards).toHaveCount(2);
  await expect(cards.first().locator('small').first()).toHaveText('GETS YOU THERE FIRST');
  const late = cards.nth(1);
  await expect(late.locator('.journey-late-banner')).toHaveText('37 min late · leaves about 08:49');
  await expect(late.locator('.journey-option-head strong')).toContainText('08:49 → 09:15');
  await expect(late.locator('.journey-booked')).toContainText('08:12 → 08:38');
  await expect(late.locator('.journey-expected')).toHaveText(['08:50', '09:03']);
});

test('a train not due to start for a while is not shown at its platform', async ({ page }) => {
  const chip = page.locator('[data-layer-chip="train"]');
  if ((await chip.getAttribute('aria-pressed')) !== 'true') await chip.click();
  await waitForViewportRequestsToSettle(page);
  const starts = await page.evaluate(() => {
    const train = window.__fixtureSnapshot.activities.find(row => row.id === 'train-live-1');
    const now = Date.now(), at = ms => new Date(now + ms).toISOString();
    const t = extra => ({ ...train, cool_subtype:null, cancelled_at:null, last_updated:at(-3000), ...extra });
    window.__fixtureSocket.onmessage({ data: JSON.stringify({ ...window.__fixtureSnapshot, activities:[
      t({ id:'tr-soon', name:'2P53', headcode:'2P53', status:'Not started', delay_minutes:-8, estimate_started_at:at(8 * 60000), lat:52.05 }),
      t({ id:'tr-later', name:'2P55', headcode:'2P55', status:'Not started', delay_minutes:-59, estimate_started_at:at(59 * 60000), lat:52.10 }),
      t({ id:'tr-running', name:'1A23', headcode:'1A23', delay_minutes:2, lat:52.15 }),
    ] }) });
    return new Date(now + 8 * 60000).toLocaleTimeString('en-GB', { hour:'2-digit', minute:'2-digit' });
  });
  await expect.poll(() => page.locator('#map').getAttribute('data-activity-count')).toBe('2');   // not the one an hour off
  expect(starts).toMatch(/^\d\d:\d\d$/);
});

test('a selected bus has a Route button that keeps its route on the big map, as trains do', async ({ page }) => {
  await page.locator('[data-layer-toggle="bus"]').click();
  await page.locator('.marker-bubble.marker-bus').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#map')).toHaveAttribute('data-bus-route-stops','3');
  const route = page.locator('#detail-route-view');
  await expect(route).toBeVisible();
  await expect(route).toHaveAttribute('aria-label', 'Show the whole bus route on the map');
  await route.click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/route-view/);
  await expect(page.locator('#detail-route-peek')).toBeVisible();
  await expect(page.locator('#detail-route-peek-title')).not.toHaveText('Selected bus');
  await expect(page.locator('#map')).toHaveAttribute('data-bus-route-stops','3');         // still on the map
  await page.locator('#detail-route-fit').click();
  await page.locator('#detail-route-restore').click();                                     // back to the details
  await expect(page.locator('#detail-sidebar')).not.toHaveClass(/route-view/);
  await expect(page.locator('#detail-intelligence .bus-stops')).toBeVisible();
  await page.locator('#detail-close').click();                                              // closing still clears it
  await expect(page.locator('#map')).not.toHaveAttribute('data-bus-route-stops', /./);
});

test('a plane with a known route has a Route button that shows where it left and where it is going', async ({ page }) => {
  await page.route('**/api/activity/aircraft-live-3/flight-route*', route => route.fulfill({ json:{ found:true, route:{
    origin:{ name:'London Stansted', iata:'STN', icao:'EGSS', lat:51.885, lon:0.235 },
    destination:{ name:'Dublin', iata:'DUB', icao:'EIDW', lat:53.421, lon:-6.27 }, via:[] } } }));
  await page.locator('#search').fill('Ryanair');
  await page.locator('#search-go').click();
  await page.getByRole('button',{name:/RYR1YY/}).click();
  await expect(page.locator('#detail-subtitle')).toHaveText('London Stansted (STN) → Dublin (DUB)');
  await expect(page.locator('#map')).toHaveAttribute('data-aircraft-route','STN-DUB');
  const route = page.locator('#detail-route-view');
  await expect(route).toBeVisible();
  await expect(route).toHaveAttribute('aria-label','Show the whole flight route on the map');
  await route.click();
  await expect(page.locator('#detail-sidebar')).toHaveClass(/route-view/);
  await expect(page.locator('#detail-route-peek-title')).toHaveText('RYR1YY');
  await page.locator('#detail-route-fit').click();
  await page.locator('#detail-route-close').click();
  await expect(page.locator('#map')).not.toHaveAttribute('data-aircraft-route', /./);
});

test('a plane whose airports are not placed has no Route button', async ({ page }) => {
  await page.locator('#search').fill('Ryanair');
  await page.locator('#search-go').click();
  await page.getByRole('button',{name:/RYR1YY/}).click();
  await expect(page.locator('#detail-subtitle')).toHaveText('London Stansted (STN) → Dublin (DUB)');   // the fixture route has no positions
  await expect(page.locator('#detail-route-view')).toBeHidden();
});

test('a phone load keeps its layout still while the app starts', async ({ browser }) => {
  // The open panel used to paint 525px tall and then drop to the tab bar once
  // app.js ran (layout shift ~0.35), and the map credits folded a frame late.
  const context = await browser.newContext({ viewport:{ width:390, height:844 }, isMobile:true, hasTouch:true });
  const page = await context.newPage();
  await installAppFixture(page);
  await page.route(/\/static\/app\.js/, async route => { await new Promise(done => setTimeout(done, 1500)); await route.fallback(); });
  await page.addInitScript(() => {
    window.__cls = 0;
    new PerformanceObserver(list => { for (const entry of list.getEntries()) if (!entry.hadRecentInput) window.__cls += entry.value; })
      .observe({ type:'layout-shift', buffered:true });
  });
  await page.goto('http://radar.test/');
  await expect(page.locator('#workspace-shell')).toHaveClass(/js-ready/, { timeout:10000 });
  await page.waitForTimeout(800);
  expect(await page.evaluate(() => window.__cls)).toBeLessThan(0.1);
  await context.close();
});

test('Post on X opens a post already written for a train or a plane, and not for a bus', async ({ page, context }) => {
  await context.route('https://x.com/**', route => route.fulfill({ body:'ok' }));
  await page.route('**/api/share/**', route => route.fulfill({ json:{ near:'Near Milton Keynes', sensitive:false } }));
  await page.locator('[data-layer-toggle="train"]').click();
  const placeLoaded = page.waitForResponse(response => response.url().includes('/api/share/'));
  await page.locator('.marker-bubble.marker-train').first().evaluate(el=>el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await expect(page.locator('#post-x')).toBeVisible();
  await placeLoaded;
  await page.waitForTimeout(50);
  const [trainPost] = await Promise.all([page.waitForEvent('popup'), page.locator('#post-x').click()]);
  await trainPost.waitForURL(/x\.com/);
  const train = new URL(trainPost.url());
  expect(train.origin + train.pathname).toBe('https://x.com/intent/post');
  expect(train.searchParams.get('text')).toMatch(/^🚆 Live now: .+\n\n#trainspotting$/s);
  expect(train.searchParams.get('text')).toContain('Near Milton Keynes');
  expect(train.searchParams.get('url')).toContain('/live/train-live-1');
  await trainPost.close();

  await page.getByRole('button', { name: /Discover/ }).click();
  await page.locator('.aerial-map-marker.aerial-aircraft').first().evaluate(el => el.dispatchEvent(new MouseEvent('click', { bubbles:true })));
  await expect(page.locator('#detail-panel')).toContainText('Eurofighter Typhoon');
  const [planePost] = await Promise.all([page.waitForEvent('popup'), page.locator('#post-x').click()]);
  await planePost.waitForURL(/x\.com/);
  const plane = new URL(planePost.url()).searchParams.get('text');
  expect(plane).toMatch(/^✈️ Overhead now: .*a Eurofighter Typhoon.*#avgeek/s);
  // One stat a line, set apart from the headline and the tags.
  expect(plane).toMatch(/\n\n.+ ft.*\n💨 \d+ kt \(\d+ mph\)/s);
  expect(plane).toMatch(/\n\n#avgeek/);
  expect(plane).toContain('fast jet');   // the map's capital badge, not shouted in the post
  expect(plane).toMatch(/#avgeek #MilAviation$/);   // military aircraft get the military tag, in readable capitals
  await planePost.close();

  await page.locator('#detail-close').click();
  await page.getByRole('button', { name: /^Map/ }).first().click();
  await page.locator('[data-layer-toggle="bus"]').click();
  await page.locator('.marker-bubble.marker-bus').first().evaluate(el=>el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
  await expect(page.locator('#share-activity')).toBeVisible();
  await expect(page.locator('#post-x')).toBeHidden();
});
