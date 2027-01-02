/** Persistent, bounded Chromium sessions. The command caller never supplies executable JS. */
import * as http from 'http';
import * as crypto from 'crypto';
import { ExternalApiAccess } from './external_api';
import { InteractionTrace } from './interaction_trace';
import { BrowserCoverage, navigationReason } from './browser_coverage';
import type { ElementHandle, Page } from '@playwright/test';
import { browserManager, type ManagedBrowser, type ManagedContext } from './browser';

type Json = Record<string, any>;
type Control = { id: string; tag: string; label: string; role: string; type: string; href: string; disabled: boolean; region: string; nav_scope: string; group_key: string; element_key: string; panel_scope?: string; panel_tab_group?: string; inferred_nav_group?: string; nav_state_basis?: string; auto_safe: boolean; selected: boolean; box: {x:number;y:number;width:number;height:number}|null };
type Session = {
  id: string; owner: string; origin: string; allowWrites: boolean; external:ExternalApiAccess; browser: ManagedBrowser;
  context: ManagedContext; page: Page; rev: number; busy: boolean; touched: number;
  latest: Json; controls: Map<string, ElementHandle>; blocked: Json[]; traffic: Json[];
  events: Json[]; navigationEvents: Json[]; navigationTruncated: boolean; explored: Set<string>; sequence: number; closed: boolean; root?: Json; sourceSnapshot?:Json; blockedTotal:number; coverage:BrowserCoverage; trace:InteractionTrace;
};
const sessions = new Map<string, Session>();
const MAX_SESSIONS = 6;
const IDLE_MS = 15 * 60_000;
let opening = 0;
const viewport = { width: 1280, height: 800 };
const selector = 'a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=tab],[role=menuitem],[contenteditable=true]';

class InputError extends Error { constructor(public status:number,message:string){super(message);} }
const check = (ok:unknown, status:number, message:string) => { if(!ok) throw new InputError(status,message); };
function urlFor(raw:unknown, origin?:string): URL {
  check(typeof raw === 'string' && raw.length <= 2000,400,'invalid URL');
  let u: URL;
  try { u = new URL(raw as string); } catch { throw new InputError(400,'invalid URL'); }
  check(['http:','https:'].includes(u.protocol)&&!u.username&&!u.password,400,'only HTTP(S) without embedded credentials');
  check(!['169.254.169.254','metadata.google.internal','100.100.100.200'].includes(u.hostname.toLowerCase()),403,'metadata endpoint forbidden');
  if(origin) check(u.origin===origin,403,'outside approved origin');
  return u;
}
function cleanUrl(raw:string, origin:string):string {
  try { const u=new URL(raw); return u.origin===origin ? u.origin+u.pathname+u.hash.split('?')[0] : '[outside origin]'; } catch{return '';}
}
function note(arr:Json[],row:Json){arr.push(row);if(arr.length>100)arr.shift();}
function ownerOf(body:Json):string {
  check(typeof body.owner==='string' && /^[a-zA-Z0-9:_-]{1,90}$/.test(body.owner),400,'owner required');
  return body.owner;
}
async function dispose(s:Session) {
  if(s.closed)return;
  s.closed=true;sessions.delete(s.id);
  await s.context.close().catch(()=>undefined);
  await s.browser.close().catch(()=>undefined);
}
const timer=setInterval(()=>{for(const s of sessions.values())if(!s.busy&&Date.now()-s.touched>IDLE_MS)void dispose(s);},60_000);timer.unref();

async function settleRenderedPage(p:Page, previous?:Json):Promise<boolean>{
  // Navigation promise/networkidle can resolve before a lazy SPA route has mounted.
  // Poll bounded, visible structural evidence instead of treating a spinner/blank page as a module.
  const deadline=Date.now()+6500;let last='',stable=0;
  while(Date.now()<deadline){
    await new Promise(r=>setTimeout(r,250));
    let sample:{signature:string;ready:boolean;heading:string;title:string}|null=null;
    try{sample=await p.evaluate(()=>{
      const visible=(e:Element)=>!!(e as HTMLElement).getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
      const headings=Array.from(document.querySelectorAll('h1,[role=heading][aria-level="1"]')).filter(visible).map(e=>(e.textContent||'').trim()).join('|');
      const text=(document.body?.innerText||'').trim();
      const controls=Array.from(document.querySelectorAll('a[href],button,[role=tab],[role=link]')).filter(visible).length;
      return {signature:location.href+'|'+document.title+'|'+headings+'|'+controls,ready:!!text&&(!!headings||controls>0),heading:headings,title:document.title};
    });}catch{/* browser is still navigating */}
    if(!sample?.ready){last='';stable=0;continue}
    stable=sample.signature===last?stable+1:0;last=sample.signature;
    const changedRoute=previous&&previous.url.startsWith('http')&&cleanUrl(p.url(),new URL(previous.url).origin)!==previous.url;
    // When the route changes, allow the old page title/heading time to unmount.
    const oldPrimary=(previous?.primary_headings||[]).join('|');
    const stillOld=changedRoute&&oldPrimary===sample.heading&&previous?.title===sample.title;
    if(stable>=2&&!stillOld)return true;
    if(stable>=7)return true; // some legitimate route changes reuse the same page header
  }
  return false;
}
async function snapshot(s:Session,renderSettled=true):Promise<Json>{
  await Promise.all([...s.controls.values()].map(h=>h.dispose().catch(()=>undefined)));
  s.controls.clear();s.rev+=1;
  const p=s.page;
  // The screenshot is from this exact page/context; never a browser opened by the other client.
  const handles=await p.locator(selector).elementHandles();
  const rows:Control[]=[];let scanned=0;
  try{
    // Read the exact bounded ElementHandle array in one browser round trip.
    // Keep IDs bound to those handles; never reselect by index after rendering.
    // Large hydrated data lists otherwise cost hundreds of sequential CDP calls.
    const bounded=handles.slice(0,500);
    const observations=await p.evaluate(nodes=>nodes.map(node=>{

        const el=node as HTMLElement;const r=el.getBoundingClientRect();const st=getComputedStyle(el);
        if(!el.isConnected||r.width<=0||r.height<=0||st.visibility==='hidden'||st.display==='none')return null;
        const input=el as HTMLInputElement;
        const label=el.getAttribute('aria-label')||input.labels?.[0]?.textContent||el.getAttribute('placeholder')||(el.textContent||'').trim()||el.getAttribute('title')||'';
        const href=el.getAttribute('href')||'';
        const nav=el.closest('nav,[role=navigation],header,aside,main,[role=main],[role=tablist],[role=menu],[role=menubar]');
        const role=el.getAttribute('role')||'';
        const landmark=el.closest('nav,[role=navigation],header,aside,[role=menubar]');
        const inContent=!!el.closest('main,[role=main],article,[role=dialog],dialog');
        const tabGroup=el.closest('[role=tablist]');
        const navScope=tabGroup ? 'tablist' : landmark&&!inContent ? 'global' : 'content';
        const group=tabGroup||landmark;
        // Use structural identity of the actual navigation container, not page route prefixes.
        const groupPath=(node:Element|null)=>{const parts:string[]=[];while(node&&node!==document.body&&parts.length<12){
          let pos=0;let n=node;while(n.previousElementSibling){pos++;n=n.previousElementSibling}
          parts.unshift(node.tagName.toLowerCase()+':'+pos);node=node.parentElement;
        }return parts.join('/');};
        const selected=el.getAttribute('aria-selected')==='true'||el.getAttribute('aria-current')==='page';
        const rawHref=el.getAttribute('href')||'';
        const autoSafe=(el.tagName==='A'&&!!rawHref&&!el.hasAttribute('download')&&!el.getAttribute('target')&&
          !rawHref.includes('?')&&!rawHref.includes('#'))||
          (role==='tab'&&!!tabGroup&&el.getAttribute('aria-selected')==='false'&&!!el.getAttribute('aria-controls'));
        
        return {tag:el.tagName.toLowerCase(),label:String(label).trim().replace(/\s+/g,' ').slice(0,100),
          role,type:el.getAttribute('type')||'',href,disabled:Boolean(input.disabled)||el.getAttribute('aria-disabled')==='true',
          region:nav ? (nav.getAttribute('role')||nav.tagName.toLowerCase()) : '',nav_scope:navScope,group_key:groupPath(group),element_key:groupPath(el),auto_safe:autoSafe,selected,
          box: r.bottom>=0&&r.right>=0&&r.top<innerHeight&&r.left<innerWidth ? {x:Math.round(r.x),y:Math.round(r.y),width:Math.round(r.width),height:Math.round(r.height)}:null};
      }),bounded);
    for(let i=0;i<observations.length;i++){
      if(rows.length>=160)break;
      scanned++;
      const row=observations[i],h=bounded[i];
      if(!row)continue;
      const id='e'+rows.length;
      let href='';
      if(row.href){try{href=cleanUrl(new URL(row.href,p.url()).href,s.origin)}catch{/* unresolved */}}
      rows.push({...row,id,href});s.controls.set(id,h);
    }
   }finally{const retained=new Set(s.controls.values());await Promise.all(handles.filter(h=>!retained.has(h)).map(h=>h.dispose().catch(()=>undefined)));}
  const semantic=await p.evaluate(()=>{
    const safe=(el:Element)=>!!(el as HTMLElement).getClientRects().length&&getComputedStyle(el).visibility!=='hidden';
    const text=(el:Element)=>(el.textContent||'').trim().replace(/\s+/g,' ').slice(0,120);
    const groupPath=(node:Element|null)=>{const parts:string[]=[];while(node&&node!==document.body&&parts.length<12){
      let pos=0;let n=node;while(n.previousElementSibling){pos++;n=n.previousElementSibling}
      parts.unshift(node.tagName.toLowerCase()+':'+pos);node=node.parentElement;
    }return parts.join('/');};
    const navGroups:{group_key:string;landmark_key:string;selected_label:string;items:string[];basis:string}[]=[];
    const label=(e:Element)=>(e.getAttribute('aria-label')||text(e)||e.getAttribute('title')||'').trim().slice(0,100);
    // Non-ARIA navigation: derive selection from one repeated sibling group's
    // class AND computed visual style contrast. No product names, IDs or class tokens.
    for(const nav of Array.from(document.querySelectorAll('nav,[role=navigation],[role=menubar]')).filter(safe)){
      if(nav.closest('main,[role=main],article,[role=dialog],dialog'))continue;
      const parents=new Set(Array.from(nav.querySelectorAll('button,[role=button]')).filter(safe).map(e=>e.parentElement).filter(Boolean));
      for(const parent of parents){
        if(!parent)continue;
        const siblings=Array.from(parent.children).filter(e=>e.matches('button,[role=button]')&&safe(e));
        if(siblings.length<3||siblings.length>12||siblings.some(e=>e.hasAttribute('aria-selected')||e.hasAttribute('aria-current')))continue;
        const labels=siblings.map(label);if(labels.some(l=>!l)||new Set(labels).size!==labels.length)continue;
        const classes=siblings.map(e=>Array.from(e.classList).sort());
        const common=classes[0].filter(c=>classes.every(cs=>cs.includes(c)));if(!common.length)continue;
        const styles=siblings.map(e=>{const st=getComputedStyle(e);return [st.backgroundColor,st.backgroundImage,st.borderColor,st.borderWidth,st.color,st.fontWeight,st.boxShadow].join('|')});
        const signatures=classes.map((cs,i)=>JSON.stringify([cs,styles[i]]));
        const counts=new Map<string,number>();for(const sig of signatures)counts.set(sig,(counts.get(sig)||0)+1);
        const dominant=[...counts].find(([,n])=>n===siblings.length-1);
        if(!dominant||counts.size!==2)continue;
        const index=signatures.findIndex(sig=>sig!==dominant[0]);const baseIndex=signatures.findIndex(sig=>sig===dominant[0]);
        if(classes[index].join(' ')===classes[baseIndex].join(' ')||styles[index]===styles[baseIndex])continue;
        navGroups.push({group_key:groupPath(parent),landmark_key:groupPath(nav),selected_label:labels[index],items:labels,
          basis:'repeated_sibling_class_and_computed_style'});
      }
    }
    const explicitDialogs=Array.from(document.querySelectorAll('[role=dialog],dialog[open]')).filter(safe).map(e=>text(e).split('\n')[0]).filter(Boolean).slice(0,5);
    const overlayCandidates:{label:string;basis:string;group_key:string}[]=[];
    const panelRefs:{key:string;node:Element;label:string}[]=[];
    for(const e of Array.from(document.querySelectorAll('[role=dialog],dialog[open]')).filter(safe)){
      const heading=e.querySelector('h1,h2,h3,[role=heading]');
      const name=e.getAttribute('aria-label')||(heading?text(heading):'')||text(e).slice(0,80);
      if(name)panelRefs.push({key:groupPath(e),node:e,label:name});
    }
    // Recognize non-semantic backdrops conservatively: large positioned surface,
    // elevated stacking, painted backdrop and a distinct panel with controls.
    // This is DOM/layout evidence, not a screenshot-model classification.
    for(const e of Array.from(document.body?.querySelectorAll('div,section,aside')||[]).slice(0,2500)){
      if(!safe(e)||e.matches('[role=dialog],dialog[open]'))continue;
      const st=getComputedStyle(e);const z=Number(st.zIndex);
      const positioned=['fixed','absolute'].includes(st.position);
      const inlinePanel=st.position==='static'&&z>=100&&['flex','grid'].includes(st.display)&&st.justifyContent==='center';
      if((!positioned&&!inlinePanel)||z<10||!Number.isFinite(z))continue;
      const r=e.getBoundingClientRect();const area=Math.max(0,Math.min(r.right,innerWidth)-Math.max(0,r.left))*Math.max(0,Math.min(r.bottom,innerHeight)-Math.max(0,r.top));
      if(area<innerWidth*innerHeight*.30||st.backgroundColor==='rgba(0, 0, 0, 0)'&&st.backdropFilter==='none')continue;
      const panel=Array.from(e.children).find(x=>safe(x)&&x.querySelector('button,input,[role=button]'));
      if(!panel)continue;const pr=panel.getBoundingClientRect();
      if(pr.width>=r.width*.98&&pr.height>=r.height*.98||pr.width<120||pr.height<70)continue;
      const first=Array.from(panel.children).find(x=>safe(x)&&text(x));
      const name=first?text(first).slice(0,80):'';
      if(name){
        overlayCandidates.push({label:name,basis:positioned?'positioned_backdrop_and_distinct_control_panel':'elevated_centered_inline_panel',group_key:groupPath(e)});
        panelRefs.push({key:groupPath(e),node:panel,label:name});
      }
      if(overlayCandidates.length>=5)break;
    }
    // A functional panel may contain an independently changing group of views.
    // Only recognize a single unambiguous visible panel; do not infer navigation
    // from action buttons, inputs, switches, or unrelated repeated cards.
    const panelGroups:{group_key:string;panel_key:string;selected_label:string;items:{label:string;element_key:string}[];basis:string}[]=[];
    const panelScopes=panelRefs.map(p=>({key:p.key,element_key:groupPath(p.node),label:p.label}));
    if(panelRefs.length===1){
      const panel=panelRefs[0];
      const parents=new Set(Array.from(panel.node.querySelectorAll('button,[role=tab],[role=button]')).filter(safe).map(e=>e.parentElement).filter(Boolean));
      for(const parent of parents){
        if(!parent)continue;
        const siblings=Array.from(parent.children).filter(e=>e.matches('button,[role=tab],[role=button]')&&safe(e));
        if(siblings.length<2||siblings.length>10||siblings.some(e=>e.getAttribute('aria-disabled')==='true'||(e as HTMLButtonElement).disabled||e.getAttribute('type')==='submit'||e.closest('form')))continue;
        const labels=siblings.map(label);if(labels.some(l=>!l)||new Set(labels).size!==labels.length)continue;
        let index=-1,basis='';
        if(parent.getAttribute('role')==='tablist'&&siblings.every(e=>e.getAttribute('role')==='tab')){
          const selected=siblings.map(e=>e.getAttribute('aria-selected')==='true');
          if(selected.filter(Boolean).length===1&&siblings.every(e=>e.hasAttribute('aria-controls'))){index=selected.indexOf(true);basis='explicit_panel_tablist';}
        }else if(siblings.length>=3&&siblings.every(e=>!e.hasAttribute('aria-selected')&&!e.hasAttribute('aria-current'))){
          const classes=siblings.map(e=>Array.from(e.classList).sort());
          const common=classes[0].filter(c=>classes.every(cs=>cs.includes(c)));if(!common.length)continue;
          const styles=siblings.map(e=>{const st=getComputedStyle(e);return [st.backgroundColor,st.backgroundImage,st.borderColor,st.borderWidth,st.color,st.fontWeight,st.boxShadow].join('|')});
          const signatures=classes.map((cs,i)=>JSON.stringify([cs,styles[i]]));
          const counts=new Map<string,number>();for(const sig of signatures)counts.set(sig,(counts.get(sig)||0)+1);
          const majority=[...counts].find(([,n])=>n===siblings.length-1);
          if(majority&&counts.size===2){
            const selected=signatures.findIndex(sig=>sig!==majority[0]),base=signatures.findIndex(sig=>sig===majority[0]);
            // Require both a class-membership and visual-style difference.
            if(classes[selected].join(' ')!==classes[base].join(' ')&&styles[selected]!==styles[base]){
              // Navigation-like groups are aligned horizontally or vertically and
              // their controls have similar heights/widths; exclude card grids.
              const boxes=siblings.map(e=>e.getBoundingClientRect());
              const horizontal=boxes.every(b=>Math.abs(b.y-boxes[0].y)<12);
              const vertical=boxes.every(b=>Math.abs(b.x-boxes[0].x)<12);
              if(horizontal||vertical){index=selected;basis='repeated_panel_sibling_state';}
            }
          }
        }
        if(index>=0)panelGroups.push({group_key:groupPath(parent),panel_key:panel.key,selected_label:labels[index],
          items:siblings.map((e,i)=>({label:labels[i],element_key:groupPath(e)})),basis});
      }
    }
    return {headings:Array.from(document.querySelectorAll('h1,h2,h3,[role=heading]')).filter(safe).map(text).filter(Boolean).slice(0,24),
      primary_headings:Array.from(document.querySelectorAll('h1,[role=heading][aria-level="1"]')).filter(safe).map(text).filter(Boolean).slice(0,3),
      breadcrumbs:Array.from(document.querySelectorAll('[aria-label*=breadcrumb i],.el-breadcrumb,[role=navigation][aria-label*=path i]')).filter(safe).map(text).filter(Boolean).slice(0,8),
      dialogs:explicitDialogs,overlay_candidates:overlayCandidates,nav_groups:navGroups,panel_groups:panelGroups,panel_scopes:panelScopes,
      active:Array.from(document.querySelectorAll('[aria-current=page],[role=tab][aria-selected=true]')).filter(safe).map(text).filter(Boolean).slice(0,10)};
  });
  for(const c of rows){
    const matches=semantic.nav_groups.filter(g=>g.landmark_key===c.group_key&&g.items.includes(c.label));
    if(matches.length===1&&c.nav_scope==='global'&&!c.href){
      const group=matches[0];c.inferred_nav_group=group.group_key;c.nav_state_basis=group.basis;
      c.selected=group.selected_label===c.label;c.auto_safe=!c.selected;
    }
  }
  for(const c of rows){
    const scope=semantic.panel_scopes.find(p=>c.element_key===p.element_key||c.element_key.startsWith(p.element_key+'/'));
    if(scope)c.panel_scope=scope.key;
    const groups=semantic.panel_groups.filter(g=>g.panel_key===c.panel_scope&&g.items.some(i=>i.element_key===c.element_key));
    if(groups.length===1){
      const g=groups[0];c.panel_tab_group=g.group_key;c.selected=g.selected_label===c.label;
      c.auto_safe=!c.selected;c.nav_state_basis=g.basis;
    }
  }
  const dialog=semantic.dialogs.length>0||semantic.overlay_candidates.length>0;
  const navSelection=semantic.nav_groups.map(g=>({group_key:g.group_key,label:g.selected_label,basis:g.basis}));
  const contentSignature=crypto.createHash('sha256').update(JSON.stringify([semantic.headings,rows.filter(c=>c.nav_scope!=='global').map(c=>[c.tag,c.label,c.role])])).digest('hex').slice(0,24);
  const image=await p.screenshot({type:'jpeg',quality:65,timeout:8000});
  const url=cleanUrl(p.url(),s.origin);
  const fingerprint=crypto.createHash('sha256').update(JSON.stringify([url,semantic,rows.map(c=>[c.tag,c.label,c.role,c.region,c.href])])).digest('hex').slice(0,24);
  const title=(await p.title()).slice(0,160);
  const identityUrl=s.sourceSnapshot?.source_id ? 'source:'+s.sourceSnapshot.source_id+url.slice(s.origin.length) : url;
  const normalizedActive=semantic.active.map(t=>t.replace(/\s*[（(]\d+[）)]$/,'').trim());
  const primary=semantic.primary_headings.length?semantic.primary_headings:[title];
  // Lower-level content headings frequently change after sorting, filtering or editing.
  const panelActive=semantic.panel_groups.length===1?semantic.panel_groups[0].selected_label:'';
  const baseActive=panelActive?normalizedActive.filter(t=>t!==panelActive):normalizedActive;
  const identity:any[]=[identityUrl,primary,semantic.breadcrumbs,baseActive,dialog];
  if(navSelection.length||semantic.overlay_candidates.length)identity.push(navSelection.map(g=>[g.group_key,g.label]),semantic.overlay_candidates.map(d=>[d.group_key,d.label]));
  const panelBaseKey=crypto.createHash('sha256').update(JSON.stringify(identity)).digest('hex').slice(0,24);
  const panelSelection=semantic.panel_groups.map(g=>({group_key:g.group_key,label:g.selected_label,basis:g.basis,panel_scope:g.panel_key}));
  const panelScope=semantic.panel_scopes.length===1?semantic.panel_scopes[0].key:undefined;
  // Multiple groups may represent filters or independent components, not a view hierarchy.
  const nestedSelection=panelSelection.length===1&&!!panelScope&&dialog;
  const panelContentSignature=nestedSelection?crypto.createHash('sha256').update(JSON.stringify(rows.filter(c=>c.panel_scope===panelScope&&!c.panel_tab_group).map(c=>[c.tag,c.type,c.label,c.role]))).digest('hex').slice(0,24):undefined;
  const pageKey=nestedSelection?crypto.createHash('sha256').update(JSON.stringify([panelBaseKey,panelSelection.map(g=>[g.group_key,g.label])])).digest('hex').slice(0,24):panelBaseKey;
  // Exact v1 observation hash enables an existing module to retain its database ID.
  // Do not guess old identities across differing content or origins.
  const legacyPageKey=crypto.createHash('sha256').update(JSON.stringify([url,semantic.headings,semantic.breadcrumbs,normalizedActive])).digest('hex').slice(0,24);
  const observation={page_key:pageKey,legacy_page_key:!nestedSelection&&!navSelection.length&&!semantic.overlay_candidates.length?legacyPageKey:undefined,url,title,headings:semantic.headings,primary_headings:semantic.primary_headings,breadcrumbs:semantic.breadcrumbs,
    active:semantic.active,nav_selection:navSelection,content_signature:contentSignature,panel_key:nestedSelection?panelBaseKey:undefined,panel_selection:nestedSelection?panelSelection:[],panel_content_signature:panelContentSignature,dialog,dialog_label:semantic.overlay_candidates[0]?.label||semantic.dialogs[0]||'',dialog_evidence:semantic.overlay_candidates,render_settled:renderSettled,revision:s.rev,screenshot_sha256:crypto.createHash('sha256').update(image).digest('hex')};
  if(!s.root)s.root=observation;
  s.latest={session_id:s.id,revision:s.rev,view_id:fingerprint,url,title,viewport,root_observation:s.root,page_observation:observation,source_snapshot:s.sourceSnapshot,
    ...semantic,controls:rows,screenshot:'data:image/jpeg;base64,'+image.toString('base64'),
    screenshot_sha256:crypto.createHash('sha256').update(image).digest('hex'),captured_at:new Date().toISOString(),allow_writes:s.allowWrites,
    external_api:s.external.report(),interaction_trace:s.trace.report(),blocked:s.blocked.slice(-20),traffic:s.traffic.slice(-40),events:s.events.slice(-60),navigation_events:s.navigationEvents.slice(),navigation_truncated:s.navigationTruncated,control_scan_truncated:scanned<handles.length};
  s.coverage.observe(s.latest);s.latest.coverage=s.coverage.report(s.latest);
  return s.latest;
}
async function open(body:Json){
  const owner=ownerOf(body);const u=urlFor(body.url);
  check(sessions.size+opening<MAX_SESSIONS,429,'browser session capacity reached');
  if(body.allow_writes!==undefined)check(typeof body.allow_writes==='boolean',400,'allow_writes must be boolean');
  opening++;let browser:ManagedBrowser|undefined;let s:Session|undefined;
  try{
    browser=await browserManager.launch();
    const context=await browser.newContext({viewport,acceptDownloads:false,serviceWorkers:'block'});
    const page=await context.newPage();
    const external=new ExternalApiAccess();
    s={id:crypto.randomUUID(),owner,origin:u.origin,allowWrites:body.allow_writes===true,external,browser,context,page,
      rev:0,busy:true,touched:Date.now(),latest:{},controls:new Map(),blocked:[],traffic:[],events:[],navigationEvents:[],navigationTruncated:false,explored:new Set(),sequence:0,closed:false,blockedTotal:0,trace:new InteractionTrace(page,u.origin,o=>external.isApproved(o)),coverage:new BrowserCoverage(u.origin),sourceSnapshot:body.source_snapshot&&typeof body.source_snapshot==='object'?{runtime_id:body.source_snapshot.runtime_id,source_id:body.source_snapshot.source_id,commit:body.source_snapshot.commit}:undefined};
    const active=s;
    await context.context.route('**/*',async route=>{
      const req=route.request();let allowed=false;
      try{allowed=new URL(req.url()).origin===active.origin;}catch{/* blocked */}
      const method=req.method().toUpperCase();
      if(!allowed){
        const reason=await active.external.handle(route);
        if(reason){active.blockedTotal++;note(active.blocked,{method,url:'[outside origin]',reason});await route.abort().catch(()=>undefined)}
      }else if(!active.allowWrites&&!['GET','HEAD','OPTIONS'].includes(method)){
        active.blockedTotal++;note(active.blocked,{method,url:cleanUrl(req.url(),active.origin),reason:'read_only'});await route.abort();
      }else await route.continue();
    });
    await context.context.routeWebSocket('**/*',ws=>{
      let allowed=false;try{const x=new URL(ws.url());x.protocol=x.protocol==='wss:'?'https:':'http:';allowed=x.origin===active.origin;}catch{/* blocked */}
      if(active.allowWrites&&allowed)ws.connectToServer();else ws.close();
    });
    context.context.on('page',p=>{if(p!==page)void p.close().catch(()=>undefined);});
    page.on('download',d=>{active.blockedTotal++;note(active.blocked,{reason:'download'});void d.cancel().catch(()=>undefined);});
    page.on('dialog',d=>void d.dismiss().catch(()=>undefined));
    // Legacy traffic is a timing hint only. Index at request start so that
    // slow responses do not move to a subsequent action.
    const windows=new WeakMap<object,number>();
    page.on('request',q=>windows.set(q,active.sequence));
    page.on('response',r=>{const q=r.request();if(['xhr','fetch','document'].includes(q.resourceType()))
      note(active.traffic,{method:q.method(),url:cleanUrl(r.url(),active.origin),status:r.status(),action_sequence:windows.get(q),association:'time_window_only'});});
    // Playwright route handlers alone do not intercept every request in a redirect
    // chain. Check each actual Chromium response before a cross-origin redirect
    // can escape the session boundary. Same-origin redirects remain functional.
    const redirectGuard=await context.context.newCDPSession(page);
    redirectGuard.on('Fetch.requestPaused',event=>void (async()=>{
      let denied=false;
      try{
        const status=event.responseStatusCode||0;
        const location=event.responseHeaders?.find(h=>h.name.toLowerCase()==='location')?.value;
        if(status>=300&&status<400&&location){
          try{const target=new URL(location,event.request.url);denied=target.origin!==active.origin||!!target.username||!!target.password}catch{denied=true}
        }
        if(denied){
          active.blockedTotal++;note(active.blocked,{method:event.request.method,url:'[redirect]',reason:'outside_origin_redirect'});
          await redirectGuard.send('Fetch.failRequest',{requestId:event.requestId,errorReason:'BlockedByClient'});
        }else await redirectGuard.send('Fetch.continueResponse',{requestId:event.requestId});
      }catch{
        // A failed response decision must not silently release the paused request.
        await redirectGuard.send('Fetch.failRequest',{requestId:event.requestId,errorReason:'BlockedByClient'}).catch(()=>undefined);
      }
    })());
    await redirectGuard.send('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Response'}]});
    await active.trace.start();
    await page.goto(u.href,{waitUntil:'domcontentloaded',timeout:15000});
    await page.waitForLoadState('networkidle',{timeout:2000}).catch(()=>undefined);
    const settled=await settleRenderedPage(page);const state=await snapshot(s,settled);sessions.set(s.id,s);s.busy=false;return state;
  }catch(e){if(s)await dispose(s);else if(browser)await browser.close().catch(()=>undefined);throw e;}finally{opening--;}
}
function requireSession(id:string,owner:string){
  const s=sessions.get(id);
  check(s&&s.owner===owner&&!s.closed,404,'browser session not found');
  return s!;
}
async function act(s:Session,body:Json){
  let action=String(body.action||'');
  check(['snapshot','click','click_point','fill','press','back','navigate','scroll','wait','discover','explore'].includes(action),400,'unsupported action');
  check(!s.busy,409,'session busy');
  if(action!=='snapshot')check(Number.isInteger(body.revision)&&body.revision===s.rev,409,'stale snapshot; refresh first');
  const automatedExplore=action==='explore';
  let coveragePlan:ReturnType<BrowserCoverage['plan']>['plan'];
  if(automatedExplore){
    check(!s.allowWrites,403,'exploration requires read-only session');
    const next=s.coverage.plan(s.latest);coveragePlan=next.plan;
    if(!coveragePlan)return {ok:true,state:s.latest,discovery:{status:next.status,complete:false}};
    action=coveragePlan.kind==='back'?'back':'click';body={...body,target:coveragePlan.target};
  }
  const automatic=action==='discover';
  const discoveryKey=(c:Control)=> c.panel_tab_group?'panel:'+s.latest.page_observation?.panel_key+':'+c.panel_tab_group+':'+c.label:c.href ? 'link:'+c.href : c.inferred_nav_group?'nav:'+s.latest.url+':'+c.inferred_nav_group+':'+c.label:'tab:'+s.latest.url+':'+c.group_key+':'+c.label;
  if(automatic){
    check(!s.allowWrites,403,'discovery requires read-only session');
    const activePanel=s.latest.page_observation?.dialog;
    if(activePanel&&!s.latest.page_observation?.panel_key)return {ok:true,state:s.latest,
      discovery:{status:'panel_requires_review',attempted:s.explored.size,complete:false,reason:'No unambiguous internal navigation group; do not click arbitrary panel controls.'}};
    if(s.latest.page_observation?.render_settled===false)return {ok:true,state:s.latest,
      discovery:{status:'render_unsettled',attempted:s.explored.size,complete:false,reason:'Refresh once the page renders; no navigation was assumed.'}};
    if(s.explored.size>=300||s.navigationTruncated)return {ok:true,state:s.latest,
      discovery:{status:'budget_reached',attempted:s.explored.size,complete:false}};
    const visited=new Set([s.root?.url,...s.navigationEvents.map(e=>e.to_url)]);
    const visitedNav=new Set<string>();const visitedPanel=new Set<string>();
    for(const obs of [s.root,...s.navigationEvents.map(e=>e.to_page)]){
      if(!obs||obs.render_settled===false)continue;
      if(obs.dialog){for(const group of obs.panel_selection||[])visitedPanel.add('panel:'+obs.panel_key+':'+group.group_key+':'+group.label);continue;}
      for(const group of obs.nav_selection||[])visitedNav.add('nav:'+obs.url+':'+group.group_key+':'+group.label);
    }
    const choices=(s.latest.controls as Control[]).filter(c=>{
      if(navigationReason(s.latest,c,s.origin)!=='safe_candidate'||s.explored.has(discoveryKey(c)))return false;
      if(activePanel)return !!c.panel_tab_group&&!c.selected&&!!c.box&&!visitedPanel.has(discoveryKey(c));
      if(c.panel_scope)return false;
      if(c.href)return c.href.startsWith(s.origin+'/')&&!visited.has(c.href);
      return !c.selected&&!!c.box&&(c.role==='tab'||!!c.inferred_nav_group&&!visitedNav.has(discoveryKey(c)));
    }).sort((a,b)=>Number(!!b.box)-Number(!!a.box));
    if(body.target!==undefined&&!choices.some(c=>c.id===body.target))throw new InputError(409,'requested navigation target is not an eligible current candidate');
    if(!choices.length)return {ok:true,state:s.latest,discovery:{status:'no_safe_candidate_on_current_page',attempted:s.explored.size,complete:false,
      reason:'Only bounded rendered links, explicit tabs and evidenced navigation groups are eligible; other pages, unscanned/offscreen controls and unknown interactions require further exploration.'}};
    const selected=body.target!==undefined?choices.find(c=>c.id===body.target)!:choices[0];s.explored.add(discoveryKey(selected));action='click';body={...body,target:selected.id};
  }
  s.busy=true;s.touched=Date.now();const before=s.latest;
  let target='',error='',started=Date.now(),settled=true;s.sequence++;
  const blockStart=s.blockedTotal;let control:Json|undefined;let trackedControl:Control|undefined;
  try{
    if(action==='click'||action==='fill'||action==='press'){
      const h=s.controls.get(String(body.target||''));check(h,400,'target not in current snapshot');
      const c=(before.controls as Control[]).find(x=>x.id===body.target)!;trackedControl=c;target=c.label||c.id;control={label:c.label,tag:c.tag,role:c.role,region:c.region,href:c.href,nav_scope:c.nav_scope,group_key:c.group_key,inferred_nav_group:c.inferred_nav_group,panel_tab_group:c.panel_tab_group,panel_scope:c.panel_scope,nav_state_basis:c.nav_state_basis};
      check(!c.disabled,400,'control disabled');
      await s.trace.begin(s.sequence,action,h!,c,before.page_observation);
      // CDP briefly pauses each listener to record its runtime location.
      // Leave time for framework-level bubbling listeners on slower runners.
      const timeout=12_000;
      if(action==='click')await h!.click({timeout});
      else if(action==='fill'){check(typeof body.value==='string'&&body.value.length<=2000,400,'invalid input');await h!.fill(body.value,{timeout});}
      else{check(['Enter','Tab','Escape','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Space'].includes(body.key),400,'unsupported key');await h!.press(body.key,{timeout});}
    }else if(action==='click_point'){
      check(Number.isFinite(body.x)&&Number.isFinite(body.y)&&body.x>=0&&body.x<viewport.width&&body.y>=0&&body.y<viewport.height,400,'outside viewport');
      target='pixel';
      const hits=(before.controls as Control[]).filter(c=>c.box&&body.x>=c.box.x&&body.x<c.box.x+c.box.width&&body.y>=c.box.y&&body.y<c.box.y+c.box.height);
      if(hits.length===1){const c=hits[0];trackedControl=c;control={label:c.label,tag:c.tag,role:c.role,region:c.region,href:c.href,nav_scope:c.nav_scope,group_key:c.group_key,inferred_nav_group:c.inferred_nav_group,panel_tab_group:c.panel_tab_group,panel_scope:c.panel_scope,nav_state_basis:c.nav_state_basis};}
      const element=trackedControl&&s.controls.get(trackedControl.id);
      if(element)await s.trace.begin(s.sequence,action,element,trackedControl!,before.page_observation);
      await s.page.mouse.click(body.x,body.y);
    }else if(action==='navigate'){const u=urlFor(body.url,s.origin);target=cleanUrl(u.href,s.origin);await s.page.goto(u.href,{waitUntil:'domcontentloaded',timeout:15000});}
    else if(action==='back')await s.page.goBack({waitUntil:'domcontentloaded',timeout:10000});
    else if(action==='scroll'){check(Number.isFinite(body.delta)&&Math.abs(body.delta)<=1800,400,'invalid scroll delta');await s.page.mouse.wheel(0,body.delta);}
    else if(action==='wait'){check(Number.isInteger(body.ms)&&body.ms>=0&&body.ms<=2000,400,'invalid wait');await new Promise(r=>setTimeout(r,body.ms));}
    await s.trace.disarm();
    if(action!=='snapshot')await s.page.waitForLoadState('networkidle',{timeout:1600}).catch(()=>undefined);
    if(['click','click_point','press','back','navigate','snapshot','wait'].includes(action)){
      // Explicit refresh and wait can recover an earlier unsettled observation.
      settled=await settleRenderedPage(s.page, before.page_observation);
    }
  }catch(e){await s.trace.disarm();error=e instanceof InputError?e.message:'browser action failed';}
  try{
    const state=await snapshot(s,settled);
    const event={sequence:s.sequence,action,target,from_view:before.view_id,to_view:state.view_id,from_url:before.url,to_url:state.url,
      from_revision:before.revision,to_revision:state.revision,from_page:before.page_observation,to_page:state.page_observation,control,status:error?'failed':s.blockedTotal>blockStart?'blocked_requests':'performed',
      error,latency_ms:Date.now()-started,assertion_result:'not_checked',automatic_discovery:automatic||automatedExplore,exploration_mode:coveragePlan?.kind};
    s.trace.finish(event.status,state.page_observation);
    state.interaction_trace=s.trace.report();
    note(s.events,event);
    if(!error&&settled&&before.page_observation?.page_key!==state.page_observation?.page_key){
      if(s.navigationEvents.length<300)s.navigationEvents.push(event);else s.navigationTruncated=true;
    }
    state.events=s.events.slice(-60);state.navigation_events=s.navigationEvents.slice();state.navigation_truncated=s.navigationTruncated;
    s.coverage.record(before,state,event,coveragePlan,['click','click_point'].includes(action)?trackedControl:undefined);
    state.coverage=s.coverage.report(state);
    const mismatch=coveragePlan?.expected&&coveragePlan.expected!==state.page_observation?.page_key;
    return {ok:!error,state,event,...(automatic||automatedExplore?{discovery:{status:error?'action_failed':mismatch?'revisit_mismatch':coveragePlan?.kind==='back'||coveragePlan?.kind==='replay'?'revisited':'observed',attempted:automatedExplore?state.coverage.automatic_steps:s.explored.size,complete:false,chosen:control,expected_page_key:coveragePlan?.expected}}:{})};
  }catch{await dispose(s);throw new InputError(502,'browser snapshot failed; session closed');}
  finally{s.busy=false;s.touched=Date.now();}
}
async function read(req:http.IncomingMessage):Promise<Json>{
  const chunks:Buffer[]=[];let n=0;
  for await(const chunk of req){const b=Buffer.isBuffer(chunk)?chunk:Buffer.from(chunk);n+=b.length;check(n<=64*1024,413,'request too large');chunks.push(b);}
  let data:unknown;try{data=JSON.parse(Buffer.concat(chunks).toString()||'{}');}catch{throw new InputError(400,'invalid JSON');}
  check(data&&typeof data==='object'&&!Array.isArray(data),400,'JSON object required');return data as Json;
}
function send(res:http.ServerResponse,status:number,body:unknown){res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify(body));}
export async function handleBrowserSession(req:http.IncomingMessage,res:http.ServerResponse,parts:string[],tokenConfigured:boolean){
  try{
    // A tokenless dev runner accepts this privileged surface only from loopback.
    check(tokenConfigured||['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress||''),401,'configure RUNNER_TOKEN for remote browser access');
    check(req.method==='POST',405,'POST required');const body=await read(req);
    if(parts.length===1){send(res,201,{ok:true,state:await open(body)});return;}
    if(parts.length===2&&parts[1]==='list'){
      const owner=ownerOf(body);send(res,200,{ok:true,sessions:[...sessions.values()].filter(s=>s.owner===owner&&!s.closed).map(s=>({
        session_id:s.id,url:s.latest.url,title:s.latest.title,revision:s.rev,allow_writes:s.allowWrites,last_active:new Date(s.touched).toISOString()
      }))});return;
    }
    check(parts.length===3,404,'unknown route');const s=requireSession(parts[1],ownerOf(body));
    if(parts[2]==='latest'){s.touched=Date.now();s.latest.external_api=s.external.report();send(res,200,{ok:true,state:s.latest});return;}
    if(parts[2]==='api-access'){
      check(!s.busy,409,'session busy');check(body.revision===s.rev,409,'stale revision');
      check(body.confirm===true,403,'explicit external API consent required');
      check(s.external.update(body.origin,body.decision),400,'unobserved or ineligible API origin / decision');
      s.touched=Date.now();s.latest.external_api=s.external.report();send(res,200,{ok:true,state:s.latest});return;
    }
    if(parts[2]==='action'){const result=await act(s,body);send(res,result.ok?200:422,result);return;}
    if(parts[2]==='close'){check(!s.busy,409,'session busy');await dispose(s);send(res,200,{ok:true});return;}
    throw new InputError(404,'unknown route');
  }catch(e){send(res,e instanceof InputError?e.status:502,{ok:false,error:e instanceof InputError?e.message:'browser session failed'});}
}
