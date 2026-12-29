/** Real Vite HTTP proxy regression in a disposable project with two local backends. */
import assert from 'node:assert/strict'
import http from 'node:http'
import {once} from 'node:events'
import {mkdtemp, mkdir, writeFile, copyFile, symlink, rm, unlink} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {resolve,join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
const front=resolve(fileURLToPath(new URL('..',import.meta.url)))
const root=await mkdtemp(join(tmpdir(),'platform-vite-proxy-'))
const fixture=join(root,'frontend')
await mkdir(fixture)
await copyFile(join(front,'vite.config.ts'),join(fixture,'vite.config.ts'))
await symlink(join(front,'node_modules'),join(fixture,'node_modules'),'dir')
const hits=[]
const make=(marker)=>http.createServer((req,res)=>{
  hits.push({marker,method:req.method,path:req.url})
  req.resume()
  res.setHeader('content-type','application/json')
  res.end(JSON.stringify({marker}))
})
const old=make('old'),fresh=make('fresh')
const listen=async s=>{s.listen(0,'127.0.0.1');await once(s,'listening');return s.address().port}
const oldPort=await listen(old),newPort=await listen(fresh)
let vite
const cwd=process.cwd()
try{
  // Simulate a previous Go backend marker left on disk after rollback.
  await writeFile(join(root,'.api-port'),String(oldPort))
  await writeFile(join(root,'.backend-port'),String(newPort))
  process.chdir(fixture)
  vite=await createServer({root:fixture,configFile:join(fixture,'vite.config.ts'),server:{host:'127.0.0.1',port:0,strictPort:true},logLevel:'silent'})
  await vite.listen()
  const base='http://127.0.0.1:'+vite.httpServer.address().port
  let res=await fetch(base+'/api/projects/')
  const stale=(await res.json()).marker
  console.log('marker with stale legacy file:',stale)
  await unlink(join(root,'.api-port'))
  await writeFile(join(root,'.backend-port'),String(oldPort))
  res=await fetch(base+'/api/projects/',{method:'POST',body:'{}'})
  const switched=(await res.json()).marker
  console.log('marker after backend port changes:',switched)
  await writeFile(join(root,'.backend-port'),String(newPort))
  res=await fetch(base+'/api/projects/',{method:'POST',body:'{}'})
  const switchedBack=(await res.json()).marker
  console.log('marker after second backend port change:',switchedBack)
  // These assertions intentionally fail against the original config.
  assert.equal(stale,'fresh','stale .api-port must not win over Django .backend-port')
  assert.equal(switched,'old','running Vite must route to the updated port')
  assert.equal(switchedBack,'fresh','subsequent write must go only to the current port')
  assert.deepEqual(hits.filter(x=>x.method==='POST').map(x=>x.marker),['old','fresh'])
  // No fallback to old process and no anonymous synthetic 500 after restart.
  fresh.closeAllConnections()
  await new Promise(r=>fresh.close(r))
  res=await fetch(base+'/api/projects/')
  assert.equal(res.status,502)
  const unavailable=await res.json()
  assert.equal(unavailable.code,'backend_unreachable')
  assert.equal(hits.filter(x=>x.method==='POST').length,2)
  console.log('PASS actual Vite proxy ignores stale legacy marker, forwards writes to current localhost backend, and reports 502 without falling back')
}finally{
  process.chdir(cwd)
  if(vite)await vite.close()
  for(const s of [old,fresh]){s.closeAllConnections();s.close()}
  await rm(root,{recursive:true,force:true})
}
