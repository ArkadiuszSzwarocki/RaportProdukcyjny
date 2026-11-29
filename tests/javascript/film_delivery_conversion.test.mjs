import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const code=readFileSync('static/js/magazyn_dostawy/edycja/render.js','utf8').split('async function convertDeliveryFilmKg')[1];
function setup(success=true) {
 const item={productName:'Biała',netWeight:650,packageForm:'bags'};
 const alerts=[]; const calls=[];
 const ctx=vm.createContext({items:[item],READ_ONLY_MODE:false,Number,JSON,Error,
 getItemQuantity: i=>i.packageForm==='packaging'?i.unitsPerPallet:i.netWeight,
 setItemQuantity: (_,n)=>{item.unitsPerPallet=n;item.netWeight='';},
 saveDraftState(){},renderItems(){},alert:m=>alerts.push(m),
 fetch:async(url,options)=>{calls.push({url,body:JSON.parse(options.body)});return {ok:success,json:async()=>success?{success:true,pieces:5603,bag_weight_kg:0.116}:{success:false,message:'Brak przelicznika'}};}});
 vm.runInContext('async function convertDeliveryFilmKg'+code,ctx);
 return {ctx,item,alerts,calls};
}
test('receipt converts kg into pieces and retains input measurement',async()=>{
 const {ctx,item,calls}=setup();await ctx.convertDeliveryFilmKg(0);
 assert.equal(calls[0].url,'/magazyn/inwentaryzacja/api/tasmy-przelicz');
 assert.equal(calls[0].body.weight_kg,650);
 assert.equal(item.unitsPerPallet,5603);assert.equal(item.filmWeightKg,650);
 assert.equal(item.unit,'szt');assert.equal(item.type,'opakowanie');
 assert.equal(item.filmBagWeightKg,0.116);
});
test('missing factor never changes quantity or material type',async()=>{
 const {ctx,item,alerts}=setup(false);await ctx.convertDeliveryFilmKg(0);
 assert.equal(item.netWeight,650);assert.equal(item.packageForm,'bags');assert.equal(alerts[0],'Brak przelicznika');
});

test('external receipt renders converted controls before draft reads the DOM',async()=>{
 const item={productName:'Biała',quantity:650,netWeight:650,unit:'kg'};
 let domQuantity=650;const calls=[];
 const ctx=vm.createContext({items:[item],Number,JSON,Error,Object,
 fetch:async()=>({ok:true,json:async()=>({success:true,pieces:5603,bag_weight_kg:0.116})}),
 renderItems(){calls.push('render');domQuantity=item.quantity;},
 saveDraftToStorage(){calls.push('save');item.quantity=domQuantity;},showToast(){}});
 vm.runInContext(readFileSync('static/js/magazyn_dostawy/film_reception_conversion.js','utf8'),ctx);
 await ctx.convertReceptionFilmKg(0);
 assert.deepEqual(calls,['render','save']);assert.equal(item.quantity,5603);
 assert.equal(item.unit,'szt');assert.equal(item.filmWeightKg,650);
});
