'use strict';
// One colour and one outline per GNSS, so either alone identifies the system.
const Markers = (() => {
  const polygon = (count, turn = 0, size = 1.2) => Array.from({length: count}, (_, i) => {
    const angle = turn + i * 2 * Math.PI / count;
    return [size * Math.sin(angle), -size * Math.cos(angle)];
  });
  const arm = 0.45, reach = 1.25;
  const plus = [[-arm,-reach],[arm,-reach],[arm,-arm],[reach,-arm],[reach,arm],[arm,arm],
    [arm,reach],[-arm,reach],[-arm,arm],[-reach,arm],[-reach,-arm],[-arm,-arm]];
  const spin = points => points.map(([x, y]) => [(x - y) * Math.SQRT1_2, (x + y) * Math.SQRT1_2]);
  // Indexed by gpsd gnssid. A null outline draws a circle.
  const systems = [
    {name:'GPS', color:'#338ced', points:null},
    {name:'SBAS', color:'#e24d8b', points:plus},
    {name:'Galileo', color:'#00a888', points:polygon(3, 0, 1.35)},
    {name:'BeiDou', color:'#d28e05', points:polygon(4, 0, 1.3)},
    {name:'IMES', color:'#eb6263', points:spin(plus)},
    {name:'QZSS', color:'#9887ef', points:polygon(3, Math.PI, 1.35)},
    {name:'GLONASS', color:'#e76624', points:polygon(4, Math.PI / 4, 1.27)},
    {name:'NavIC', color:'#0aac23', points:polygon(6)}
  ];
  const other = {name:'Other', color:'#b7cad6', points:null};
  const style = id => systems[id] || other;

  // NMEA satellite numbers, for receivers that report a PRN alone.
  function fromPRN(prn) {
    const ranges = [[1,32,0],[33,64,1],[65,96,6],[120,158,1],[193,202,5],[301,336,2],[401,463,3]];
    return ranges.find(([low, high]) => prn >= low && prn <= high)?.[2] ?? -1;
  }

  function draw(context, x, y, radius, id, used) {
    const {color, points} = style(id);
    context.beginPath();
    if (points) {
      points.forEach(([px, py], i) => context[i ? 'lineTo' : 'moveTo'](x + px * radius, y + py * radius));
      context.closePath();
    } else {
      context.arc(x, y, radius, 0, 2 * Math.PI);
    }
    context.lineWidth = 1.6; context.lineJoin = 'round'; context.strokeStyle = color; context.stroke();
    if (used) { context.fillStyle = color; context.fill(); }
    context.lineWidth = 1;
  }

  function icon(id, used) {
    const space = 'http://www.w3.org/2000/svg', {color, points} = style(id);
    const svg = document.createElementNS(space, 'svg');
    svg.setAttribute('viewBox', '-9 -9 18 18');
    svg.setAttribute('class', 'marker');
    svg.setAttribute('aria-hidden', 'true');
    const shape = document.createElementNS(space, points ? 'polygon' : 'circle');
    if (points) shape.setAttribute('points', points.map(([x, y]) => x * 5.5 + ',' + y * 5.5).join(' '));
    else shape.setAttribute('r', '5.5');
    shape.setAttribute('fill', used ? color : 'none');
    shape.setAttribute('stroke', color);
    shape.setAttribute('stroke-width', '1.6');
    shape.setAttribute('stroke-linejoin', 'round');
    svg.append(shape);
    return svg;
  }
  return {systems, style, fromPRN, draw, icon};
})();
if (typeof module !== 'undefined') module.exports = Markers;
