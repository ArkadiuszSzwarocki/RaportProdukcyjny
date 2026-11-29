import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

test('order starts at its saved global snapshot and test partial pallets count actual bags', async () => {
 const elems = {};
 const element = (extra={}) => ({style:{},dataset:{},getAttribute:()=>null,...extra});
 const real = element({getAttribute:key=>key==='data-start-counter'?'700':'real'});
 const pallet = element({dataset:{planId:'570'},getAttribute:()=> '0'});
 for (const id of ['loss-produced','loss-stacked','loss-difference','loss-calc-results']) elems[id]=element();
 elems['calc-loss-toggle']=element({checked:true});
 elems['bags-per-layer']=element({value:'4'}); elems['bags-per-pallet']=element({value:'50'});
 elems['dashboard-config']=element({getAttribute:()=> 'AGRO'});
 const document={readyState:'complete',getElementById:id=>elems[id]||null,
 querySelector:s=>s.includes('data-counter-type="real"')?real:s.includes('data-machine-pallet-count-pill')?pallet:null,
 querySelectorAll:s=>s==='[data-machine-counter-pill]'?[real]:[]};
 const window={addEventListener:()=>{}};
 vm.runInNewContext(fs.readFileSync('static/js/dashboard/machine-stats-v2.js','utf8'),{window,document,console,setInterval:()=>1,clearInterval:()=>{},
 fetch:async()=>({ok:true,status:200,json:async()=>({success:true,data:{counter:1050,local_counter:1050,pallet_counter:0,test_palletizer_by_plan:{'570':{bags:67,pallets:2}}}})})});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(real.textContent,'350 szt.');
 assert.match(elems['loss-produced'].innerHTML,/^350 /);
 assert.match(elems['loss-stacked'].innerHTML,/^67 /);
 assert.match(elems['loss-difference'].innerHTML,/^283 /);
});
