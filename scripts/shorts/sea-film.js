// 7. A plane that lands in the sea and keeps going: Barra Airport, whose runways are a beach the tide covers twice a day. In the look of `high` (from the side, camera
// alongside, glowing path), but in sunshine. The sea, sand, tide, sky and reflections are worked out for every dot by a shader, in metres; the plane, spray and island are pictures.
{ let gl, U, sheet, PIC = {}; const SKY = '#4fd0ff', GOLD = '#ffc861', F = 1800, D = 30, PX = F / D, HZ = 960, CAM = 4.2, LONG = 15.8, HIT = 1.45, GROUND = HZ + CAM * PX;
  const SHADER = `precision highp float; uniform sampler2D A; uniform float t,cx,tide,px,ph,tilt,shake,run,hz; const float F=1800.,D=30.,C=4.2; const vec3 SUN=vec3(.36,.52,.775);
    float h(vec2 p){p=fract(p*vec2(.1031,.1030));p+=dot(p,p.yx+33.33);return fract((p.x+p.y)*p.x*7.13);}
    float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),f.x),f.y);}
    float fbm(vec2 p){float s=0.,a=.5;for(int i=0;i<5;i++){s+=a*n(p);p=mat2(1.6,1.2,-1.2,1.6)*p+vec2(17.3,9.1);a*=.5;}return s;}
    vec3 sky(vec3 d){float y=max(d.y,0.);vec3 c=mix(vec3(.66,.86,.97),vec3(.10,.40,.80),pow(clamp(y*2.1,0.,1.),.62));
      vec2 q=vec2(d.x+cx*.00016,y*1.9)/(.35+y)*1.5;float f=fbm(q*2.1+vec2(3.,7.)),m=smoothstep(.50,.78,f)*smoothstep(.0,.10,y);float lit=fbm(q*2.1+vec2(3.1,6.86));
      c=mix(c,mix(vec3(.74,.82,.90),vec3(1.03),smoothstep(-.06,.1,f-lit)),m*.92);float s=max(dot(d,normalize(SUN)),0.);return c+vec3(1.,.93,.75)*(pow(s,420.)*2.+pow(s,9.)*.13);}
    // Waves: height and slope, several sizes, fading with distance so that nothing sparkles falsely.
    float wave(vec2 p,float far){float a=0.;a+=.55*n(p*vec2(.34,.55)+vec2(t*.5,-t*.7));a+=.28*n(p*vec2(.9,1.5)+vec2(-t*.8,-t*1.1))*smoothstep(260.,60.,far);a+=.13*n(p*vec2(2.3,3.6)+vec2(t*1.3,-t*1.5))*smoothstep(110.,20.,far);a+=.06*n(p*vec2(6.,9.)+vec2(t*2.,-t*2.))*smoothstep(50.,9.,far);return a;}
    float sand(vec2 p){return -.34+.30*(fbm(p*vec2(.045,.075)+4.)-.5)+ -.9*smoothstep(70.,420.,p.y)+.02*n(p*vec2(.8,2.5));}
    vec4 plane(vec2 w){vec2 q=w-vec2(px,ph);float c=cos(tilt),s=sin(tilt);q=mat2(c,-s,s,c)*q;vec2 uv=vec2((q.x)/15.8+.5406,1.-(q.y/15.8*1602./672.));if(uv.x<0.||uv.x>1.||uv.y<0.||uv.y>1.)return vec4(0.);return texture2D(A,uv);}
    void main(){vec2 o=vec2(gl_FragCoord.x,1920.-gl_FragCoord.y)+vec2(sin(t*71.),cos(t*57.))*shake;vec3 d=normalize(vec3((o.x-540.)/F,(hz-o.y)/F,1.));vec3 col;
      if(d.y>-.0006){col=sky(vec3(d.x,max(d.y,.0),d.z));}
      else{float s=(C-tide)/-d.y;vec2 p=vec2(cx,0.)+vec2(d.x,d.z)*s;float far=p.y,e=.05+far*.004;
        float w=wave(p,far),wx=wave(p+vec2(e,0.),far),wz=wave(p+vec2(0.,e),far);float rough=mix(.42,.16,smoothstep(20.,300.,far));
        float swell=.16*(w-.5),lvl=tide+swell;
        float sb=C+.34;float ss=sb/-d.y;vec2 g=vec2(cx,0.)+vec2(d.x,d.z)*ss;float ground=sand(g);float depth=lvl-ground;
        // Wet sand with ripples and a shine.
        float rp=sin(g.y*5.+n(g*.7)*7.+g.x*.6)*.5+.5;float grain=n(g*vec2(9.,14.));vec3 dry=mix(vec3(.90,.82,.66),vec3(.77,.67,.50),fbm(g*.35))*(.90+.10*rp*smoothstep(90.,15.,far)+.07*(grain-.5)*smoothstep(50.,8.,far));
        float wet=smoothstep(.55,.0,-depth);vec3 floorc=dry*mix(1.,.72,wet);
        vec3 nn=normalize(vec3(-(wx-w)/e*rough,1.,-(wz-w)/e*rough));
        vec3 flat_=normalize(vec3((n(g*3.)-.5)*.03,1.,(n(g*3.+9.)-.5)*.03));
        float water=smoothstep(.0,.05,depth);vec3 nr=normalize(mix(flat_,nn,water));vec3 r=reflect(d,nr);r.y=abs(r.y)+.004;vec3 rc=sky(normalize(r));
        // The plane, mirrored.
        if(p.y<D){float u=(D-p.y)/max(r.z,.05);vec2 at=vec2(p.x+r.x*u,tide+r.y*u);vec4 m=plane(at);rc=mix(rc,m.rgb*.86,m.a*.95);}
        float fr=.03+.97*pow(1.-max(dot(-d,nr),0.),5.);
        float path=max(depth,0.)*2.3/max(.18,-d.y*1.6);vec3 through=exp(-path*vec3(.42,.07,.065));float ca=pow(1.-abs(2.*fbm(g*1.3+nn.xz*.9+t*.25)-1.),7.)*smoothstep(70.,8.,far);
        vec3 deep=mix(vec3(.05,.66,.72),vec3(.03,.33,.58),smoothstep(25.,260.,far));
        vec3 sea=mix(deep,mix(floorc,vec3(.80,.93,.82),.45)*(1.18+.6*ca),through);sea=mix(sea,rc,clamp(fr*.9,0.,.85));
        float glint=pow(max(dot(normalize(reflect(d,nn)),normalize(SUN)),0.),240.);sea+=vec3(1.,.95,.82)*glint*1.5;
        float cap=smoothstep(.69,.80,w+.13*fbm(p*2.))*smoothstep(8.,30.,far)*.55;sea=mix(sea,vec3(.97,.99,1.),cap*smoothstep(.2,.45,depth));
        vec3 beach=mix(floorc,rc,wet*clamp(fr*1.1+.05,0.,.72));
        float edge=smoothstep(.0,.03,depth)*smoothstep(.13,.04,depth)*(.45+.55*n(g*vec2(3.,6.)));
        col=mix(beach,sea,water);col=mix(col,vec3(.98,1.,1.),clamp(edge,0.,1.)*.85*smoothstep(160.,40.,far));
        // The plane's shadow.
        vec2 k=vec2((g.x-px+1.4)/7.5,(g.y-D+.6)/2.2);float up=max(ph-tide,0.);col*=1.-.42*exp(-dot(k,k)*2.2/(1.+up*.25))*mix(1.,.45,clamp(up/5.,0.,1.));
        col=mix(col,vec3(.66,.86,.97),smoothstep(300.,3000.,far)*.6);}
      // Sun on the lens side.
      gl_FragColor=vec4(pow(clamp(col,0.,1.),vec3(.96)),1.);}`;
  const SPEED = 24, height = (t) => (t < HIT ? 5.2 * (1 - t / HIT) ** 1.15 : 0.12 * Math.exp(-(t - HIT) * 3) * Math.abs(Math.sin((t - HIT) * 9))), BED = -0.36;
  const gone = (t) => (t < HIT + 0.2 ? SPEED * t : SPEED * (HIT + 0.2) + (SPEED / 0.16) * (1 - Math.exp(-0.16 * (t - HIT - 0.2))) * 1), pace = (t) => (gone(t + 0.02) - gone(t)) / 0.02;
  const film = { name: 'sea', secs: 3.6, bells: [[0, 0.6], [HIT, 1]], whoosh: [], sounds: [{ name: 'engine', src: 'sea-engine.mp3', at: 0, gain: 0.5 }, { name: 'splash', src: 'sea-splash.mp3', at: HIT - 0.04, gain: 0.95 }], tideAt: () => 0,
    async setup() { const pic = async (src) => { const m = new Image(); m.src = src; await m.decode(); return m; }; for (const n of ['plane', 'splash', 'island']) PIC[n] = await pic(`sea-${n}.png`);
      sheet = new OffscreenCanvas(1080, 1920); gl = sheet.getContext('webgl', { preserveDrawingBuffer: true }); const prog = gl.createProgram(); for (const [k, src] of [[gl.VERTEX_SHADER, 'attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}'], [gl.FRAGMENT_SHADER, SHADER]]) { const s = gl.createShader(k); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s)); gl.attachShader(prog, s); }
      gl.linkProgram(prog); gl.useProgram(prog); gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW); const a = gl.getAttribLocation(prog, 'p'); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, gl.createTexture()); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, PIC.plane); for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
      const at = {}; U = (o) => { for (const [k, v] of Object.entries(o)) gl.uniform1f(at[k] ??= gl.getUniformLocation(prog, k), v); gl.drawArrays(gl.TRIANGLES, 0, 3); };
      film.fx = [['start', 0, 1], ['rise', 0, 0.8], ['hit', HIT, 1], ['sweep', HIT, 1], ['hit', HIT + 0.12, 0.6]]; return {}; },
    draw(t) { const after = (a, k) => (t >= a ? Math.exp(-(t - a) * k) : 0), x = gone(t), cx = x - 0.45 + 0.25 * Math.sin(t * 0.9), h = height(t), thump = after(HIT, 4), tide = film.tideAt(t), shake = 3 + 22 * thump, tilt = mix(0.075, 0, ease(span(t, HIT - 0.15, HIT + 0.5)));
      const hz = HZ + 90 * (1 - ease(span(t, 0, HIT))) - 26 * thump, low = (m, z = D) => hz + (CAM - m) * F / z, X = (m) => 540 + (m - cx) * PX, sx = Math.sin(t * 71) * shake, sy = Math.cos(t * 57) * shake;
      U({ t, cx, tide, px: x, ph: h + BED, tilt, shake, run: 0, hz }); g.globalAlpha = 1; g.drawImage(sheet, 0, 0);
      g.save(); g.translate(-sx, -sy);
      for (const [off, k, z, a] of [[-500, 0.62, 3400, 0.7], [-160, 1.05, 1900, 1]]) { const w = PIC.island.width * k, ht = PIC.island.height * k; g.globalAlpha = 1; g.drawImage(PIC.island, 540 + off - w * 0.42 - cx * F / z, hz + 5 - ht, w, ht); if (a < 1) { g.globalAlpha = 0.4; g.fillStyle = '#a9d9f3'; g.globalCompositeOperation = 'source-atop'; g.globalCompositeOperation = 'source-over'; } } g.globalAlpha = 1;
      track(t, x, X, low); const top = low(tide) - 2, dip = low(h + BED) > top; for (const under of dip ? [1, 0] : [0]) { g.save(); if (dip) { g.beginPath(); if (under) g.rect(-60, top, 1200, 300); else { g.moveTo(-60, -60); for (let k = -60; k <= 1140; k += 12) g.lineTo(k, top + 4 * Math.sin(k * 0.05 + t * 19) + 3 * Math.sin(k * 0.13 - t * 27)); g.lineTo(1140, -60); } g.clip(); } jet(t, X(x), low(h + BED), tilt, under ? 0.22 : 1); g.restore(); } spray(t, X, x, low(tide)); g.restore();
      for (const [late, size, dx, dy, flip, al] of [[0, 1.5, 30, 20, 0, 1], [0.05, 1.05, -40, 30, 1, 0.9], [0.12, 2.5, 190, 190, 0, 0.9]]) { const u = (t - HIT - late) / 0.95; if (u <= 0 || u >= 1) continue; const k = size * (0.25 + 0.95 * u ** 0.45), w = 1200 * k, ht = 594 * k * (1.25 - 0.35 * u); g.save(); g.globalAlpha = al * (1 - ease(span(u, 0.3, 1))); g.translate(X(x) + dx - 330 * u * (flip ? -0.5 : 1), low(tide) + dy + 120 * u * u); if (flip) g.scale(-1, 1); g.drawImage(PIC.splash, -w * 0.9, -ht * 0.95, w, ht); g.restore(); }
      drops(t);
      const q = g.createLinearGradient(0, 0, 0, 620); q.addColorStop(0, '#02183ad8'); q.addColorStop(0.6, '#02183a80'); q.addColorStop(1, '#02183a00'); g.fillStyle = q; g.fillRect(0, 0, 1080, 620); const q2 = g.createLinearGradient(0, 1420, 0, 1920); q2.addColorStop(0, '#02183a00'); q2.addColorStop(1, '#02183a70'); g.fillStyle = q2; g.fillRect(0, 1420, 1080, 500); Night.brand();
      const ft = Math.max(0, Math.round(h * 3.281)); title(1 + 0.05 * after(0, 6) + 0.06 * after(HIT, 6));
      if (t < HIT + 0.35) { const px = clamp(X(x) + 250, 0, 860), y = low(h + BED) - 470; if (y > 520) { Night.text(`${ft} ft`, 900, 620, 120, { al: 'center', c: SKY, glow: 20 }); } else Night.text(`${ft} ft`, 900, 620, 120, { al: 'center', c: SKY, glow: 20 }); } },
    cover() { film.draw(HIT + 0.25); } };
  const title = (k) => { Night.text('Is this plane landing', 540, 246, 100 * k, { al: 'center' }); Night.text('IN THE SEA?!', 540, 408, 156 * k, { al: 'center', c: GOLD, glow: 24 }); };
  // The path it flies: solid behind, dotted ahead, straight into the water.
  const track = (t, x, X, low) => { const a = 1 - span(t, HIT + 0.2, HIT + 0.9); if (a <= 0) return; const when = (m) => m / SPEED, pt = (m) => [X(m), low(Math.max(0, m > SPEED * HIT ? 0 : m < 0 ? 5.2 - m * 0.16 : height(when(m))) + 1.9 + BED)]; g.save(); g.lineCap = 'round'; g.strokeStyle = SKY; g.globalCompositeOperation = 'lighter'; const back = new Path2D(), on = new Path2D(); for (let k = 0; k <= 60; k += 1) { const p = pt(x - 14 + 14 * k / 60); k ? back.lineTo(...p) : back.moveTo(...p); const q = pt(x + (SPEED * HIT - x) * k / 60); k ? on.lineTo(...q) : on.moveTo(...q); } for (const [w, o] of [[34, 0.16], [14, 0.35], [6, 1]]) { g.lineWidth = w; g.globalAlpha = a * o; g.stroke(back); } if (x < SPEED * HIT) { g.globalAlpha = a; g.lineWidth = 13; g.setLineDash([2, 30]); g.stroke(on); g.setLineDash([]); } g.restore(); };
  const jet = (t, X0, Y0, tilt, al = 1) => { const k = LONG * PX / 1602, m = PIC.plane; g.save(); g.translate(X0, Y0); g.rotate(-tilt); g.scale(k, k); g.translate(-866, -668);
    for (const [px, y0, y1, far] of [[1161, 214, 452, 1], [1122, 170, 448, 0]]) { if (!far) { g.globalAlpha = al; g.drawImage(m, 0, 0); g.globalAlpha = 1; } if (al < 1) continue; const mid = (y0 + y1) / 2, R0 = (y1 - y0) / 2; g.fillStyle = '#1a222c'; g.globalAlpha = 0.2; if (!far) { g.beginPath(); g.ellipse(px, mid, 15, R0, 0, 0, 7); g.fill(); } else { g.save(); g.beginPath(); g.rect(px - 20, y0, 40, 84); g.clip(); g.beginPath(); g.ellipse(px, mid, 12, R0, 0, 0, 7); g.fill(); g.restore(); } for (let b = 0; b < 3; b += 1) for (let s = 0; s < 4; s += 1) { const an = t * 47 + b * 2.0944 + s * 0.14 + far; const yy = mid + Math.sin(an) * R0, xx = px + Math.cos(an) * 14; if (far && yy > y0 + 80) continue; g.globalAlpha = 0.16; g.lineWidth = 15; g.strokeStyle = '#10161d'; g.beginPath(); g.moveTo(px, far ? y0 + 84 : mid); g.lineTo(xx, yy); g.stroke(); } g.globalAlpha = 1; } g.restore(); };
  // Spray thrown back from the wheels, a new burst every few hundredths of a second.
  const spray = (t, X, x, y) => { if (t < HIT) return; const live = film.wet ? film.wet(t) : 1; for (const [wheel, big] of [[5.55, 0.5], [0.1, 1]]) for (let n = Math.max(0, Math.floor((t - HIT - 0.62) / 0.045)); n * 0.045 + HIT <= t; n += 1) { const b = HIT + n * 0.045, u = (t - b) / 0.62; if (u < 0 || u > 1) continue; const r = Math.sin(n * 91.7 + wheel) * 0.5 + 0.5, v = clamp(pace(b) / SPEED), k = big * (0.16 + (0.62 + 0.3 * r) * u ** 0.65) * mix(0.35, 1, v) * (1 + 0.9 * Math.exp(-(b - HIT) * 5)), w = 1200 * k, ht = 594 * k * (0.75 + 0.35 * r); g.globalAlpha = live * 0.62 * Math.min(1, u * 9) * (1 - u) ** 1.1; const px = X(gone(b) + wheel) + (x - gone(b)) * PX * 0.72; g.drawImage(PIC.splash, px - w * 0.93, y + 16 - ht * 0.94 * (1 - 0.25 * u * u), w, ht); } g.globalAlpha = 1; };
  // Drops flung at the camera.
  const drops = (t) => { const d = t - HIT; if (d < 0 || d > 1) return; g.save(); g.lineCap = 'round'; for (let n = 0; n < 260; n += 1) { const r = (k) => { const s = Math.sin(n * 127.1 + k * 311.7) * 43758.5; return s - Math.floor(s); }, a = -Math.PI * (0.06 + 0.88 * r(1)), v = 400 + 1900 * r(2), at = (e) => [500 + 260 * (r(3) - 0.5) + Math.cos(a) * v * e - 300 * e, 1215 + Math.sin(a) * v * e + 1900 * e * e], [x0, y0] = at(Math.max(0, d - 0.014)), [x1, y1] = at(d); g.globalAlpha = (0.35 + 0.5 * r(5)) * (1 - span(d, 0.45, 1)); g.strokeStyle = r(6) > 0.5 ? '#ffffff' : '#d9f2ff'; g.lineWidth = 1.5 + 7 * r(4) ** 4; g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke(); } g.restore(); };
  NIGHT.sea = film; }
