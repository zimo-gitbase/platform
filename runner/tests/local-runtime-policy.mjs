// Fast policy regressions; no user project or network involved.
import assert from 'node:assert/strict'
import {mkdtempSync, writeFileSync, rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
process.env.PLATFORM_RUNNER_LOCAL_KEY='a'.repeat(64)
const rt=await import('../dist/local_runtime.js')
const req=(key,ip,origin)=>({headers:{'x-platform-local-key':key,...(origin?{origin}:{})},socket:{remoteAddress:ip}})
assert(rt.authorizedLocal(req('a'.repeat(64),'127.0.0.1')))
assert(!rt.authorizedLocal(req('b'.repeat(64),'127.0.0.1')))
assert(!rt.authorizedLocal(req('a'.repeat(64),'192.0.2.1')))
assert(!rt.authorizedLocal(req('a'.repeat(64),'127.0.0.1','https://other.example')))
assert.deepEqual(rt.detectAdapter('npx -y wrangler pages dev .').flags(18087),['--ip','127.0.0.1','--port','18087'])
assert.deepEqual(rt.detectAdapter('vite').flags(18087),['--host','127.0.0.1','--port','18087','--strictPort'])
assert.throws(()=>rt.detectAdapter('vite && npm run deploy'))
assert.throws(()=>rt.detectAdapter('node server.js'))
const root=mkdtempSync(join(tmpdir(),'runtime-policy-'))
try {
 writeFileSync(join(root,'package.json'),JSON.stringify({scripts:{dev:'vite && npm run deploy'}}))
 assert.throws(()=>rt.startLocal({root,source_id:1,owner:'p1:u1',confirm:false}))
 assert.throws(()=>rt.startLocal({root,source_id:1,owner:'p1:u1',confirm:true}))
 assert.equal(rt.localList('p1:u1').length,0)
} finally {rmSync(root,{recursive:true,force:true})}
console.log('PASS local launch key, loopback origin, explicit authorization, Wrangler/Vite adapters and unsafe command rejection')
