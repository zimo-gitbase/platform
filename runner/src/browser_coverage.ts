/** Session-local, bounded exploration ledger. No inferred requirements or coverage percentages. */
type Json = Record<string, any>;
const MAX_PAGES=160, MAX_ENTRIES=2000, MAX_STEPS=300;
const unsafe=/\b(log[ -]?out|sign[ -]?out|delete|remove|destroy|reset|checkout|purchase|pay|download|export|submit|unsubscribe|revoke|disable|terminate|shutdown|execute)\b|退出|注销|删除|清空|重置|下载|导出|支付|购买|提交|执行|撤销/i;

export function navigationReason(state:Json,c:Json,origin:string):string {
  if(state.page_observation?.render_settled===false)return 'render_unsettled';
  if(c.disabled)return 'disabled';
  if(c.selected)return 'selected';
  if(!c.label)return 'unlabelled_control';
  let decoded=c.href;try{decoded=decodeURIComponent(c.href)}catch{return 'invalid_link'}
  if(unsafe.test(c.label+' '+decoded))return 'potential_side_effect';
  if(c.href&&!c.href.startsWith(origin+'/'))return 'outside_origin';
  if(state.page_observation?.dialog){
    if(!state.page_observation?.panel_key)return 'panel_requires_review';
    if(!c.panel_tab_group)return 'outside_panel_navigation';
  }else if(c.panel_scope)return 'outside_current_page';
  if(!c.auto_safe)return 'not_proven_navigation';
  if(!c.href&&!c.box)return 'offscreen';
  if(c.href||c.role==='tab'||c.panel_tab_group||c.inferred_nav_group)return 'safe_candidate';
  return 'not_proven_navigation';
}
const keyFor=(c:Json)=>JSON.stringify([c.element_key,c.label,c.href,c.role,c.panel_tab_group||c.inferred_nav_group||c.group_key]);
const pageKey=(s:Json)=>s.page_observation?.page_key||'';
const nameOf=(s:Json)=>s.page_observation?.panel_selection?.[0]?.label||s.page_observation?.dialog_label||s.page_observation?.nav_selection?.[0]?.label||s.primary_headings?.[0]||s.title||'未命名页面';
type Entry={key:string,label:string,tag:string,role:string,reason:string,first_revision:number,last_revision:number,attempts:number,outcome?:string,to_page_key?:string,sequence?:number,blocked_requests?:boolean,replay_failed?:boolean,first_transition?:{to_page_key:string,sequence:number,from_revision:number,to_revision:number,screenshot_sha256:string}};
type Node={key:string,label:string,url:string,first_revision:number,last_revision:number,visits:number,scan_truncated:boolean,render_unsettled:boolean,screenshot_sha256:string,entries:Map<string,Entry>};
type ReturnEdge={from:string,to:string,sequence:number,failed?:boolean};
type Plan={kind:'candidate'|'replay'|'back',target?:string,expected?:string,entry?:string,returnEdge?:ReturnEdge};
export class BrowserCoverage {
  private pages=new Map<string,Node>();
  private entries=0;
  private steps=0;
  private truncated=false;
  private history:ReturnEdge[]=[];
  constructor(private origin:string){}
  observe(state:Json){
    const key=pageKey(state);if(!key)return;
    let node=this.pages.get(key);
    if(!node){
      if(this.pages.size>=MAX_PAGES){this.truncated=true;return}
      node={key,label:nameOf(state),url:state.url,first_revision:state.revision,last_revision:state.revision,visits:0,scan_truncated:false,render_unsettled:false,screenshot_sha256:state.screenshot_sha256,entries:new Map()};
      this.pages.set(key,node);
    }
    node.visits++;node.last_revision=state.revision;node.label=nameOf(state);
    node.scan_truncated ||= !!state.control_scan_truncated;
    node.render_unsettled=state.page_observation?.render_settled===false;node.screenshot_sha256=state.screenshot_sha256;
    const counts=new Map<string,number>();
    for(const c of state.controls||[]){const key=keyFor(c);counts.set(key,(counts.get(key)||0)+1)}
    for(const c of state.controls||[]){
      const k=keyFor(c);let entry=node.entries.get(k);
      if(!entry){
        if(this.entries>=MAX_ENTRIES){this.truncated=true;continue}
        entry={key:k,label:c.label,tag:c.tag,role:c.role,reason:'',first_revision:state.revision,last_revision:state.revision,attempts:0};
        node.entries.set(k,entry);this.entries++;
      }
      entry.reason=(counts.get(k)||0)>1?'ambiguous_control_identity':navigationReason(state,c,this.origin);entry.last_revision=state.revision;
    }
  }
  record(before:Json,after:Json,event:Json,plan?:Plan,control?:Json) {
    const from=pageKey(before),to=pageKey(after),node=this.pages.get(from);
    const e=control&&node?.entries.get(keyFor(control));
    const transitioned=!!to&&from!==to&&after.page_observation?.render_settled!==false&&!event.error;
    if(plan)this.steps++;
    if(e){
      e.attempts++;e.sequence=event.sequence;e.blocked_requests=event.status==='blocked_requests';
      e.outcome=event.error?'action_failed':after.page_observation?.render_settled===false?'render_unsettled':transitioned?'observed_transition':e.blocked_requests?'blocked_requests':'no_page_transition';
      if(transitioned){e.to_page_key=to;e.first_transition??={to_page_key:to,sequence:event.sequence,from_revision:before.revision,to_revision:after.revision,screenshot_sha256:after.screenshot_sha256};}else delete e.to_page_key;
      if(plan?.kind==='replay'&&(!transitioned||to!==plan.expected))e.replay_failed=true;
    }
    // Only browser history from a real successful URL-changing interaction is eligible.
    // Same-URL state changes or arbitrary manual history changes invalidate this return path.
    if(event.action==='back'){
      const edge=this.history[this.history.length-1];
      if(edge&&from===edge.to&&to===edge.from&&transitioned)this.history.pop();
      else if(edge){edge.failed=true;this.history=[];}
    }else if(transitioned&&before.url!==after.url&&['click','click_point','navigate'].includes(event.action)){
      this.history.push({from,to,sequence:event.sequence});
      if(this.history.length>MAX_STEPS){this.history.shift();this.truncated=true;}
    }else if(transitioned&&from!==to&&before.url===after.url){/* Same-URL views have no proved history edge. */}
    if(plan?.kind==='back'&&(!transitioned||to!==plan.expected))this.history=[];
  }
  private available(state:Json){
    const controls:Json[]=state.controls||[];
    const counts=new Map<string,number>();
    for(const c of controls){const key=keyFor(c);counts.set(key,(counts.get(key)||0)+1)}
    return controls.filter(c=>counts.get(keyFor(c))===1&&navigationReason(state,c,this.origin)==='safe_candidate');
  }
  private pending(node:Node){
    return [...node.entries.values()].some(e=>e.reason==='safe_candidate'&&!e.attempts&&e.last_revision===node.last_revision);
  }
  private routes(node:Node){
    return [...node.entries.values()].filter(e=>e.outcome==='observed_transition'&&!e.replay_failed&&e.reason==='safe_candidate'&&e.to_page_key&&e.last_revision===node.last_revision);
  }
  plan(state:Json):{plan?:Plan,status:string}{
    if(this.steps>=MAX_STEPS||this.truncated||state.navigation_truncated)return {status:'coverage_budget_reached'};
    if(state.page_observation?.render_settled===false)return {status:'render_unsettled'};
    const current=pageKey(state),node=this.pages.get(current);
    if(!node)return {status:'coverage_budget_reached'};
    const eligible=this.available(state);
    // Each source/control is explored only once. Other source pages may expose distinct edges.
    const fresh=eligible.find((c:Json)=>{const e=node.entries.get(keyFor(c));return e&&!e.attempts;});
    if(fresh)return {status:'candidate',plan:{kind:'candidate',target:fresh.id}};
    // Follow only an actual, previously observed safe transition; match the current element
    // anew. The actual resulting page must equal the expected page, otherwise record failure.
    const seen=new Set([current]),queue:{key:string,first:Plan}[]=[];
    for(const edge of this.routes(node)){
      const live=eligible.filter((c:Json)=>keyFor(c)===edge.key);
      if(live.length!==1||seen.has(edge.to_page_key!))continue;
      seen.add(edge.to_page_key!);queue.push({key:edge.to_page_key!,first:{kind:'replay',target:live[0].id,expected:edge.to_page_key,entry:edge.key}});
    }
    const back=this.history[this.history.length-1];
    if(back&&!back.failed&&back.to===current&&!seen.has(back.from)){
      seen.add(back.from);queue.push({key:back.from,first:{kind:'back',expected:back.from,returnEdge:back}});
    }
    // Walk deeper history only while it forms a contiguous, observed URL chain.
    const backLinks=new Map<string,string>();
    if(back&&back.to===current){
      let cursor=current;
      for(const edge of [...this.history].reverse()){
        if(edge.failed||edge.to!==cursor)break;
        backLinks.set(edge.to,edge.from);cursor=edge.from;
      }
    }
    while(queue.length){
      const {key,first}=queue.shift()!;const next=this.pages.get(key);if(!next)continue;
      if(this.pending(next))return {status:'revisit',plan:first};
      const previous=backLinks.get(key);
      if(previous&&!seen.has(previous)){seen.add(previous);queue.push({key:previous,first})}
      for(const edge of this.routes(next)){
        const to=edge.to_page_key!;if(!seen.has(to)){seen.add(to);queue.push({key:to,first})}
      }
    }
    return {status:state.page_observation?.dialog&&!state.page_observation?.panel_key?'panel_requires_review':'observed_frontier_exhausted'};
  }
  report(state:Json){
    const current=pageKey(state),pages=[];let pending=0,review=0,observed=0,blocked=0,missing=0;
    const entries:{page_key:string,[key:string]:any}[]=[];
    for(const node of this.pages.values()){
      let p=0,r=0,o=0,b=0,m=0;
      for(const e of node.entries.values()){
        let status:string;
        if(e.replay_failed)status='replay_mismatch';
        else if(e.outcome==='observed_transition')status='observed_transition';
        else if(e.outcome)status=e.outcome;
        else if(e.last_revision!==node.last_revision)status='not_present_in_latest_observation';
        else if(e.reason==='safe_candidate')status='unexplored_safe';
        else if(e.reason==='selected')status='selected';
        else status='review_required';
        if(status==='unexplored_safe')p++;
        else if(status==='observed_transition')o++;
        else if(status==='not_present_in_latest_observation')m++;
        else if(status!=='selected')r++;
        if(e.blocked_requests)b++;
        // Structural key stays internal; report bounded labels and actual evidence references.
        const {key:_,...details}=e;
        entries.push({page_key:node.key,...details,status});
      }
      pages.push({page_key:node.key,label:node.label,url:node.url,first_revision:node.first_revision,last_revision:node.last_revision,visits:node.visits,scan_truncated:node.scan_truncated,render_unsettled:node.render_unsettled,screenshot_sha256:node.screenshot_sha256,unexplored_safe:p,review_required:r,observed_transitions:o,blocked:b,not_present:m});
      pending+=p;review+=r;observed+=o;blocked+=b;missing+=m;
    }
    return {scope:'session_observed_controls_only',source_snapshot:state.source_snapshot,complete:false,current_page_key:current,automatic_steps:this.steps,step_limit:MAX_STEPS,truncated:this.truncated||!!state.navigation_truncated||pages.some(p=>p.scan_truncated),observed_pages:pages.length,observed_transitions:observed,unexplored_safe:pending,review_required:review,blocked,not_present:missing,pages,entries};
  }
}
