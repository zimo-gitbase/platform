/** Trusted local npm development runtime. Only the local Platform backend can
 * admit work; project code is executed after an explicit operator confirmation.
 * This is a dev server, not isolated execution or proof of business readiness.
 */
import * as fs from 'fs';
import * as path from 'path';
import * as http from 'http';
import * as net from 'net';
import * as crypto from 'crypto';
import {spawn, ChildProcess} from 'child_process';
type Stage='checking'|'installing'|'starting'|'ready'|'error'|'stopping';
type Runtime={id:string;owner:string;root:string;source_id:number;commit:string;adapter:string;stage:Stage;url:string;error:string;proc?:ChildProcess;group?:number;cancelled:boolean;created:number};
const entries=new Map<string,Runtime>();
const delay=(ms:number)=>new Promise<void>(r=>setTimeout(r,ms));
const key=process.env.PLATFORM_RUNNER_LOCAL_KEY||'';
export function authorizedLocal(req:http.IncomingMessage){
  const supplied=req.headers['x-platform-local-key'];
  if(!key||typeof supplied!=='string'||!['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress||'')||req.headers.origin)return false;
  const a=Buffer.from(supplied),b=Buffer.from(key);return a.length===b.length&&crypto.timingSafeEqual(a,b);
}
function view(r:Runtime){return {runtime_id:r.id,source_id:r.source_id,commit:r.commit,url:r.url,mode:'local_runtime',status:r.stage,adapter:r.adapter,error:r.error,backend_connected:false}}
export function localList(owner:string){return [...entries.values()].filter(r=>r.owner===owner).map(view)}
export function localStatus(id:string,owner:string){const r=entries.get(id);return r&&r.owner===owner?view(r):null}
export function isLocalRuntime(id:string){return entries.has(id)}
function env(){
  // Do not expose control-plane/model tokens in the environment of tested code.
  const result:NodeJS.ProcessEnv={CI:'1',BROWSER:'none',WRANGLER_SEND_METRICS:'false',npm_config_update_notifier:'false'};
  for(const [k,v] of Object.entries(process.env))if(['PATH','HOME','USER','LOGNAME','SHELL','TMPDIR','TMP','TEMP','LANG','TERM','SystemRoot','HTTP_PROXY','HTTPS_PROXY','NO_PROXY','http_proxy','https_proxy','no_proxy','XDG_CACHE_HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','npm_config_cache','NPM_CONFIG_CACHE','npm_config_registry','NPM_CONFIG_REGISTRY','NODE_EXTRA_CA_CERTS','SSL_CERT_FILE','SSL_CERT_DIR','NODE_USE_ENV_PROXY','NODE_USE_SYSTEM_CA','ALL_PROXY','all_proxy','npm_config_proxy','npm_config_http_proxy','npm_config_https_proxy','npm_config_noproxy','NPM_CONFIG_PROXY','NPM_CONFIG_HTTP_PROXY','NPM_CONFIG_HTTPS_PROXY','NPM_CONFIG_NOPROXY','npm_config_cafile','NPM_CONFIG_CAFILE'].includes(k)||k.startsWith('LC_'))result[k]=v;
  return result;
}
type Adapter={name:string;flags:(p:number)=>string[]};
export function detectAdapter(script:unknown):Adapter{
  if(typeof script!=='string')throw Error('未发现 npm dev 启动命令');
  // Recognize exact script shapes; do not guess a composite command's port.
  if(/^(?:npx(?:\s+(?:-y|--yes))?\s+)?wrangler\s+pages\s+dev(?:\s+[\w./-]+)?$/.test(script.trim()))
    return {name:'Wrangler Pages',flags:p=>['--ip','127.0.0.1','--port',String(p)]};
  if(/^vite(?:\s+dev|\s+serve)?$/.test(script.trim()))
    return {name:'Vite',flags:p=>['--host','127.0.0.1','--port',String(p),'--strictPort']};
  throw Error('暂不支持此 npm dev 启动方式；当前支持 Wrangler Pages 和 Vite');
}
async function port():Promise<number>{
  const s=net.createServer();return new Promise((resolve,reject)=>{
    s.once('error',reject);s.listen(0,'127.0.0.1',()=>{const a=s.address();const p=typeof a==='object'&&a?a.port:0;s.close(()=>p?resolve(p):reject(Error('端口分配失败')))})
  });
}
function aliveGroup(p?:number){
  if(!p)return false;try{process.kill(-p,0);return true}catch(e:any){return e?.code!=='ESRCH'}
}
function signalGroup(r:Runtime,signal:NodeJS.Signals){
  if(r.group)try{process.kill(-r.group,signal)}catch(e:any){if(e?.code!=='ESRCH')throw e}
}
async function terminate(r:Runtime){
  if(!r.group)return;
  signalGroup(r,'SIGTERM');
  for(let i=0;i<15&&aliveGroup(r.group);i++)await delay(100);
  if(aliveGroup(r.group))signalGroup(r,'SIGKILL');
  for(let i=0;i<20&&aliveGroup(r.group);i++)await delay(100);
  if(aliveGroup(r.group))throw Error('本机任务进程尚未确认退出，请稍后再次停止');
  r.group=undefined;r.proc=undefined;
}
export async function closeLocal(id:string,owner:string){
  const r=entries.get(id);if(!r||r.owner!==owner)return false;
  r.cancelled=true;r.stage='stopping';
  await terminate(r);entries.delete(id);return true;
}
export function shutdownLocal(){for(const r of entries.values()){r.cancelled=true;try{signalGroup(r,'SIGKILL')}catch{}}}
function startChild(r:Runtime,args:string[],onOutput?:(data:string)=>void){
  if(r.cancelled)throw Error('已停止');
  const proc=spawn('npm',args,{cwd:r.root,env:env(),detached:true,stdio:['ignore','pipe','pipe'],shell:false});
  r.proc=proc;r.group=proc.pid;
  let exited=false,code:number|null=null,failed=false;
  proc.stdout?.on('data',b=>onOutput?.(String(b)));proc.stderr?.on('data',b=>onOutput?.(String(b)));
  proc.once('error',()=>{failed=true;exited=true});
  proc.once('exit',c=>{code=c;exited=true});
  return {proc,get exited(){return exited},get code(){return code},get failed(){return failed}};
}
function probe(url:string):Promise<boolean>{return new Promise(resolve=>{
  const q=http.get(url,{timeout:1200},res=>{res.resume();resolve((res.statusCode||0)>=200&&(res.statusCode||0)<400)});
  q.on('timeout',()=>{q.destroy();resolve(false)});q.on('error',()=>resolve(false));
})}
function failure(output:string,fallback:string){
  if(/uv_interface_addresses/i.test(output))return '当前运行环境无法读取网络接口，Wrangler 无法绑定本机服务；请在本机桌面环境运行'
  if(/EBADENGINE|Unsupported engine|requires Node\.js|Node\.js version/i.test(output))return '项目所需 Node.js 版本与本机不兼容，请检查 Node 版本'
  if(/EADDRINUSE|address already in use/i.test(output))return '启动端口已被占用，请停止后重试'
  if(/EACCES|permission denied/i.test(output))return '本机文件或目录权限不足，无法执行项目'
  if(/SELF_SIGNED_CERT|UNABLE_TO_VERIFY_LEAF_SIGNATURE|certificate chain|CERT_HAS_EXPIRED/i.test(output))return 'npm 网络证书验证失败，请检查本机代理与受信任 CA 配置（未关闭 TLS 验证）'
  if(/ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ETIMEDOUT|fetch failed/i.test(output))return '依赖下载或服务连接失败，请检查网络与项目配置'
  return fallback
}
function installedDependency(root:string,name:string){
  // Node resolves dependencies through ancestor node_modules as well. Reuse
  // installed workspace/hoisted packages instead of creating another copy.
  if(!/^(?:@[\w.-]+\/)?[\w.-]+$/.test(name))return false;
  let dir=root;
  for(;;){
    if(fs.existsSync(path.join(dir,'node_modules',name,'package.json')))return true;
    const parent=path.dirname(dir);if(parent===dir)return false;dir=parent;
  }
}
async function run(r:Runtime,manifest:any,adapter:Adapter){
  try{
    const buildDeps={...(manifest.dependencies||{}),...(manifest.devDependencies||{})};
    // Prefer existing locally installed dependencies. The checked package
    // manifest/lockfiles are not edited when filling missing dependencies.
    const missing=Object.keys(buildDeps).some(name=>!installedDependency(r.root,name));
    if(missing){
      r.stage='installing';
      const fresh=!fs.existsSync(path.join(r.root,'node_modules'))&&fs.existsSync(path.join(r.root,'package-lock.json'));
      let installTail='';
      const install=startChild(r,fresh?['ci','--no-audit','--no-fund']:['install','--no-save','--package-lock=false','--no-audit','--no-fund'],chunk=>installTail=(installTail+chunk).slice(-8192));
      const deadline=Date.now()+300000;
      while(!install.exited&&!r.cancelled&&Date.now()<deadline)await delay(200);
      if(r.cancelled)return;
      if(!install.exited)throw Error('npm 依赖安装超时');
      if(install.failed||install.code!==0)throw Error(failure(installTail,'npm 依赖安装失败，请检查 Node/npm 版本、网络与项目依赖'));
      // An npm command that exited may have left children. Clear only its group.
      await terminate(r);
    }
    if(r.cancelled)return;
    const p=await port();if(r.cancelled)return;
    r.stage='starting';r.url='http://127.0.0.1:'+p+'/';
    let tail='';
    const child=startChild(r,['run','dev','--',...adapter.flags(p)],chunk=>{
      tail=(tail+chunk.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g,'')).slice(-8192);
    });
    const match=new RegExp('http://(?:127\\.0\\.0\\.1|localhost):'+p+'(?:[/\\s]|$)');
    const limit=Date.now()+180000;
    while(!r.cancelled&&Date.now()<limit&&!child.exited){
      if(match.test(tail)&&await probe(r.url)&&!child.exited&&!r.cancelled){
        r.stage='ready';
        child.proc.once('exit',()=>{if(!r.cancelled){r.stage='error';r.error='被测项目进程已退出';void terminate(r).catch(()=>{})}});
        return;
      }
      await delay(350);
    }
    if(!r.cancelled)throw Error(failure(tail,child.exited?'npm dev 已退出，请检查项目所需配置或 Node 版本':'被测项目未在指定本机端口就绪，请检查启动配置'));
  }catch(e:any){
    if(r.cancelled)return;
    r.stage='error';r.error=e instanceof Error?e.message:'本机启动失败';
    try{await terminate(r)}catch{r.error+='；进程尚未确认退出，请点击停止'}
  }
}
export function startLocal(data:any){
  if(process.platform==='win32')throw Error('本机进程管理当前支持 macOS/Linux');
  if(data.confirm!==true||typeof data.root!=='string'||!path.isAbsolute(data.root)||!Number.isInteger(data.source_id))throw Error('本机目录或运行授权无效');
  const root=fs.realpathSync(data.root);
  if(!fs.statSync(root).isDirectory())throw Error('本机项目目录无效');
  const manifestPath=path.join(root,'package.json');
  if(!fs.existsSync(manifestPath)||fs.statSync(manifestPath).size>1024*1024)throw Error('未找到有效 package.json；请选择实际前端目录');
  const manifest=JSON.parse(fs.readFileSync(manifestPath,'utf8'));
  const adapter=detectAdapter(manifest.scripts?.dev);
  const existing=[...entries.values()].find(r=>r.owner===data.owner);
  if(existing){if(existing.root===root&&existing.source_id===data.source_id)return view(existing);throw Error('当前项目已有本机运行，请先停止再启动另一个目录')}
  // Keep failed records until a scoped stop confirms their processes ended.
  if(entries.size>=4)throw Error('本机运行项目已达上限，请先停止已有项目');
  const r:Runtime={id:crypto.randomUUID(),owner:data.owner,root,source_id:data.source_id,commit:typeof data.commit==='string'?data.commit.slice(0,64):'',adapter:adapter.name,stage:'checking',url:'',error:'',cancelled:false,created:Date.now()};
  entries.set(r.id,r);void run(r,manifest,adapter);return view(r);
}
