'use strict';
const el = id => document.getElementById(id);
const names = ['GPS','SBAS','Galileo','BeiDou','IMES','QZSS','GLONASS','NavIC'];
const number = Number.isFinite;
const fmt = (n, units = '', digits = 0) => number(n) ? n.toFixed(digits) + units : '—';
const radians = degrees => degrees * Math.PI / 180;
let data = {devices:{}};
// The collector reports Chrony only when it found it installed at its start.
let hasChrony = false;
function satellites(sky) {
  const grouped = new Map();
  for (const s of sky?.satellites || []) {
    const name = number(s.gnssid) && number(s.svid)
      ? (names[s.gnssid] || 'GNSS ' + s.gnssid) + ' ' + s.svid : 'PRN ' + (s.PRN ?? '?');
    const system = number(s.gnssid) && number(s.svid) ? s.gnssid : Markers.fromPRN(s.PRN);
    const record = grouped.get(name) || {name,system,number:name.split(' ').pop(),used:false};
    record.used ||= s.used === true;
    if (number(s.az) && number(s.el) && s.az >= 0 && s.az <= 360 && s.el >= 0 && s.el <= 90) {
      record.az = s.az; record.el = s.el;
    }
    if (number(s.ss)) record.ss = Math.max(record.ss ?? -Infinity, s.ss);
    grouped.set(name,record);
  }
  return [...grouped.values()].sort((a,b)=> Number(b.used)-Number(a.used) || a.name.localeCompare(b.name,undefined,{numeric:true}));
}
function draw(id, sats, angled) {
  const c = el(id), scale = (window.devicePixelRatio || 1) * c.clientWidth / 420;
  c.width = Math.round(420*scale); c.height = Math.round(320*scale);
  const ctx = c.getContext('2d'); ctx.scale(scale,scale);
  const project = (east,north,up=0) => [210+126*east, (angled?200:160)-126*(angled ? 0.42 : 1)*north-(angled?114*up:0)];
  function line(a,b,color) {
    ctx.strokeStyle=color; ctx.beginPath();ctx.moveTo(...a);ctx.lineTo(...b);ctx.stroke();
  }
  function dot(p,r,color,fill) {
    ctx.beginPath();ctx.arc(...p,r,0,2*Math.PI);ctx.strokeStyle=color;ctx.stroke();
    if(fill){ctx.fillStyle=color;ctx.fill();}
  }
  const center=project(0,0);
  for(const r of [1,2/3,1/3]){
    ctx.strokeStyle='#38555f';ctx.beginPath();ctx.ellipse(...center,126*r,126*r*(angled ? 0.42 : 1),0,0,2*Math.PI);ctx.stroke();
  }
  ctx.font='12px system-ui';ctx.textAlign='center';
  for (const [e,n,label] of [[0,1,'N'],[1,0,'E'],[0,-1,'S'],[-1,0,'W']]) {
    line(center,project(e,n),'#344d56');ctx.fillStyle='#b1c8cf';ctx.fillText(label,...project(e*1.12,n*1.15));
  }
  const compass=[], marks=[];
  for (const [e,n,label] of [[0,1,'N'],[1,0,'E'],[0,-1,'S'],[-1,0,'W']]) {
    const [x,y]=project(e*1.12,n*1.15), half=ctx.measureText(label).width/2;
    compass.push([x-half,y-10,x+half,y+2]);
  }
  for (const s of sats) {
    if (!number(s.az) || (angled && !s.used)) continue;
    const a=radians(s.az), h=radians(s.el), r=angled?Math.cos(h):1-s.el/90;
    const p=project(r*Math.sin(a),r*Math.cos(a),Math.sin(h));
    if (angled) line(center,p,'#4aab91');
    Markers.draw(ctx,p[0],p[1],4.6,s.system,s.used);
    marks.push({x:p[0],y:p[1],text:s.number});
  }
  if(!angled) Markers.drawLabels(ctx,marks,'#dce9ed',{width:420,height:320,avoid:compass});
  if(angled){dot(center,5,'#ffbd7e',true);ctx.fillStyle='#ffbd7e';ctx.textAlign='center';ctx.fillText('Receiver',center[0],center[1]+19);}
}
function render() {
  if (!el('history').hidden) {
    HistoryView.draw();
    return;
  }
  if (!el('chrony').hidden) {
    Chrony.render(data.chrony, data.error);
    return;
  }
  const devices=Object.keys(data.devices), selector=el('device'), previous=selector.value;
  if(JSON.stringify(devices)!==JSON.stringify([...selector.options].map(o=>o.value))){
    selector.replaceChildren(...devices.map(d=>new Option(d,d))); if(devices.includes(previous))selector.value=previous;
  }
  const {TPV:t, SKY:s}=data.devices[selector.value] || {}, sats=satellites(s);
  el('status').textContent=data.error || (!data.connected?'gpsd offline':s?'Receiving sky reports':'Waiting for a fresh sky report');
  el('fix').textContent=({1:'No fix',2:'2D fix',3:'3D fix'})[t?.mode] || '—';
  el('position').textContent=t?.mode>=2 && number(t.lat) && number(t.lon)?fmt(t.lat,'°',5)+' / '+fmt(t.lon,'°',5):'';
  const hasList = Array.isArray(s?.satellites);
  const used = s?.uSat ?? (hasList ? sats.filter(v=>v.used).length : null);
  const reported = hasList ? sats.length : s?.nSat;
  el('count').textContent=s ? fmt(used)+' / '+fmt(reported) : '—';
  el('dop').textContent=fmt(s?.pdop,'',2);el('hdop').textContent=fmt(s?.hdop,'',2);
  draw('sky',sats,false);draw('geometry',sats,true);
  Observer.draw(t, sats);
  const rows=sats.map(v=>{
    const row=document.createElement('tr');
    for(const text of [v.name,fmt(v.az,'°'),fmt(v.el,'°'),fmt(v.ss,' dB-Hz',1),v.used?'Used':'—']){
      row.insertCell().textContent=text;
    }
    row.cells[0].prepend(Markers.icon(v.system,v.used));
    return row;
  });
  syncRows(el('rows'),rows);
  const present=[...new Set(sats.map(v=>Markers.systems[v.system]?v.system:99))].sort((a,b)=>a-b);
  el('legend').replaceChildren(...present.map(id=>{
    const item=document.createElement('span');
    item.append(Markers.icon(id,true),Markers.style(id).name);
    return item;
  }));
}
const pageTitle=document.title;
async function refresh(){
  try{
    const r=await fetch('state.json',{cache:'no-store',signal:AbortSignal.timeout(5000)});
    if(!r.ok)throw Error();
    const age=Date.parse(r.headers.get('Date'))-Date.parse(r.headers.get('Last-Modified'));
    data=age>10000?{devices:{},error:'Collector stopped updating'}:await r.json();
    // A stale or failed fetch says nothing about Chrony, so the tab stays as it was.
    if(!data.error&&hasChrony!==(data.chrony!=null)){
      hasChrony=!hasChrony;
      el('chrony-tab').hidden=!hasChrony;
      readPanel();
    }
  }catch{data={devices:{},error:'Collector unavailable'};}
  if(typeof data.host==='string'&&data.host){
    const host=data.host.toLowerCase().replace(/(^|[^a-z0-9])([a-z])/g,(m,gap,letter)=>gap+letter.toUpperCase());
    document.title=host+' · '+pageTitle;
    el('host').textContent=host;
  }
  // The collector says whether it keeps history; without it the tab has nothing to show.
  if(typeof data.history==='boolean') el('history-tab').hidden=!data.history;
  render();setTimeout(refresh,1500);
}
el('device').onchange=render;
const panels = ['gps','chrony','history'];
function selectPanel(name) {
  if (name === 'chrony' && !hasChrony) name = 'gps';
  for (const id of panels) {
    const active = id === name;
    el(id).hidden = !active;
    const tab = el(id+'-tab');
    tab.setAttribute('aria-selected',String(active));
    tab.tabIndex = active ? 0 : -1;
  }
  HistoryView.show(name === 'history');
  render();
}
for (const name of panels) {
  const tab = el(name+'-tab');
  tab.onclick = () => {
    history.replaceState(null,'','#'+name);
    selectPanel(name);
  };
  tab.onkeydown = event => {
    const shown = panels.filter(id => !el(id+'-tab').hidden), place = shown.indexOf(name);
    const next = {
      ArrowRight: shown[(place + 1) % shown.length],
      ArrowLeft: shown[(place + shown.length - 1) % shown.length],
      Home: shown[0], End: shown[shown.length - 1]
    }[event.key];
    if (!next) return;
    event.preventDefault();
    el(next+'-tab').click();
    el(next+'-tab').focus();
  };
}
function readPanel() {
  const name = location.hash.slice(1);
  selectPanel(panels.includes(name) ? name : 'gps');
}
window.addEventListener('hashchange',readPanel);
window.addEventListener('resize',render);
readPanel();
refresh();
