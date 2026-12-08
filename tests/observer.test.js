'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {camera, horizontal, sidereal, draw} = require('../observer.js');
const near = (a,b) => assert.ok(Math.abs(a-b)<1e-7, a+' vs '+b);

test('equatorial meridian, eastern horizon and north-facing perspective', () => {
  const overhead = horizontal(0,0,0,0);
  near(overhead[2],1);
  const east = horizontal(6,0,0,0);
  near(east[0],1);
  const facingNorth = camera(0,0,640,480);
  assert.deepEqual(facingNorth([0,1,0]),[320,240]);
  assert.ok(facingNorth([0.5,0.5,0])[0]>320);
  assert.equal(facingNorth([0,1,-0.2]),null);
  assert.deepEqual(camera(0,90,640,480)(overhead).map(Math.round),[320,240]);
  near(sidereal(Date.UTC(2000,0,1,12),0)*180/Math.PI,280.46061837);
});

test('observer renders Orion on the meridian and clears stars after fix loss', () => {
  const context = new Proxy({
    createLinearGradient:()=>({addColorStop(){}}), measureText:t=>({width:t.length*6})
  }, {get:(target,key)=>target[key] ?? (()=>{})});
  const nodes = {observer:{getContext:()=>context,clientWidth:800,clientHeight:480},
    heading:{value:180},tilt:{value:35},'observer-note':{},'observer-objects':{}};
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
