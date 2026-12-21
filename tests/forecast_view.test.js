'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const nodes=new Map(),node=()=>({children:[],hidden:false,textContent:'',append(...v){this.children.push(...v);},replaceChildren(){this.children=[];}});
const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
const source=fs.readFileSync('static/app.js','utf8'),begin=source.indexOf('function drawPeriods'),end=source.indexOf('let satelliteMap',begin);
const c={document:{createElement:node}};
vm.createContext(c);vm.runInContext(source.slice(begin,end),c);
const list=get('nbm-periods');
const period={name:'Saturday',isDaytime:true,temperature:47,detailedForecast:'Mostly cloudy.'};
c.drawPeriods(list,[period,{...period,name:'Saturday Night',temperature:22,isDaytime:false}]);
assert.equal(list.children.length,2);
for(const [i, label, temp] of [[0,'High','47°F'],[1,'Low','22°F']]){
  const [heading,detail]=list.children[i].children;
  assert.equal(heading.children[1].children[0].textContent,label);
  assert.equal(heading.children[1].children[1].textContent,temp);
  assert.equal(detail.textContent,period.detailedForecast);
}
console.log('NBM day and night rows passed.');
