const {readFileSync} = require('node:fs');
const {runInNewContext} = require('node:vm');
const assert = require('node:assert/strict');
const template = readFileSync('rotation_bubbles.html','utf8');
const frames = [
  {date:'2026-12-01',themes:[{name:'低軌衛星',share:25,delta:-1},{name:'光通訊',share:75,delta:1}]},
  {date:'2026-12-02',themes:[{name:'低軌衛星',share:40,delta:4},{name:'光通訊',share:60,delta:-4}]},
];
function element(tag){
  return {tag, attrs:{}, children:[], listeners:{}, textContent:'',
    setAttribute(k,v){this.attrs[k]=v;},append(e){this.children.push(e);},
    replaceChildren(){this.children=[];},addEventListener(k,f){this.listeners[k]=f;}
  };
}
const ids=Object.fromEntries(['snapshot','day','date','play','bubbles','links'].map(k=>[k,element(k)]));
ids.snapshot.textContent=JSON.stringify({frames});
let tick;
runInNewContext(template.match(/<script>\s*([\s\S]*?)<\/script>/)[1],{
  document:{getElementById:k=>ids[k],createElementNS:(_ns,tag)=>element(tag)},
  setInterval:f=>{tick=f;return 1;},clearInterval:()=>{tick=null;},
});
assert.equal(ids.date.textContent,'2026-12-02');
const circle=ids.bubbles.children[0];
const latestRadius=circle.attrs.r;
assert.equal(circle.attrs.fill,'#a44729');
assert.equal(ids.links.children[1].children[0].tag,'animateMotion');
ids.play.listeners.click();
assert.equal(ids.date.textContent,'2026-12-01');
assert.ok(circle.attrs.r<latestRadius);
assert.equal(circle.attrs.fill,'#285885');
tick();
assert.equal(ids.date.textContent,'2026-12-02');
assert.equal(ids.play.textContent,'播放');
assert.equal(tick,null);
ids.day.value=0;
ids.day.listeners.input();
assert.equal(ids.date.textContent,'2026-12-01');
console.log('泡泡圖：日期、大小、顏色、粒子、播放、拖曳測試通過');
