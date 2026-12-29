/**
 * Chromium observations. A request belongs to an action only if Chromium's
 * initiator stack contains our frame executing under the trusted DOM event on
 * the exact element selected by Playwright. No time, URL or label matching.
 */
import { apiPath } from './external_api';
import { createHash, randomBytes } from 'node:crypto';
import type { CDPSession, ElementHandle, Page } from '@playwright/test';

type Row = Record<string, any>;
type Script = {path:string; sha256:string; start_line:number; start_column:number; end_line:number; end_column:number};
type Step = {sequence:number; action:string; handlers:Row[]; requests:Row[]; gaps:string[]; control:Row; before:Row; after?:Row; status?:string};
const MAX_ACTIONS = 300;
const MAX_REQUESTS = 600;
const MAX_HANDLERS = 24;
const MAX_SHAPE_BYTES = 128 * 1024;
const eventTypes:Record<string,string[]> = {
  click:['click'], click_point:['click'], fill:['input'], press:['keydown','click'],
};
const names = (keys:Iterable<string>) => [...new Set(keys)].filter(k =>
  /^[a-zA-Z_][\w.-]{0,55}$/.test(k) && !/secret|password|token|cookie|auth|key|session|credential/i.test(k)).slice(0,32);
const safePath = (url:URL) => url.pathname.split('/').map(s =>
  s.length>64 || /@|%40|[a-z0-9_-]{32,}/i.test(s) ? '[redacted]' : s).join('/').slice(0,400);
const summary = (page:Row) => ({
  revision:page.revision, page_key:page.page_key, panel_key:page.panel_key,
  render_settled:page.render_settled, content_signature:page.content_signature,
  panel_content_signature:page.panel_content_signature, screenshot_sha256:page.screenshot_sha256,
});

// Serialized into the main world *before* application code. No request header,
// body, URL or callback is changed. Untrusted dispatchEvent(), timer callbacks
// and requests from a different target do not acquire a marker.
function install(key:string) {
  if (window!==window.top) return;
  const nativeEvent = Object.getOwnPropertyDescriptor(Window.prototype,'event')?.get;
  const path = Event.prototype.composedPath;
  let element:Element|null = null;
  let expected:string[] = [];
  let sequence = 0;
  function match() {
    const event:Event|undefined = nativeEvent ? nativeEvent.call(window) : window.event;
    if (!event?.isTrusted || !element || !expected.includes(event.type)) return '';
    return path.call(event).includes(element) ? 'step_'+sequence+'_'+event.type : '';
  }
  Object.defineProperty(window,key,{value:Object.freeze({
    arm(target:Element|null,seq:number,types:string[]){element=target;sequence=seq;expected=types;},
    match,
  })});
  const wrap = (original:Function) => function(this:unknown,...args:unknown[]) {
    const marker=match();
    if (!marker) return Reflect.apply(original,this,args);
    // A computed function name lets CDP identify this *particular* initiator,
    // including concurrent requests for the same resource.
    return {[marker]:()=>Reflect.apply(original,this,args)}[marker]();
  };
  window.fetch = wrap(window.fetch) as typeof window.fetch;
  XMLHttpRequest.prototype.send = wrap(XMLHttpRequest.prototype.send);
}

function issue(step:Step,reason:string) {
  if (!step.gaps.includes(reason)) step.gaps.push(reason);
}

export class InteractionTrace {
  private readonly key='__interaction_'+randomBytes(16).toString('hex');
  private readonly scripts=new Map<string,Script>();
  private readonly observers=new Set<string>();
  private readonly requests=new Map<string,{row:Row; bytes:number}>();
  private readonly actions:Step[]=[];
  private active?:Step;
  private cdp?:CDPSession;
  private enabled=false;
  private unlinked=0;
  private skipped=0;
  private requestCount=0;
  constructor(private readonly page:Page,private readonly origin:string,private readonly externalApproved:(origin:string)=>boolean=()=>false) {}

  async start() {
    try {
      const cdp=this.cdp=await this.page.context().newCDPSession(this.page);
      const code='('+install.toString()+')('+JSON.stringify(this.key)+')';
      const digest=createHash('sha256').update(code).digest('hex');
      cdp.on('Debugger.scriptParsed',s=>{
        if (s.hash===digest) { this.observers.add(s.scriptId);return; }
        if (!s.url || s.hasSourceURL || this.scripts.size>=4000) return;
        try {
          const u=new URL(s.url);
          if (u.origin===this.origin) this.scripts.set(s.scriptId,{
            path:safePath(u),sha256:s.hash,start_line:s.startLine+1,start_column:s.startColumn+1,
            end_line:s.endLine+1,end_column:s.endColumn+1,
          });
        } catch { /* anonymous script */ }
      });
      cdp.on('Debugger.paused',event=>void this.paused(event));
      cdp.on('Network.requestWillBeSent',event=>this.request(event));
      cdp.on('Network.responseReceived',({requestId,response})=>{
        const entry=this.requests.get(requestId);
        if (!entry) return;
        entry.row.status=response.status;
        entry.row.mime_type=response.mimeType.split(';')[0].slice(0,80);
        entry.row.outcome='headers_received';
      });
      cdp.on('Network.dataReceived',({requestId,dataLength})=>{
        const entry=this.requests.get(requestId);
        if (entry) entry.bytes+=dataLength;
      });
      cdp.on('Network.loadingFinished',({requestId})=>void this.finished(requestId));
      cdp.on('Network.loadingFailed',({requestId})=>{
        const entry=this.requests.get(requestId);
        if (entry) entry.row.outcome='failed_or_blocked';
        this.requests.delete(requestId);
      });
      await cdp.send('Page.enable');
      await cdp.send('Debugger.enable');
      await cdp.send('Network.enable');
      await cdp.send('Page.addScriptToEvaluateOnNewDocument',{source:code});
      this.enabled=true;
    } catch { await this.cdp?.detach().catch(()=>undefined); }
  }

  private frame(id:string, line:number, column:number, symbol:string) {
    const script=this.scripts.get(id);
    if (!script) return;
    return {...script,line:line+1,column:column+1,
      symbol:/^[\p{L}\w.$<> -]{1,100}$/u.test(symbol)?symbol:'(anonymous)'};
  }

  private async paused(event:Row) {
    // Resume all pauses (including debugger statements in the target).
    const cdp=this.cdp!, step=this.active;
    try {
      if (!step || event.reason!=='EventListener') return;
      const top=event.callFrames[0];
      const loc=top?.location;
      if (!loc) return;
      const frame=this.frame(loc.scriptId,loc.lineNumber,loc.columnNumber,top.functionName);
      if (!frame) return;
      if (step.handlers.length>=MAX_HANDLERS) {issue(step,'handler_budget');return;}
      const result=await cdp.send('Debugger.evaluateOnCallFrame',{
        callFrameId:top.callFrameId,expression:'window['+JSON.stringify(this.key)+']?.match()',returnByValue:true,silent:true,
      });
      const type=String(event.data?.eventName||'').replace(/^listener:/,'');
      if (result.result.value==='step_'+step.sequence+'_'+type)
        step.handlers.push({...frame,event:type,basis:'trusted_event_listener'});
    } catch { if (step) issue(step,'handler_unavailable'); }
    finally { await cdp.send('Debugger.resume').catch(()=>undefined); }
  }

  private request(event:Row) {
    const {requestId,redirectResponse,request,type}=event;
    if (redirectResponse) {
      const prev=this.requests.get(requestId);
      if (prev) {
        prev.row.outcome='redirect_not_traced'; prev.row.status=redirectResponse.status;
        this.requests.delete(requestId);
      }
      return; // CDP reuses ids along a redirect chain.
    }
    if (!['XHR','Fetch'].includes(type)) return;
    let u:URL;
    try {u=new URL(request.url);} catch {return;}
    const external=u.origin!==this.origin;
    if (external&&!this.externalApproved(u.origin)) return;
    const frames:Row[]=event.initiator?.stack?.callFrames||[];
    const marker=frames.find(f=>this.observers.has(f.scriptId)&&/^step_\d+_\w+$/.test(f.functionName));
    const step=this.active;
    if (!step || !marker || !eventTypes[step.action].some(t=>marker.functionName==='step_'+step.sequence+'_'+t)) {
      this.unlinked++; return;
    }
    if (this.requestCount>=MAX_REQUESTS) {issue(step,'request_budget');this.skipped++;return;}
    this.requestCount++;
    const stack:Row[]=[];
    for (const f of frames) {
      if (this.observers.has(f.scriptId)) continue;
      const frame=this.frame(f.scriptId,f.lineNumber,f.columnNumber,f.functionName);
      if (frame) stack.push(frame);
      else issue(step,'stack_frame_unavailable');
    }
    if (stack.length>16) issue(step,'stack_truncated');
    const row:Row={request_id:requestId,basis:'trusted_event_initiator',event:marker.functionName.split('_')[2],
      method:request.method,path:external?apiPath(u):safePath(u),origin:u.origin,network_scope:external?'approved_external_api':'same_origin',query_keys:names(u.searchParams.keys()),
      transport:type,stack:stack.slice(0,16),outcome:'pending'};
    row.query_keys_complete=row.query_keys.length===new Set(u.searchParams.keys()).size;
    step.requests.push(row);
    this.requests.set(requestId,{row,bytes:0});
  }

  private async finished(requestId:string) {
    const entry=this.requests.get(requestId);
    if (!entry) return;
    this.requests.delete(requestId);
    const {row,bytes}=entry;
    if (!row.status) { row.outcome='response_unavailable';return; }
    row.outcome='received';
    // Never persist bodies, headers or parameter values. Inspect only small
    // same-origin JSON objects. Keys on dynamic maps and secrets are filtered.
    if (!/[/+]json$/i.test(row.mime_type)) return;
    if (!bytes || bytes>MAX_SHAPE_BYTES) { row.shape_unavailable=true;return; }
    try {
      const data=await this.cdp!.send('Network.getResponseBody',{requestId});
      if (data.base64Encoded || data.body.length>MAX_SHAPE_BYTES) { row.shape_unavailable=true;return; }
      const value=JSON.parse(data.body);
      row.response_kind=Array.isArray(value)?'array':value===null?'null':typeof value;
      if (row.response_kind==='object') {
        const keys=Object.keys(value);
        row.response_keys=names(keys);
        row.response_keys_complete=row.response_keys.length===keys.length;
      }
    } catch { row.shape_unavailable=true; }
  }

  async begin(sequence:number, action:string, target:ElementHandle, control:Row, before:Row) {
    if (this.actions.length>=MAX_ACTIONS) {this.skipped++;return;}
    const step:Step={sequence,action,control:{label:control.label,tag:control.tag,role:control.role,
      element_key:control.element_key,nav_scope:control.nav_scope},before:summary(before),handlers:[],requests:[],gaps:[]};
    this.actions.push(step);
    this.active=step;
    if (!this.enabled) {issue(step,'trace_unavailable');return;}
    try {
      const types=eventTypes[action];
      const info=await target.evaluate((el,args)=>{
        const probe=(window as any)[args.key];
        if (!probe) return null;
        probe.arm(el,args.sequence,args.types);
        const id=(el as Element).getAttribute('id')||'';
        return {dom_id:/^[a-zA-Z][\w-]{0,54}$/.test(id)?id:''};
      },{key:this.key,sequence,types});
      if (!info) {issue(step,'observer_unavailable');return;}
      Object.assign(step.control,info);
      await Promise.all(types.map(eventName=>this.cdp!.send('DOMDebugger.setEventListenerBreakpoint',{eventName,targetName:'*'})));
    } catch { issue(step,'listener_instrumentation_unavailable'); }
  }

  async disarm() {
    const step=this.active;
    if (!this.enabled || !step) return;
    await Promise.all(eventTypes[step.action].map(eventName=>
      this.cdp!.send('DOMDebugger.removeEventListenerBreakpoint',{eventName,targetName:'*'}).catch(()=>issue(step,'listener_unavailable'))));
    await this.page.evaluate(key=>(window as any)[key]?.arm(null,0,[]),this.key).catch(()=>undefined);
  }

  finish(status:string,after:Row) {
    if (!this.active) return;
    this.active.after=summary(after);
    this.active.status=status;
    this.active=undefined;
  }

  report() {
    return {capture:this.enabled?'chromium':'unavailable',actions:this.actions.slice(),unlinked_requests:this.unlinked,
      omitted:this.skipped,scope:'same_origin_or_approved_external_trusted_event_fetch_xhr'};
  }
}
