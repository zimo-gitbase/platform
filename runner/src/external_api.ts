/** Explicit per-session, read-only HTTPS API egress. No redirects, downloads,
 * arbitrary browser navigation, scripts, media, body values or credentials in evidence. */
import { lookup } from 'node:dns/promises';
import { BlockList, isIP } from 'node:net';
import { spawn } from 'node:child_process';
import type { Route } from '@playwright/test';

type Row = Record<string, any>;
const READ = new Set(['GET','HEAD','OPTIONS']);
const MAX_BYTES = 8 * 1024 * 1024;
const MAX_ORIGINS = 24;
const MAX_REQUESTS = 300;
const blocked = new BlockList();
for (const [ip,bits] of [['0.0.0.0',8],['10.0.0.0',8],['100.64.0.0',10],['127.0.0.0',8],['169.254.0.0',16],['172.16.0.0',12],['192.0.0.0',24],['192.0.2.0',24],['192.88.99.0',24],['192.168.0.0',16],['198.18.0.0',15],['198.51.100.0',24],['203.0.113.0',24],['224.0.0.0',3]] as const) blocked.addSubnet(ip,bits,'ipv4');

export function publicOrigin(value:unknown):string|null {
  if(typeof value!=='string'||value.length>255)return null;
  try {
    const u=new URL(value),h=u.hostname;
    if(u.protocol!=='https:'||u.port||u.username||u.password||u.origin!==value||isIP(h)||!h.includes('.')||
       !/^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$/.test(h)||h.split('.').some(x=>!x||x.startsWith('-')||x.endsWith('-'))||
       /\.(?:localhost|local|internal|test|invalid|onion|home|lan|arpa|example)$/.test(h))return null;
    return u.origin;
  }catch{return null}
}
export const apiPath=(u:URL)=>u.pathname.split('/').map(s=>
  s.length>64 || /@|%40|[a-z0-9_-]{32,}|^\d{4,}$|^(sync_|token_|key_)/i.test(s)?'[redacted]':s).join('/').slice(0,400);
const quote=(v:string)=>'"'+v.replace(/\\/g,'\\\\').replace(/"/g,'\\"')+'"';
const hop=/^(?:host|connection|proxy-.*|transfer-encoding|content-length|accept-encoding|upgrade|te|trailer|keep-alive)$/i;

async function networkOptions(u:URL):Promise<string[]> {
  // A deployment-managed proxy may resolve destinations itself. Require its
  // operator to explicitly attest that it blocks non-public upstream addresses.
  // Never work around the configured proxy, or allow a page to supply a proxy.
  const proxy=process.env.https_proxy||process.env.HTTPS_PROXY||process.env.all_proxy||process.env.ALL_PROXY;
  if(proxy){
    if(process.env.PLATFORM_BROWSER_TRUST_EGRESS_PROXY!=='1')throw Error('egress_proxy_not_configured');
    return ['--noproxy',''];
  }
  let timer:ReturnType<typeof setTimeout>|undefined;
  try {
    const addresses=await Promise.race([lookup(u.hostname,{all:true,family:4}),new Promise<never>((_,reject)=>{timer=setTimeout(()=>reject(Error('dns_timeout')),3000)})]);
    if(!addresses.length||addresses.some(a=>blocked.check(a.address,'ipv4')))throw Error('non_public_destination');
    // Pin the actual address used by curl to the checked result. TLS still
    // verifies the approved domain, not the numeric address.
    return ['--noproxy','*','--resolve',u.hostname+':443:'+addresses[0].address];
  }finally{if(timer)clearTimeout(timer)}
}

type RelayResult={status:number;headers:Record<string,string>;body:Buffer};
export async function relay(u:URL,method:string,headers:Record<string,string>):Promise<RelayResult>{
  if(!publicOrigin(u.origin)||u.username||u.password||!READ.has(method))throw Error('not_read_only_api');
  if(u.href.length>12000)throw Error('request_too_large');
  const options=await networkOptions(u);
  // Secrets are passed over stdin, never the command line or logs.
  const lines=['url = '+quote(u.href),'request = '+quote(method),'header = "Accept-Encoding: identity"'];
  let size=0;
  for(const [k,v] of Object.entries(headers)){
    if(hop.test(k)||!/^[\w!#$%&'*+.^`|~-]+$/.test(k)||/[\r\n\0]/.test(v))continue;
    size+=k.length+v.length;if(size>32768)throw Error('request_too_large');
    lines.push('header = '+quote(k+': '+v));
  }
  return new Promise((resolve,reject)=>{
    const cp=spawn('curl',['-q','--silent','--show-error','--compressed','--globoff','--include','--suppress-connect-headers','--proto','=https',
      '--max-time','12','--connect-timeout','5','--max-filesize',String(MAX_BYTES),...options,
      ...(method==='HEAD'?['--head']:[]),'--config','-'],{stdio:['pipe','pipe','pipe']});
    const chunks:Buffer[]=[];let total=0,done=false,headerChecked=false;
    const fail=(reason:string)=>{if(done)return;done=true;cp.kill();reject(Error(reason))};
    const timer=setTimeout(()=>fail('relay_timeout'),15000);
    cp.stderr.resume();cp.stdin.on('error',()=>undefined);
    cp.stdout.on('data',(chunk:Buffer)=>{
      if(done)return;total+=chunk.length;if(total>MAX_BYTES+65536){fail('response_too_large');return}
      chunks.push(chunk);
      if(!headerChecked){
        const sample=Buffer.concat(chunks).toString('latin1');
        const match=sample.match(/HTTP\/\S+ [2-5]\d{2}[^\r\n]*\r\n([\s\S]*?)\r\n\r\n/);
        if(match){
          headerChecked=true;
          if(/(?:^|\r\n)content-type:\s*(?:audio\/|video\/|image\/|application\/octet-stream)/i.test(match[1])||
             /(?:^|\r\n)content-disposition:\s*attachment/i.test(match[1]))fail('non_api_response_blocked');
        }else if(total>65536)fail('invalid_response');
      }
    });
    cp.on('error',()=>{clearTimeout(timer);fail('relay_unavailable')});
    cp.on('close',code=>{
      clearTimeout(timer);if(done)return;if(code!==0){const reasons:Record<number,string>={5:'proxy_dns_failed',6:'dns_failed',7:'connection_failed',28:'relay_timeout',35:'tls_failed',56:'network_receive_failed',60:'certificate_invalid',63:'response_too_large',97:'proxy_connection_failed'};fail(reasons[code??-1]||'relay_failed');return}
      try{
        const data=Buffer.concat(chunks);let pos=0,status=0,h:Record<string,string>={};
        for(let n=0;n<5;n++){
          const end=data.indexOf('\r\n\r\n',pos);if(end<0||end-pos>65536)throw Error();
          const [first,...rows]=data.subarray(pos,end).toString('latin1').split('\r\n');
          status=Number(first.match(/^HTTP\/\S+ (\d{3})(?: |$)/)?.[1]||0);h={};pos=end+4;
          for(const line of rows){
            const colon=line.indexOf(':');if(colon<1)continue;
            const k=line.slice(0,colon).toLowerCase(),v=line.slice(colon+1).trim();
            // No redirect following or cross-origin cookie injection. Preserve CORS headers.
            if(!hop.test(k)&&k!=='set-cookie'&&k!=='location'&&k!=='content-encoding'&&/^[a-z0-9-]+$/.test(k))h[k]=h[k]?h[k]+', '+v:v;
          }
          if(status>=200)break;
        }
        if(status<200||status>599)throw Error();
        if(status>=300&&status<400){fail('redirect_blocked');return}
        const body=method==='HEAD'||status===204||status===205?Buffer.alloc(0):data.subarray(pos);
        if(body.length>MAX_BYTES){fail('response_too_large');return}
        done=true;resolve({status,headers:h,body});
      }catch{fail('invalid_response')}
    });
    cp.stdin.end(lines.join('\n')+'\n');
  });
}

export class ExternalApiAccess {
  private readonly candidates=new Map<string,Row>();
  private readonly approved=new Set<string>();
  private readonly observations:Row[]=[];
  private inFlight=0;private requests=0;private omitted=0;
  constructor(private readonly fetchRead:typeof relay=relay){}
  isApproved(origin:string){return this.approved.has(origin)}
  update(origin:unknown,decision:unknown):boolean{
    const o=publicOrigin(origin);if(!o||!this.candidates.has(o))return false;
    if(decision==='approve')this.approved.add(o);
    else if(decision==='revoke')this.approved.delete(o);
    else return false;
    return true;
  }
  report(){return {scope:'session_only_read_only_https_api',candidates:[...this.candidates.values()].map(c=>({...c,approved:this.approved.has(c.origin)})),
    observations:this.observations.slice(-80),omitted:this.omitted,assertion_result:'not_checked'}}
  async handle(route:Route):Promise<string|null>{
    const req=route.request(),method=req.method().toUpperCase();
    let u:URL;try{u=new URL(req.url())}catch{return 'outside_origin'}
    // Only fetch/XHR and their preflight; not external documents or media.
    if(!['xhr','fetch'].includes(req.resourceType())&&method!=='OPTIONS')return 'outside_origin';
    const origin=publicOrigin(u.origin);if(!origin||u.username||u.password)return 'external_origin_ineligible';
    let c=this.candidates.get(origin);
    if(!c){
      if(this.candidates.size>=MAX_ORIGINS){this.omitted++;return 'external_origin_budget'}
      c={origin,attempts:0,read_attempts:0,write_attempts:0};this.candidates.set(origin,c);
    }
    c.attempts++;if(READ.has(method))c.read_attempts++;else c.write_attempts++;
    if(!READ.has(method)||req.postDataBuffer())return 'external_read_only';
    if(/\.(?:mp3|mp4|m4a|m4s|wav|flac|aac|ogg|webm|m3u8|jpg|jpeg|png|gif|webp)(?:$|\/)/i.test(u.pathname))return 'non_api_resource_blocked';
    if(!this.approved.has(origin))return 'external_api_unapproved';
    if(this.requests>=MAX_REQUESTS||this.inFlight>=6){this.omitted++;return 'external_request_budget'}
    this.requests++;this.inFlight++;
    const observation:Row={origin,method,path:apiPath(u),association:'session_only',transport:'bounded_https_relay',outcome:'pending',assertion_result:'not_checked'};
    this.observations.push(observation);if(this.observations.length>100)this.observations.shift();
    try{
      const r=await this.fetchRead(u,method,await req.allHeaders());
      observation.status=r.status;observation.outcome='upstream_response';observation.response_bytes=r.body.length;
      observation.mime_type=(r.headers['content-type']||'').split(';')[0].slice(0,80);
      // Only shape, never values or identifiers in records.
      if(/[/+]json$/i.test(observation.mime_type)&&r.body.length&&r.body.length<=128*1024){
        try{const v=JSON.parse(r.body.toString('utf8'));observation.response_kind=Array.isArray(v)?'array':v===null?'null':typeof v}catch{/* unavailable */}
      }
      await route.fulfill({status:r.status,headers:r.headers,body:r.body});return null;
    }catch(e){
      const reason=e instanceof Error&&/^[a-z_]{3,40}$/.test(e.message)?e.message:'relay_failed';
      observation.outcome=reason;return reason;
    }finally{this.inFlight--}
  }
}
