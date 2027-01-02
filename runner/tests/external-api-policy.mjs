import assert from 'node:assert/strict';
import {ExternalApiAccess,publicOrigin,relay} from '../dist/external_api.js';
for(const o of ['http://api.example.com','https://127.0.0.1','https://[::1]','https://169.254.169.254','https://metadata.google.internal','https://api.local','https://api.example.com:8443','https://user:pw@api.example.com','https://api.example.com/path','https://api.example.com?x=1','https://api.example.com/','https://api.example.com.evil.local'])assert.equal(publicOrigin(o),null,o);
const origin='https://api.example.com',other='https://other.example.com';assert.equal(publicOrigin(origin),origin);
let relayed=0,fulfilled=0;
const policy=new ExternalApiAccess(async (u,method,headers)=>{
  relayed++; assert.equal(u.origin,origin);assert.equal(method,'GET');
  assert.equal(headers.authorization,'private_auth');
  return {status:206,headers:{'content-type':'application/json','access-control-allow-origin':'*'},body:Buffer.from('[{"private_data":"secret_value"}]')};
});
function route(url,method='GET',type='fetch',body=null){
 const req={url:()=>url,method:()=>method,resourceType:()=>type,postDataBuffer:()=>body,allHeaders:async()=>({authorization:'private_auth'})};
 return {request:()=>req,fulfill:async r=>{fulfilled++;assert.equal(r.status,206)}};
}
const read=()=>route(origin+'/rest/v1/test?owner=private_query');
assert.equal(policy.update(origin,'approve'),false);
assert.equal(await policy.handle(read()),'external_api_unapproved');
assert.equal(policy.update(other,'approve'),false);
assert.equal(policy.update(origin,'approve'),true);
assert.equal(await policy.handle(route(origin+'/write','POST')),'external_read_only');
assert.equal(await policy.handle(route(origin+'/write','GET','fetch',Buffer.from('body'))),'external_read_only');
assert.equal(await policy.handle(route(origin+'/private','GET','document')),'outside_origin');
assert.equal(await policy.handle(route(origin+'/media','GET','media')),'outside_origin');
assert.equal(await policy.handle(route(other+'/read')),'external_api_unapproved');
assert.equal(await policy.handle(read()),null);
assert.equal(relayed,1);assert.equal(fulfilled,1);
let report=policy.report();assert.equal(report.observations[0].status,206);assert.equal(report.observations[0].association,'session_only');assert.equal(report.observations[0].response_kind,'array');
assert(!JSON.stringify(report).includes('private_'));assert(!JSON.stringify(report).includes('secret_value'));
assert.equal(policy.update(origin,'revoke'),true);
assert.equal(await policy.handle(read()),'external_api_unapproved');assert.equal(relayed,1);
assert.equal(await new ExternalApiAccess().handle(read()),'external_api_unapproved');
await assert.rejects(relay(new URL('https://127.0.0.1'), 'GET',{}),/not_read_only_api/);
await assert.rejects(relay(new URL(origin), 'POST',{}),/not_read_only_api/);
console.log('PASS external API observed exact origin, read-only, session scope, no auto replay, redacted upstream context, revoke, deny document/media and private destinations');
