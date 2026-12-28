import test from 'node:test'
import assert from 'node:assert/strict'
import {purchasePairs, overlapUS, purchasesThrough, evidenceState, focusStep, money, traceState} from '../src/components/ticketEvidence.js'

const left={request_id:'A',start_us:1,end_us:10,http:409,result:'sold_out',ticket_id:''}
const right={request_id:'B',start_us:7,end_us:15,http:201,result:'issued',ticket_id:'T1'}
const fromBrowser=({start_us,end_us,...r})=>r
const a=fromBrowser(left), b=fromBrowser(right)

test('opposite completion order does not attach success to the wrong buyer',()=>{
  const pairs=purchasePairs([left,right],[b,a])
  assert.deepEqual(pairs.map(p=>[p.id,p.browser[0].http,p.browser[0].ticket_id,p.status]),[
    ['A',409,'','已对应'],['B',201,'T1','已对应']])
  assert.equal(overlapUS(pairs),3)
  assert.equal(overlapUS(purchasePairs([left,{...right,start_us:11}],[a,b])),0)
})
test('duplicates, orphans, torn fields and response disagreements are not silently paired',()=>{
  assert.deepEqual(purchasePairs([left],[a,a,b,{http:503}]).map(p=>p.status),[
    'ID 不唯一','缺服务端记录','缺少请求 ID'])
  assert.equal(purchasePairs([left],[])[0].status,'缺浏览器响应')
  assert.equal(overlapUS(purchasePairs([left,right],[a])),null)
  assert.equal(purchasePairs([left],[{request_id:'A',http:409}])[0].status,'响应字段不全')
  assert.equal(purchasePairs([left],[{...a,http:201}])[0].status,'两端记录不同')
  for (const r of [{...a,http:null},{...a,http:0},{...a,result:null},{...a,ticket_id:null}]) {
    assert.equal(purchasePairs([r],[r])[0].status,'响应字段不全')
  }
  for (const start_us of [null,-1,'7',NaN,15,16]) {
    assert.equal(overlapUS(purchasePairs([left,{...right,start_us}],[b,a])),null)
  }
})
test('later payment requests cannot be used to complete a missing purchase witness',()=>{
  const steps=[{action:'并发购票',requests:[a]},{checkpoint:{phase:'paid'},requests:[b]}]
  assert.deepEqual(purchasesThrough(steps,1),[a])
  assert.deepEqual(purchasesThrough(steps.slice(1),0),[])
})
test('missing data is not zero or a passing observation; focus points to the relevant step',()=>{
  const s={checkpoint:{complete:true},db:{},consistency:{status:'observed'}}
  const conflict={...s,consistency:{status:'conflict'}}, unknown={...s,storage:'unobserved'}
  assert.equal(money(0),'0 分')
  for (const v of [null,'',undefined,'0',false,3.14]) assert.equal(money(v),'未观测')
  assert.equal(evidenceState(unknown),'insufficient')
  assert.equal(evidenceState({...s,checkpoint:{complete:false}}),'insufficient')
  assert.equal(evidenceState({...s,consistency:undefined}),'unclassified')
  assert.equal(focusStep([s,conflict,s],[]),1)
  assert.equal(focusStep([s,conflict,unknown],[]),2)
  assert.equal(focusStep([s,conflict,unknown],[{step:2},{step:1}]),0)
})

test('an observed redelivery resolves the earlier waiting-for-ack checkpoint',()=>{
  const cp={complete:true}
  const pending={checkpoint:cp,db:{},consistency:{status:'insufficient',phase:'retry_pending',ack:'lost_ack'}}
  const settled={checkpoint:cp,db:{},consistency:{status:'conflict',phase:'settled'}}
  assert.equal(traceState([pending]),'insufficient')
  assert.equal(traceState([pending,settled]),'conflict')
  assert.equal(focusStep([pending,settled],[]),1)
  assert.equal(traceState([{...pending,storage:'unobserved'},settled]),'insufficient')
})
