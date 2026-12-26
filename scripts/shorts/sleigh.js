// Santa's sleigh and three reindeer from the side, flying right, drawn on the page's canvas `g`.
// (x, y) is the middle of the team, k its size, a its tilt, t the time in seconds.
const tilted=(x,y,k,a,px,py)=>[x+k*(px*Math.cos(a)-py*Math.sin(a)),y+k*(px*Math.sin(a)+py*Math.cos(a))];
function sleigh(x,y,k,a,t,dish=true){
  for(let i=0;i<34;i++){const f=((i/34+t*.9)%1),[u,v]=tilted(x,y,k,a,-235-f*330,18+Math.sin(i*2.4+t*3)*(10+f*44));g.globalAlpha=(1-f)*.95;g.fillStyle=i%3?'#ffe08a':'#fff';g.beginPath();g.arc(u,v,(7-f*5)*k,0,7);g.fill()}g.globalAlpha=1;
  g.save();g.translate(x,y);g.rotate(a);g.scale(k,k);g.lineCap='round';g.lineJoin='round';
  const glow=g.createRadialGradient(0,0,20,0,0,290);glow.addColorStop(0,'#ffcf6a66');glow.addColorStop(1,'#ffcf6a00');g.fillStyle=glow;g.fillRect(-300,-300,600,600);
  const line=(w,c,...q)=>{g.strokeStyle=c;g.lineWidth=w;g.beginPath();q.forEach(([a,b],i)=>i?g.lineTo(a,b):g.moveTo(a,b));g.stroke()};
  line(5,'#ffd166',[-92,8],[20,-4],[110,-4],[215,-6]);
  for(let i=0;i<3;i++){const X=18+i*92,b=Math.sin(t*13+i*1.5)*4,G=(q)=>Math.sin(t*13+i*1.5+q);g.save();g.translate(X,b);
   for(const [hx,q,c] of [[-22,2.4,'#6e421f'],[20,2.9,'#6e421f'],[-26,0,'#8d5829'],[24,.6,'#8d5829']]){const w=G(q)*20;line(9,c,[hx,12],[hx+w*.55,32],[hx+w-6,52]);line(9,'#2b1a10',[hx+w-6,52],[hx+w-4,55])}
   g.fillStyle='#a4682f';g.beginPath();g.ellipse(0,0,40,20,0,0,7);g.fill();g.fillStyle='#f3e3cf';g.beginPath();g.ellipse(-39,-8,9,7,-.5,0,7);g.fill();
   line(17,'#a4682f',[28,-6],[44,-34]);g.fillStyle='#a4682f';g.beginPath();g.ellipse(54,-40,19,11,.25,0,7);g.fill();g.beginPath();g.ellipse(36,-50,9,4.5,-.7,0,7);g.fill();
   line(5,'#e8d2ad',[44,-49],[38,-72],[26,-86]);line(5,'#e8d2ad',[39,-68],[52,-84]);line(4.5,'#e8d2ad',[33,-78],[40,-93]);
   g.fillStyle='#160c06';g.beginPath();g.arc(56,-44,2.8,0,7);g.fill();if(i===2){g.shadowColor='#ff2020';g.shadowBlur=30;g.fillStyle='#ff2b2b';g.beginPath();g.arc(74,-37,9,0,7);g.fill();g.fill();g.shadowBlur=0}else{g.fillStyle='#2b1a10';g.beginPath();g.arc(72,-37,4.5,0,7);g.fill()}
   line(8,'#e4002f',[-6,-19],[-6,18]);line(8,'#e4002f',[25,-17],[34,2]);g.fillStyle='#ffd166';for(const [u,v] of [[-6,18],[34,2]]){g.beginPath();g.arc(u,v,5,0,7);g.fill()}g.restore()}
  // Sack and presents, Santa, then the sleigh in front of them
  g.fillStyle='#7a4d26';g.beginPath();g.ellipse(-196,-26,36,42,-.15,0,7);g.fill();for(const [u,v,w,c] of [[-216,-78,28,'#2fa35b'],[-186,-86,24,'#3f8fe0']]){g.fillStyle=c;g.fillRect(u,v,w,w);g.fillStyle='#fff';g.fillRect(u+w/2-3,v,6,w)}
  g.fillStyle='#d11a2d';g.beginPath();g.roundRect(-150,-38,50,58,18);g.fill();g.fillStyle='#fff';g.fillRect(-150,-2,50,9);line(13,'#d11a2d',[-112,-18],[-88,-4]);g.fillStyle='#fff';g.beginPath();g.arc(-85,-3,8,0,7);g.fill();g.font='74px "Noto Color Emoji"';g.textAlign='center';g.textBaseline='middle';g.fillText('🎅',-126,-66);g.textBaseline='alphabetic';
  g.fillStyle='#c8102e';g.strokeStyle='#ffd166';g.lineWidth=5;g.beginPath();g.moveTo(-244,-30);g.quadraticCurveTo(-226,-6,-190,-2);g.lineTo(-116,2);g.quadraticCurveTo(-92,0,-80,-26);g.quadraticCurveTo(-66,-34,-62,-18);g.quadraticCurveTo(-72,36,-112,40);g.lineTo(-206,40);g.quadraticCurveTo(-240,30,-244,-30);g.fill();g.stroke();
  line(6,'#ffd166',[-200,40],[-200,58]);line(6,'#ffd166',[-120,40],[-120,58]);g.strokeStyle='#ffd166';g.lineWidth=8;g.beginPath();g.moveTo(-232,58);g.lineTo(-92,58);g.quadraticCurveTo(-52,56,-52,24);g.stroke();
  if(dish){line(6,'#dfe8ee',[-232,-26],[-232,-52]);g.save();g.translate(-232,-62);g.rotate(-.25);g.fillStyle='#fff';g.strokeStyle='#9fb3c2';g.lineWidth=2.5;g.beginPath();g.roundRect(-31,-7,62,14,5);g.fill();g.stroke();g.restore();}
  g.restore()
}
