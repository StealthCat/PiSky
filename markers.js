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

  // Places one text label beside each mark. A label that would cover another
  // label or mark moves to a free side, then further out on a leader line.
  const sides = [[1,-1],[1,1],[-1,-1],[-1,1],[1,0],[-1,0],[0,-1],[0,1]];
  function placeLabels(marks, {width, height, avoid = [], first = 0, radius = 4.6, line = 12} = {}) {
    const taken = avoid.map(box => [...box]);
    for (const {x, y} of marks) taken.push([x - radius, y - radius, x + radius, y + radius]);
    const overlap = ([l, t, r, b], [L, T, R, B]) =>
      Math.max(0, Math.min(r, R) + 1 - Math.max(l, L)) * Math.max(0, Math.min(b, B) + 1 - Math.max(t, T));
    const order = [...sides.slice(first), ...sides.slice(0, first)];
    return marks.map(mark => {
      let best = null;
      search: for (let ring = 0; ring < 4; ring++) {
        const gap = radius + 2 + ring * 11;
        for (const [sx, sy] of order) {
          const cx = mark.x + sx * (gap + mark.width / 2);
          const cy = mark.y + sy * ((sx ? gap - 3 : gap) + line / 2);
          const box = [cx - mark.width / 2, cy - line / 2, cx + mark.width / 2, cy + line / 2];
          let cost = ring;
          for (const other of taken) cost += overlap(box, other);
          // A label that sits nearer to another mark than to its own reads as that mark's.
          const reach = ({x, y}) => Math.hypot(Math.max(box[0] - x, 0, x - box[2]), Math.max(box[1] - y, 0, y - box[3]));
          const own = reach(mark);
          for (const other of marks) if (other !== mark && (other.x !== mark.x || other.y !== mark.y) && reach(other) <= own + 2) cost += 40;
          if (box[0] < 2 || box[1] < 2 || box[2] > width - 2 || box[3] > height - 2) cost += 1e6;
          if (!best || cost < best.cost) best = {box, cost, ring};
          if (cost === ring) break search;
        }
      }
      taken.push(best.box);
      const [l, t, r, b] = best.box;
      // The leader runs from the mark to the nearest point of the label.
      const end = [Math.min(r, Math.max(l, mark.x)), Math.min(b, Math.max(t, mark.y))];
      return {x: l, y: b - 2, box: best.box, leader: best.ring ? [[mark.x, mark.y], end] : null};
    });
  }

  function drawLabels(context, marks, color, options) {
    for (const mark of marks) mark.width = context.measureText(mark.text).width;
    const placed = placeLabels(marks, options);
    context.textAlign = 'left';
    placed.forEach(({x, y, leader}, i) => {
      if (leader) {
        const [[ax, ay], [bx, by]] = leader, length = Math.hypot(bx - ax, by - ay) || 1;
        const start = (options.radius ?? 4.6) + 1.5;
        context.strokeStyle = '#7d98a1'; context.lineWidth = 0.8; context.beginPath();
        context.moveTo(ax + (bx - ax) * start / length, ay + (by - ay) * start / length);
        context.lineTo(bx, by); context.stroke(); context.lineWidth = 1;
      }
      context.fillStyle = color; context.fillText(marks[i].text, x, y);
    });
    return placed;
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
  return {systems, style, fromPRN, draw, icon, placeLabels, drawLabels};
})();
if (typeof module !== 'undefined') module.exports = Markers;
