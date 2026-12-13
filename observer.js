'use strict';
const Observer = (() => {
  // J2000 right ascension (hours), declination (degrees), apparent visual magnitude.
  const stars = {
    Sirius:[6.7525,-16.716,-1.46], Canopus:[6.3992,-52.696,-0.74],
    Arcturus:[14.261,19.182,-0.05], Vega:[18.6156,38.784,0.03],
    Capella:[5.2782,45.998,0.08], Rigel:[5.2423,-8.202,0.13],
    Procyon:[7.655,5.225,0.34], Betelgeuse:[5.9195,7.407,0.5],
    Achernar:[1.6286,-57.237,0.46], Altair:[19.8464,8.868,0.77],
    Aldebaran:[4.5987,16.509,0.85], Antares:[16.4901,-26.432,0.96],
    Spica:[13.4199,-11.161,0.98], Pollux:[7.7553,28.026,1.14],
    Fomalhaut:[22.9608,-29.622,1.16], Deneb:[20.6905,45.280,1.25],
    Regulus:[10.1395,11.967,1.35], Castor:[7.5767,31.888,1.58],
    Polaris:[2.5303,89.264,1.98], RigilKentaurus:[14.660,-60.834,-0.27],
    Bellatrix:[5.4189,6.350,1.64], Saiph:[5.7959,-9.670,2.06],
    Alnitak:[5.6793,-1.943,1.74], Alnilam:[5.6036,-1.202,1.69],
    Mintaka:[5.5334,-0.299,2.23], Dubhe:[11.0621,61.751,1.79],
    Merak:[11.0307,56.382,2.37], Phecda:[11.8972,53.695,2.44],
    Megrez:[12.2571,57.033,3.31], Alioth:[12.9005,55.960,1.76],
    Mizar:[13.3987,54.925,2.23], Alkaid:[13.7923,49.313,1.86],
    Caph:[0.1529,59.150,2.28], Schedar:[0.6751,56.537,2.24],
    Navi:[0.9451,60.717,2.47], Ruchbah:[1.4303,60.235,2.68],
    Segin:[1.9066,63.670,3.35], Sadr:[20.3705,40.257,2.23],
    Albireo:[19.512,27.960,3.05], Gienah:[20.7702,33.970,2.48],
    Fawaris:[19.7496,45.131,2.87], Acrux:[12.4433,-63.099,0.77],
    Gacrux:[12.5194,-57.113,1.63], Mimosa:[12.7953,-59.689,1.25],
    Imai:[12.2524,-58.749,2.79], Shaula:[17.5601,-37.104,1.62],
    Sargas:[17.622,-42.998,1.86], Dschubba:[16.0056,-22.622,2.32],
    Alniyat:[16.3531,-25.593,2.89], Larawag:[16.8361,-34.293,2.29],
    Xamidimura:[16.8645,-38.047,3.04], Zeta2Sco:[16.9097,-42.361,3.62],
    EtaSco:[17.2026,-43.239,3.33]
  };
  const patterns = {
    Orion:['Betelgeuse Alnitak Alnilam Mintaka Bellatrix Betelgeuse','Alnitak Saiph Rigel Mintaka'],
    'Ursa Major · Big Dipper':['Dubhe Merak Phecda Megrez Dubhe','Megrez Alioth Mizar Alkaid'],
    Cassiopeia:['Caph Schedar Navi Ruchbah Segin'],
    Cygnus:['Deneb Sadr Albireo','Fawaris Sadr Gienah'],
    Crux:['Gacrux Acrux','Imai Mimosa'],
    Scorpius:['Dschubba Alniyat Antares Larawag Xamidimura Zeta2Sco EtaSco Sargas Shaula']
  };
  const rad = Math.PI / 180;
  const markers = typeof Markers !== 'undefined' ? Markers : require('./markers.js');
  function sidereal(ms, longitude) {
    const days = ms / 86400000 + 2440587.5 - 2451545;
    return ((280.46061837 + 360.98564736629 * days + longitude) % 360) * rad;
  }
  function horizontal(ra, dec, latitude, lst) {
    const hour = lst - ra * 15 * rad, d = dec * rad, lat = latitude * rad;
    return [-Math.cos(d)*Math.sin(hour),
      Math.sin(d)*Math.cos(lat) - Math.cos(d)*Math.cos(hour)*Math.sin(lat),
      Math.sin(d)*Math.sin(lat) + Math.cos(d)*Math.cos(hour)*Math.cos(lat)];
  }
  function direction(az, alt) {
    const a = az*rad, h = alt*rad;
    return [Math.sin(a)*Math.cos(h), Math.cos(a)*Math.cos(h), Math.sin(h)];
  }
  // Azimuthal equidistant projection as seen looking up: north up, east left.
  function skyProjection(cx, cy, radius) {
    return ([east, north, up]) => {
      if (up < -1e-10) return null;
      const horizontalLength = Math.hypot(east, north);
      if (horizontalLength < 1e-12) return [cx, cy];
      const distance = radius * Math.atan2(horizontalLength, Math.max(0, up)) / (Math.PI / 2);
      return [cx - distance * east / horizontalLength, cy - distance * north / horizontalLength];
    };
  }
  function draw(fix, satellites) {
    const get = id => document.getElementById(id);
    const canvas = get('observer'), w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(w*ratio); canvas.height = Math.round(h*ratio);
    const c = canvas.getContext('2d'); c.scale(ratio,ratio);
    const cx = w/2, cy = h/2, radius = Math.max(1, Math.min(cx,cy)-26);
    const project = skyProjection(cx,cy,radius);
    const gradient = c.createRadialGradient(cx,cy,0,cx,cy,radius);
    gradient.addColorStop(0,'#070f21'); gradient.addColorStop(1,'#1d384a');
    c.beginPath(); c.arc(cx,cy,radius,0,2*Math.PI); c.fillStyle=gradient; c.fill();
    for (const elevation of [0,30,60]) {
      c.beginPath(); c.arc(cx,cy,radius*(1-elevation/90),0,2*Math.PI);
      c.strokeStyle=elevation===0?'#73988f':'#294250'; c.stroke();
    }
    c.beginPath(); c.moveTo(cx-5,cy); c.lineTo(cx+5,cy);
    c.moveTo(cx,cy-5); c.lineTo(cx,cy+5); c.strokeStyle='#b7d4c6'; c.stroke();
    c.font='12px system-ui';
    const boxes=[];
    function label(text,x,y,color) {
      const width=c.measureText(text).width;
      x=Math.min(w-width-3,Math.max(3,x)); y=Math.min(h-3,Math.max(13,y));
      if(boxes.some(([l,b,r,t])=>x<r+3 && x+width>l-3 && y>b-2 && y-12<t+2)) return;
      boxes.push([x,y-12,x+width,y]); c.fillStyle=color; c.fillText(text,x,y);
    }
    label('Zenith',cx+7,cy-5,'#b7d4c6');
    for(const [i,name] of ['N','NE','E','SE','S','SW','W','NW'].entries()){
      const p=project(direction(i*45,0));
      const offset = (radius+13)/radius;
      label(name,cx+(p[0]-cx)*offset-c.measureText(name).width/2,cy+(p[1]-cy)*offset+4,'#b7d4c6');
    }
    const located=fix?.mode>=2 && Number.isFinite(fix.lat) && Number.isFinite(fix.lon);
    const gpsTime=Date.parse(fix?.time), receiverClock=Number.isFinite(gpsTime);
    const ms=receiverClock ? gpsTime : Date.now();
    const points={}, inView=[], outlines=[];
    if(located){
      const lst=sidereal(ms,fix.lon);
      for(const [name,[ra,dec]] of Object.entries(stars)){
        points[name]=project(horizontal(ra,dec,fix.lat,lst));
        if(points[name]) inView.push(name);
      }
      for(const [name,paths] of Object.entries(patterns)){
        let anchor=null;
        c.beginPath(); c.strokeStyle='#466989';
        for(const path of paths){
          let previous=null;
          for(const key of path.split(' ')){
            const p=points[key];
            if(previous && p){
              c.moveTo(...previous); c.lineTo(...p);
              anchor ??= [(p[0]+previous[0])/2,(p[1]+previous[1])/2];
            }
            previous=p;
          }
        }
        c.stroke();
        if(anchor){outlines.push(name);label(name,...anchor,'#9ec6eb');}
      }
      inView.sort((a,b)=>stars[a][2]-stars[b][2]);
      for(const name of inView){
        const [x,y]=points[name],mag=stars[name][2];
        c.fillStyle='#fff4d9';c.beginPath();c.arc(x,y,Math.max(1,2.5-mag*0.4),0,2*Math.PI);c.fill();
        if(mag<2.1)label(name==='RigilKentaurus'?'Rigil Kentaurus':name,x+5,y-4,'#e6e1d4');
      }
    }
    const marks=[];
    for(const sat of satellites){
      if(!Number.isFinite(sat.az) || !Number.isFinite(sat.el)) continue;
      const p=project(direction(sat.az,sat.el));
      if(!p) continue;
      const [x,y]=p; markers.draw(c,x,y,4.2,sat.system,sat.used);
      marks.push({x,y,text:sat.name});
    }
    markers.drawLabels(c,marks,'#96ebcc',{width:w,height:h,avoid:boxes,first:1,radius:4.2});
    get('observer-note').textContent = located
      ? 'Stars in cream · constellation lines in blue · satellites marked by system · '+new Date(ms).toISOString().slice(11,19)+' UTC ('+(receiverClock?'receiver':'browser clock')+')'
      : 'Waiting for a receiver position to place the stars. Satellite directions appear when available.';
    get('observer-objects').textContent = located
      ? [...outlines,...inView].join(', ') || 'No catalogued stars in this direction.'
      : 'Waiting for a position fix.';
  }
  return {draw, sidereal, horizontal, skyProjection};
})();
if(typeof module !== 'undefined') module.exports=Observer;
