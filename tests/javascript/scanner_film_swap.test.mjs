import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

for (const accepted of [false,true]) test(`scanner swap confirmation accepted=${accepted}`, async()=>{
 const calls=[], notices=[], confirmations=[]; let reset=0;
 const context={currentPallet:{scanned_roll_code:'ROL123456'},setProcessingState:()=>{},
 document:{getElementById:()=>null},URLSearchParams,
 window:{AppDialog:{confirm:async text=>{confirmations.push(text);return accepted;},alert:async()=>{}}},
 fetch:async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>options?.method==='POST'?{success:true,message:'Zmieniono, korekta +20 szt.'}:{success:true,data:{plan_id:570,declared:450,used:470,difference:20,new_quantity:517,link_id:307,close_link_id:306}}};},
 scannerResponseMessage:d=>d.message,showToast:(...args)=>notices.push(args),resetScanner:()=>reset++,refreshSidebarBadgesSilently:()=>{}};
 vm.createContext(context);vm.runInContext(fs.readFileSync('static/js/scanner/modules/scanner_operations.js','utf8'),context);
 context.confirmFilmSwapPopup=async swap=>{confirmations.push(swap);return accepted;};
 await context.swapScannedPreparedRoll('LP01');
 assert.equal(confirmations[0].difference,20);
 assert.equal(calls.length,accepted?2:1);
 assert.equal(reset,accepted?1:0);
 if(accepted){assert.equal(JSON.parse(calls[1].options.body).link_id,307);assert.equal(JSON.parse(calls[1].options.body).confirm_empty,true);assert.equal(notices[0][1],'success');}
});

test('popup requires all four checks and resets them on reopening',async()=>{
 const ids=['filmSwapDeclared','filmSwapDifference','filmSwapEmpty','filmSwapInstalled'];
 const elements={};
 for(const id of [...ids,'filmSwapOverlay','filmSwapOrder','filmSwapSummary','filmSwapDeclaredText','filmSwapDifferenceText','filmSwapConfirm','filmSwapCancel','filmSwapClose','filmSwapStatus']) elements[id]={checked:true,focus(){}};
 const document={getElementById:id=>elements[id],body:{appendChild(){} }};
 const context={document}; vm.createContext(context);vm.runInContext(fs.readFileSync('static/js/scanner/modules/scanner_operations.js','utf8'),context);
 const swap={plan_id:570,roll_code:'ROL123456',declared:520,used:540,difference:20,new_quantity:517,counter:1240};
 const pending=context.confirmFilmSwapPopup(swap);
 assert.equal(elements.filmSwapConfirm.disabled,true);
 assert.ok(ids.every(id=>elements[id].checked===false));
 for(const id of ids.slice(0,3)){elements[id].checked=true;elements[id].onchange();}
 assert.equal(elements.filmSwapConfirm.disabled,true);
 elements.filmSwapInstalled.checked=true;elements.filmSwapInstalled.onchange();
 assert.equal(elements.filmSwapConfirm.disabled,false);
 elements.filmSwapConfirm.onclick();assert.equal(await pending,true);
 const reopened=context.confirmFilmSwapPopup(swap);
 assert.equal(elements.filmSwapConfirm.disabled,true);
 assert.ok(ids.every(id=>!elements[id].checked));
 elements.filmSwapCancel.onclick();assert.equal(await reopened,false);
});
