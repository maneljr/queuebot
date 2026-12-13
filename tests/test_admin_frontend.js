'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

function page(){
  const nodes=new Map(),navigation=[];
  const make=tag=>({tag,textContent:'',hidden:false,disabled:false,value:'',checked:false,children:[],dataset:{},handlers:{},
    classList:{toggle(){}},setAttribute(){},removeAttribute(){},addEventListener(event,fn){this.handlers[event]=fn;},
    append(...items){this.children.push(...items);},replaceChildren(...items){this.children=items;},
    querySelectorAll(){return [];},close(){this.open=false;}});
  const node=id=>{if(!nodes.has(id))nodes.set(id,make('div'));return nodes.get(id);};
  const context=vm.createContext({document:{getElementById:node,createElement:make,createTextNode:text=>({textContent:text}),addEventListener(){},querySelectorAll:()=>[]},
    window:{addEventListener(){}},location:{hash:'',replace:url=>navigation.push(url)},setTimeout,clearTimeout,setInterval,AbortController,URLSearchParams,Intl,console});
  const source=fs.readFileSync(path.join(__dirname,'../public/assets/admin.js'),'utf8');
  vm.runInContext(source.replace('void bootAdmin();',''),context);
  return {node,navigation,run:code=>vm.runInContext(code,context)};
}

test('custom period rejects reversed dates and more than ninety days',()=>{
  const p=page();p.node('startDate').value='2026-12-10';p.node('endDate').value='2026-12-01';
  assert.throws(()=>p.run('readPeriod()'));
  p.node('startDate').value='2026-01-01';assert.throws(()=>p.run('readPeriod()'));
  p.node('startDate').value='2026-11-25';p.run('readPeriod()');
  assert.equal(p.run('state.start'),'2026-11-25');
  assert.equal(p.run("shiftDay('2026-12-01',-6)"),'2026-11-25');
});

test('expired administrator session redirects to normal login with a fixed return target',async()=>{
  const p=page();p.run("fetch=async()=>({status:401,ok:false,json:async()=>({})})");
  await assert.rejects(p.run("api('/me')"));
  assert.deepEqual(p.navigation,['/?next=painel']);
});

test('revoked administrator role redirects to the server-protected access page',async()=>{
  const p=page();p.run("fetch=async()=>({status:403,ok:false,json:async()=>({})})");
  await assert.rejects(p.run("api('/customers')"));
  assert.deepEqual(p.navigation,['/painel']);
});

test('client names are rendered as text instead of interpreted HTML',()=>{
  const p=page();
  p.run(`state.view='customers'; renderRows([{id:'customer',name:'<img src=x onerror=alert(1)>',credits_available:0,credits_reserved:0,participations:0,created_at:1}]);`);
  const row=p.node('adminTableBody').children[0];
  assert.equal(row.children[0].textContent,'<img src=x onerror=alert(1)>');
  assert.equal(row.children[0].innerHTML,undefined);
});

function setupGrant(p){
  p.run("operation={kind:'grant',id:'customer'}; loadOverview=async()=>{}; loadList=async()=>{};");
  p.node('operationReference').value='admin:test-operation';
  p.node('operationReason').value='Recarga confirmada';
  p.node('operationConfirmed').checked=true;
  p.node('creditAmount').value='5';
}

test('double submit cannot enqueue two simultaneous administrative operations',async()=>{
  const p=page();setupGrant(p);
  p.run('var calls=0, finish; api=async()=>{calls++; await new Promise(resolve=>{finish=resolve;}); return {already_applied:false};};');
  const first=p.run('submitOperation({preventDefault(){}})');
  await p.run('submitOperation({preventDefault(){}})');
  assert.equal(p.run('calls'),1);
  p.run('finish()');await first;
  assert.equal(p.run('operation'),null);
});

test('a failed or unknown response keeps the reference and form available for safe retry',async()=>{
  const p=page();setupGrant(p);
  p.run("api=async()=>{throw new Error('Resposta não confirmada; mantenha a referência.');};");
  await p.run('submitOperation({preventDefault(){}})');
  assert.equal(p.node('operationReference').value,'admin:test-operation');
  assert.equal(p.node('creditAmount').value,'5');
  assert.equal(p.run('operation.kind'),'grant');
  assert.equal(p.node('operationError').hidden,false);
});

test('attempt details show the last page first, preserve zero and skip old records',()=>{
  const p=page(), body=p.node('recordBody');
  p.run("renderAttempts($('recordBody'),{})");
  assert.equal(body.children.length,0);
  p.run("renderAttempts($('recordBody'),{telemetry:{attempts:Array.from({length:26},(_,i)=>({elapsed_ms:i,gap_ms:i?0:null,duration_ms:1,outcome:i===25?'accepted':'refused_closed'}))}})");
  const controls=body.children.at(-1);
  assert.match(JSON.stringify(body),/Aceita/);
  assert.match(JSON.stringify(body),/0 ms/);
  controls.children[0].handlers.click();
  assert.doesNotMatch(JSON.stringify(body),/Aceita/);
  assert.equal(controls.children[0].disabled,true);
  controls.children[2].handlers.click();
  assert.match(JSON.stringify(body),/Aceita/);
});
