'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {skyProjection, horizontal, sidereal, draw} = require('../web/observer.js');
const near = (a,b) => assert.ok(Math.abs(a-b)<1e-7, a+' vs '+b);

test('equatorial meridian, eastern horizon and full-sky projection', () => {
  const overhead = horizontal(0,0,0,0);
  near(overhead[2],1);
  const east = horizontal(6,0,0,0);
  near(east[0],1);
  const project = skyProjection(320,240,200);
  assert.deepEqual(project(overhead),[320,240]);
  assert.deepEqual(project([0,1,0]),[320,40]);
  near(project(east)[0],120);
  assert.equal(project([0,1,-0.2]),null);
  for(let az=0;az<360;az++){
    const a=az*Math.PI/180;
    for(const elevation of [0,30,60,90]){
      const h=elevation*Math.PI/180;
      const [x,y]=project([Math.sin(a)*Math.cos(h),Math.cos(a)*Math.cos(h),Math.sin(h)]);
      near(Math.hypot(x-320,y-240),200*(1-elevation/90));
    }
  }
  near(sidereal(Date.UTC(2000,0,1,12),0)*180/Math.PI,280.46061837);
});

test('observer renders Orion on the meridian and clears stars after fix loss', () => {
  const context = new Proxy({
    createRadialGradient:()=>({addColorStop(){}}), measureText:t=>({width:t.length*6})
  }, {get:(target,key)=>target[key] ?? (()=>{})});
  const nodes = {observer:{getContext:()=>context,clientWidth:800,clientHeight:480},
    'observer-note':{},'observer-objects':{}};
  global.document={getElementById:id=>nodes[id]};
  global.window={devicePixelRatio:1};
  const time='2026-12-09T00:00:00Z';
  const longitude=5.6*15-sidereal(Date.parse(time),0)*180/Math.PI;
  draw({mode:3,lat:35,lon:longitude,time},[{az:180,el:35,name:'GPS 1',used:true}]);
  assert.match(nodes['observer-objects'].textContent,/Orion/);
  assert.match(nodes['observer-note'].textContent,/00:00:00 UTC \(receiver\)/);
  draw({mode:1},[]);
  assert.match(nodes['observer-objects'].textContent,/Waiting/);
});

test('labels of overlapping satellites stay clear of each other and of the marks', () => {
  const {placeLabels} = require('../web/markers.js');
  const marks = [[200,150],[200,150],[203,152],[212,149],[196,158],[60,60],[415,10]]
    .map(([x,y]) => ({x,y,width:14}));
  const placed = placeLabels(marks,{width:420,height:320});
  const apart = ([l,t,r,b],[L,T,R,B]) => r<L || R<l || b<T || B<t;
  placed.forEach(({box},i) => {
    assert.ok(box[0]>=2 && box[1]>=2 && box[2]<=418 && box[3]<=318, 'label '+i+' inside the plot');
    for(const [j,other] of placed.entries()) if(j>i) assert.ok(apart(box,other.box), i+' covers '+j);
    for(const {x,y} of marks) assert.ok(apart(box,[x-4.6,y-4.6,x+4.6,y+4.6]), 'label '+i+' covers a mark');
  });
  // A satellite with no neighbours keeps its label up and to the right, without a leader.
  assert.deepEqual(placed[5].box.slice(0,2).map(Math.round),[67,44]);
  assert.equal(placed[5].leader,null);
  assert.ok(placed.slice(0,5).some(label => label.leader));
});
