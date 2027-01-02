/** Isolated, loopback-only static project preview on the same machine as Chromium.
 * The browser never navigates the control-plane origin or mounts the server's host filesystem.
 */
import * as http from 'http';
import * as crypto from 'crypto';
import {authorizedLocal,startLocal,localList,localStatus,isLocalRuntime,closeLocal} from './local_runtime';
type Preview={id:string;owner:string;server:http.Server;url:string;last:number;source_id:number|null;commit:string};
const previews=new Map<string,Preview>();
const MAX=16*1024*1024;
const mime:Record<string,string>={html:'text/html; charset=utf-8',js:'text/javascript; charset=utf-8',mjs:'text/javascript; charset=utf-8',css:'text/css; charset=utf-8',json:'application/json',svg:'image/svg+xml',png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',gif:'image/gif',webp:'image/webp',ico:'image/x-icon',woff:'font/woff',woff2:'font/woff2',ttf:'font/ttf',wasm:'application/wasm',txt:'text/plain'};
const safe=(p:string)=>typeof p==='string'&&p.length<=300&&!p.includes('\\')&&!p.startsWith('/')&&p.split('/').every(x=>x&&!x.startsWith('.')&&x!=='..')&&!!mime[p.split('.').pop()!.toLowerCase()];
const close=(p:Preview)=>{previews.delete(p.id);p.server.close();p.server.closeAllConnections?.();};
const timer=setInterval(()=>{for(const p of previews.values())if(Date.now()-p.last>30*60_000)close(p)},60000);timer.unref();
function send(res:http.ServerResponse,status:number,body:unknown){res.writeHead(status,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify(body));}
export async function handleRuntimePreview(req:http.IncomingMessage,res:http.ServerResponse,parts:string[],tokenConfigured:boolean){
  try{
    if(req.headers.origin){send(res,403,{ok:false,error:'server-to-server request required'});return}
    if(!tokenConfigured&&!['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress||'')){send(res,401,{ok:false,error:'configure runner token'});return}
    if(req.method!=='POST'){send(res,405,{ok:false,error:'POST required'});return}
    let size=0;const chunks:Buffer[]=[];
    for await(const v of req){const b=Buffer.from(v);size+=b.length;if(size>24*1024*1024){send(res,413,{ok:false,error:'preview package too large'});return}chunks.push(b)}
    const data=JSON.parse(Buffer.concat(chunks).toString()||'{}');
    if(typeof data.owner!=='string'||! /^[a-zA-Z0-9:_-]{1,90}$/.test(data.owner)){send(res,400,{ok:false,error:'owner required'});return}
    if(parts.length===2&&parts[1]==='local'){
      if(!authorizedLocal(req)){send(res,403,{ok:false,error:'本机运行服务尚未授权或未启动；请重新运行 start-runner.sh'});return}
      try{send(res,202,{ok:true,...startLocal(data)})}catch(e:any){send(res,400,{ok:false,error:e instanceof Error?e.message:'本机运行启动失败'})}return;
    }
    if(parts.length===3&&parts[2]==='status'){
      const status=localStatus(parts[1],data.owner);
      if(!status){send(res,404,{ok:false,error:'本机运行会话不存在'});return}
      send(res,200,{ok:true,...status});return;
    }
    if(parts.length===3&&parts[2]==='close'){
      if(isLocalRuntime(parts[1])){
        try{if(!await closeLocal(parts[1],data.owner)){send(res,404,{ok:false,error:'preview not found'});return}send(res,200,{ok:true})}
        catch(e:any){send(res,409,{ok:false,error:e instanceof Error?e.message:'停止进程失败'})}return;
      }
      const p=previews.get(parts[1]);if(!p||p.owner!==data.owner){send(res,404,{ok:false,error:'preview not found'});return}
      close(p);send(res,200,{ok:true});return;
    }
    if(parts.length===2&&parts[1]==='list'){send(res,200,{ok:true,previews:[...[...previews.values()].filter(p=>p.owner===data.owner).map(p=>({runtime_id:p.id,url:p.url,source_id:p.source_id,commit:p.commit})),...localList(data.owner)]});return}
    if(parts.length!==1||!Array.isArray(data.files)||!data.files.length||data.files.length>1500){send(res,400,{ok:false,error:'invalid preview files'});return}
    if(previews.size>=4){send(res,429,{ok:false,error:'preview capacity reached'});return}
    const files=new Map<string,Buffer>();let bytes=0;
    for(const f of data.files){
      if(!f||!safe(f.path)||files.has(f.path)||typeof f.base64!=='string'||! /^[A-Za-z0-9+/]*={0,2}$/.test(f.base64)){send(res,400,{ok:false,error:'invalid static asset'});return}
      const b=Buffer.from(f.base64,'base64');bytes+=b.length;if(bytes>MAX){send(res,413,{ok:false,error:'preview asset budget exceeded'});return}
      files.set(f.path,b);
    }
    if(!files.has('index.html')){send(res,400,{ok:false,error:'index.html missing'});return}
    const id=crypto.randomUUID();
    let preview:Preview;
    const server=http.createServer((r,w)=>{
      if(preview)preview.last=Date.now();
      if(!['GET','HEAD'].includes(r.method||'')){w.writeHead(405);w.end();return}
      let p='';try{p=decodeURIComponent(new URL(r.url||'/','http://localhost').pathname).replace(/^\//,'')}catch{w.writeHead(400);w.end();return}
      if(!p)p='index.html';
      if(p.endsWith('/'))p+='index.html';
      let asset=files.get(p);
      if(!asset&&!p.split('/').pop()?.includes('.')&&String(r.headers.accept||'').includes('text/html')){p='index.html';asset=files.get(p);}
      if(!asset){w.writeHead(404);w.end('Not found');return}
      w.writeHead(200,{'Content-Type':mime[p.split('.').pop()!.toLowerCase()],'X-Content-Type-Options':'nosniff','Cache-Control':'no-store'});
      w.end(r.method==='HEAD'?undefined:asset);
    });
    await new Promise<void>((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',()=>resolve())});
    const addr=server.address();if(!addr||typeof addr==='string'){server.close();throw Error('bind failed')}
    preview={id,owner:data.owner,server,url:'http://127.0.0.1:'+addr.port+'/',last:Date.now(),source_id:Number.isInteger(data.source_id)?data.source_id:null,commit:typeof data.commit==='string'?data.commit.slice(0,64):''};previews.set(id,preview);
    send(res,201,{ok:true,runtime_id:id,url:preview.url,files:files.size,bytes,mode:'static_preview'});
  }catch{send(res,502,{ok:false,error:'runtime preview failed'})}
}
