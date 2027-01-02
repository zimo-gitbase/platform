<template>
  <el-dialog v-model="visible" title="被测产品 · 真实浏览器"
    class="bw-dialog" width="min(1160px, calc(100% - 48px))" align-center append-to-body
    :close-on-click-modal="false" destroy-on-close data-testid="browser-workspace-dialog">
    <div class="bw-content">
    <details class="bw-source" open>
      <summary>从源码启动被测项目</summary>
      <div class="bw-top">
        <el-select v-model="sourceType" class="bw-source-type" :disabled="sourceFormBusy"><el-option value="local" label="本地目录"/><el-option value="github" label="GitHub 仓库"/></el-select>
        <el-button v-if="sourceType==='local'&&!manualSource" class="bw-folder-input" data-testid="source-preview-address"
          :title="localAddress||'点击选择本机项目目录'" :disabled="sourceFormBusy" :loading="sourcePickBusy" @click="pickLocalDirectory">
          <span class="bw-folder-path">{{localAddress||'点击选择本机项目目录（必填）'}}</span><span class="bw-folder-action">选择文件夹</span>
        </el-button>
        <el-input v-else v-model="sourceAddress" :placeholder="sourceType==='local'?'服务端已授权的源码目录（必填）':'GitHub 仓库 URL（必填）'" :disabled="sourceFormBusy" data-testid="source-preview-address"/>
        <el-input v-model="sourceSubpath" placeholder="前端子目录（可选）" :disabled="sourceFormBusy" class="bw-source-subpath"/>
        <el-input v-if="sourceType==='github'" v-model="sourceBranch" placeholder="分支（可选）" :disabled="sourceFormBusy" class="bw-source-branch"/>
        <el-select v-if="sourceType==='local'&&!manualSource" v-model="localLaunchMode" class="bw-source-type" :disabled="sourceFormBusy" data-testid="source-launch-mode">
          <el-option value="local_runtime" label="本机真实运行"/><el-option value="static" label="静态预览"/>
        </el-select>
        <el-checkbox v-if="!isLocalRuntimeMode" v-model="allowBuild" :disabled="sourceFormBusy">授权隔离 Docker 构建</el-checkbox>
        <el-button :loading="sourceBusy" :disabled="sourceFormBusy||!!sourceInputError||!!runtimeId" type="primary" data-testid="source-preview-launch" @click="launchSource">启动并打开</el-button>
        <el-button v-if="runtimeId" :disabled="sourceStopping||busy" :loading="sourceStopping" @click="stopSource" data-testid="source-preview-stop">{{runtimeStage?'停止被测项目':'停止源码预览'}}</el-button>
        <el-button v-if="runtimeStage==='ready'&&runtimeUrl&&!state" :disabled="sourceFormBusy" @click="reopenRuntime">接入运行中的项目</el-button>
      </div>
      <p v-if="sourceType==='local'&&pickerFallback" class="bw-form-hint">
        <el-button link :disabled="sourceFormBusy" @click="toggleManualSource">{{manualSource?'改用本机文件夹选择器':'改用已授权的服务端路径'}}</el-button>
      </p>
      <p v-if="sourceInputError" class="bw-form-hint" data-testid="source-preview-hint">{{sourceInputError}}</p>
      <p v-if="runtimeStage" class="bw-form-hint" data-testid="source-runtime-status">{{runtimeAdapter||'本机运行'}} · {{runtimeStages[runtimeStage]||runtimeStage}}<span v-if="runtimeStage==='ready'&&runtimeUrl"> · {{runtimeUrl}}</span></p>
      <small v-if="isLocalRuntimeMode">选择目录后自动识别 Wrangler Pages 或 Vite，直接复用本机 Node/npm 和已有项目依赖，仅缺失时补装；无需 Docker 或复制项目。</small>
      <small v-else>静态项目可直接运行；未构建 npm 项目需要服务端启用隔离 Docker 构建。静态预览不等同完整后端运行。</small>
    </details>
    <div class="bw-top">
      <el-input v-model="url" placeholder="输入已经启动的被测产品 URL（必填）" :disabled="sourceFormBusy" data-testid="browser-url" @keyup.enter="open()" />
      <el-button type="primary" :loading="busy" :disabled="sourceFormBusy||!!urlInputError" data-testid="browser-open" @click="open()">打开浏览器</el-button>
      <el-select v-model="selected" placeholder="接入 Master / CLI 的会话" :disabled="sourceFormBusy||(!sessions.length&&!selected)" clearable data-testid="browser-session-select" @change="attach">
        <el-option v-for="item in sessions" :key="item.session_id" :value="item.session_id" :label="(item.title || item.url)+' · '+item.session_id.slice(0,8)" />
      </el-select>
      <el-button :disabled="sourceFormBusy" @click="refreshSessions">刷新会话</el-button>
    </div>
    <p v-if="urlInputError" class="bw-form-hint" data-testid="browser-url-hint">{{urlInputError}}；已有会话可直接从右侧选择。</p>
    <el-checkbox v-model="allowWrites" :disabled="sourceFormBusy" class="bw-write-check">仅在已授权的隔离测试环境中允许写请求（默认只读）。</el-checkbox>
    <p class="bw-note">此面板显示 Runner 中同一持久 Chromium 的实际截图。Master、CLI 与面板按会话 ID 共用浏览器；收起面板不会关闭会话。只读模式拦截写请求，不将点击或 HTTP 状态当成业务验收通过。</p>
    <el-alert v-if="error" :title="error" type="warning" :closable="false" />
    <template v-if="state">
      <div class="bw-bar">
        <el-tag :type="state.allow_writes?'warning':'success'">{{state.allow_writes?'允许写请求':'只读网络'}}</el-tag>
        <span data-testid="browser-session-id">{{state.session_id}}</span>
        <span>快照 {{state.revision}} · {{state.url}}</span>
        <el-tag v-for="nav in (state.page_observation?.nav_selection||[])" :key="nav.group_key" type="info">导航状态（布局推断）：{{nav.label}}</el-tag>
        <el-tag v-if="state.page_observation?.dialog" type="warning">面板/弹层：{{state.page_observation?.dialog_label||'未命名'}}{{state.page_observation?.panel_key?'（可探索页内导航）':'（待确认）'}}</el-tag>
        <el-tag v-for="nav in (state.page_observation?.panel_selection||[])" :key="nav.group_key" type="info">面板子视图：{{nav.label}}</el-tag>
        <el-button :disabled="busy" size="small" @click="action('back')">后退</el-button>
        <el-button :disabled="busy" size="small" data-testid="browser-refresh" @click="action('snapshot')">重新截图</el-button>
        <el-button :disabled="busy" size="small" @click="action('scroll',{delta:-550})">向上</el-button>
        <el-button :disabled="busy" size="small" @click="action('scroll',{delta:550})">向下</el-button>
        <el-button :disabled="busy||state.allow_writes||(state.page_observation?.dialog&&!state.page_observation?.panel_key)" size="small" data-testid="browser-discover" @click="action('discover')">探索下一页面</el-button>
        <el-button :disabled="busy||state.allow_writes" size="small" data-testid="browser-explore" @click="action('explore')">探索并回访</el-button>
        <el-button v-if="!runningExplore" :disabled="busy||state.allow_writes" size="small" type="primary" plain data-testid="browser-explore-run" @click="exploreBatch">连续探索（最多12步）</el-button>
        <el-button v-else size="small" type="warning" plain @click="stopExplore=true">停止下一步</el-button>
        <small v-if="discoveryNote">{{discoveryNote}}</small>
        <el-button :disabled="busy" size="small" @click="recognize">视觉识别</el-button>
        <el-button :disabled="busy" size="small" @click="visionProbe">视觉能力自检</el-button>
        <el-button :disabled="busy||state.allow_writes" size="small" @click="visionNext">视觉探索一步</el-button>
        <el-button :disabled="busy" size="small" data-testid="browser-module-preview" @click="previewModules">捕获页面模块</el-button>
        <el-button :disabled="busy" size="small" type="danger" plain data-testid="browser-close" @click="close">关闭会话</el-button>
      </div>
      <div class="bw-grid">
        <div class="bw-screen">
          <img v-if="validImage" :src="state.screenshot" :alt="'真实浏览器快照 '+state.revision" data-testid="browser-screen"
            :class="{disabled:busy}" @click="clickScreen" draggable="false" />
          <div v-else>无可用的真实页面截图</div>
          <p>点击截图进行坐标操作；元素点击会使用该真实快照的唯一标识。</p>
        </div>
        <aside class="bw-side">
          <h3>页面观察</h3>
          <div data-testid="browser-headings">{{state.headings?.join(' / ') || state.title}}</div>
          <div v-if="state.breadcrumbs?.length">{{state.breadcrumbs.join(' / ')}}</div>
          <details v-if="state.coverage" class="bw-coverage" open data-testid="browser-coverage">
            <summary>探索账本（不代表完整产品覆盖）</summary>
            <p>观察到 {{state.coverage.observed_pages}} 个页面状态 · {{state.coverage.observed_transitions}} 个已观测导航入口 · {{state.coverage.unexplored_safe}} 个待探索入口 · {{state.coverage.review_required}} 个待复核控件</p>
            <p v-if="state.coverage.truncated">存在扫描或预算截断；不能判断全站已覆盖。</p>
            <small>仅记录本会话实际观察；拦截、未呈现、非导航或需业务数据的控件都不视为已验证。</small>
            <el-select v-model="coveragePage" placeholder="当前页面状态" clearable size="small" style="width:100%;margin-top:8px">
              <el-option v-for="p in state.coverage.pages" :key="p.page_key" :value="p.page_key" :label="p.label+' · 待探索 '+p.unexplored_safe+' · 待复核 '+p.review_required"/>
            </el-select>
            <div class="bw-controls">
              <div v-for="(entry,i) in coverageRows" :key="i" class="bw-event">{{entry.label||entry.tag}} · {{coverageStatus[entry.status]||entry.status}}<br/><small>{{coverageReason[entry.reason]||entry.reason}} · 快照 {{entry.last_revision}}{{entry.sequence?' · 动作 '+entry.sequence:''}}{{entry.blocked_requests?' · 有请求被拦截':''}}</small></div>
            </div>
          </details>
          <details v-if="state.external_api" class="bw-coverage" open data-testid="browser-external-api">
            <summary>外部 API 连接 · {{state.external_api.candidates.length}} 个已观察来源</summary>
            <small>只有当前浏览器实际尝试的 HTTPS API 可授权。授权只对本会话有效：GET / HEAD / OPTIONS；写请求、重定向、外部导航、下载与媒体仍禁止。授权后重新访问页面或操作以采集响应。</small>
            <div v-for="c in state.external_api.candidates" :key="c.origin" class="bw-event">
              <b>{{c.origin}}</b><br/><small>读请求 {{c.read_attempts}} · 写请求 {{c.write_attempts}}（始终拦截）</small>
              <el-button :disabled="busy" size="small" :type="c.approved?'warning':'primary'" :data-testid="c.approved?'api-revoke':'api-approve'" @click="setApiAccess(c)">{{c.approved?'撤销授权':'授权只读 API'}}</el-button>
            </div>
            <div v-if="!state.external_api.candidates.length">尚未观察到可授权的跨域 API。</div>
            <h4>上游真实响应（会话级，非业务验收）</h4>
            <div class="bw-controls">
              <div v-for="(r,i) in [...state.external_api.observations].reverse()" :key="i" class="bw-event">
                {{r.method}} {{r.origin}}{{r.path}} · {{r.status||'无状态码'}} · {{r.outcome}}
              </div>
            </div>
          </details>
          <details v-if="state.interaction_trace" class="bw-coverage" data-testid="browser-interactions">
            <summary>操作与请求证据 · {{state.interaction_trace.actions.length}} 次控件操作</summary>
            <p v-if="state.interaction_trace.capture!=='chromium'">无法采集事件调用栈，关联待确认。</p>
            <small>仅关联同源或已授权外部 API、同一可信事件内发起的 Fetch 或 XHR。未关联 {{state.interaction_trace.unlinked_requests}} 次，超出记录预算 {{state.interaction_trace.omitted}} 次。</small>
            <div class="bw-controls">
              <div v-for="a in [...state.interaction_trace.actions].reverse()" :key="a.sequence" class="bw-event">
                <b>#{{a.sequence}} {{a.control.label||a.control.tag}}</b> · 快照 {{a.before.revision}} → {{a.after?.revision}}
                <div v-for="(h,i) in a.handlers" :key="i">{{h.event}} · {{h.symbol}} · {{h.path}}:{{h.line}}:{{h.column}}</div>
                <small v-if="!a.handlers.length">未定位事件处理函数</small>
                <div v-for="r in a.requests" :key="r.request_id">
                  {{r.method}} {{r.network_scope==='approved_external_api'?r.origin:''}}{{r.path}} · {{r.status||'无状态码'}} · {{outcome[r.outcome]||r.outcome}}
                  <br/><small>请求 {{r.request_id}} · {{r.stack.map((f:any)=>f.symbol).reverse().join(' → ')||'调用栈缺失'}}</small>
                </div>
                <div v-if="!a.requests.length">无可关联请求</div>
                <small v-if="a.gaps.length">采集缺口 · {{a.gaps.join('、')}}</small>
              </div>
            </div>
          </details>
          <SourceTrace :project-id="projectId" :session-id="state.session_id" :revision="state.revision"
            :source-id="state.source_snapshot?.source_id" :disabled="busy" @saved="emit('modules-changed')" />
          <h4>可操作元素</h4>
          <div class="bw-controls">
            <div v-for="c in state.controls" :key="c.id" class="bw-row">
              <span>{{ c.id }} · {{ c.label || c.tag }} <small>{{c.region}}</small></span>
              <template v-if="c.tag==='input'||c.tag==='textarea'">
                <el-input v-model="values[c.id]" :type="c.type==='password'?'password':'text'" size="small" placeholder="输入测试值" @keyup.enter="fill(c.id)" />
                <el-button :disabled="busy||c.disabled" size="small" @click="fill(c.id)">输入</el-button>
              </template>
              <el-button :disabled="busy||c.disabled" size="small" :data-testid="'browser-control-'+c.id" @click="action('click',{target:c.id})">点击</el-button>
            </div>
          </div>
          <h4>最近动作（非验收结果）</h4>
          <div v-for="e in [...(state.events||[])].reverse().slice(0,8)" :key="e.sequence" class="bw-event">
            {{e.sequence}} · {{e.action}} {{e.target}} · {{e.status}}<br/>{{e.to_url}}
          </div>
          <p>本次拦截记录：{{state.blocked?.length || 0}}（最近记录）</p>
          <div v-if="modulePreview" class="bw-vision">
            <b>页面模块候选（按实际导航）</b>
            <div v-for="m in modulePreview.candidates" :key="m.stable_key">{{m.name}} · {{m.kind==='pending'?'待确认':'页面'}}<small v-if="m.parent_key"> · 上级 {{modulePreview.candidates.find((x:any)=>x.stable_key===m.parent_key)?.name||'待确认'}}</small></div>
            <el-button type="primary" :disabled="busy" data-testid="browser-module-save" @click="saveModules">保存到共享模块目录</el-button>
          </div>
          <div v-if="vision" class="bw-vision"><b>视觉观察（待核实）</b><p>{{vision}}</p></div>
        </aside>
      </div>
    </template>
    </div>
    <template #footer>
      <el-button data-testid="browser-workspace-dismiss" @click="visible=false">收起浏览器</el-button>
    </template>
  </el-dialog>
</template>
<script setup lang="ts">
import {computed,onBeforeUnmount,reactive,ref,watch} from 'vue'
import {ElMessageBox} from 'element-plus'
import {api} from '../api'
import SourceTrace from './SourceTrace.vue'
const props=defineProps<{modelValue:boolean;projectId:number}>()
const emit=defineEmits<{(e:'update:modelValue',value:boolean):void;(e:'modules-changed'):void}>()
const visible=computed({get:()=>props.modelValue,set:v=>emit('update:modelValue',v)})
const url=ref(''), selected=ref(''), sessions=ref<any[]>([]),state=ref<any>(null),busy=ref(false),error=ref(''),allowWrites=ref(false),vision=ref('')
const values=reactive<Record<string,string>>({})
const modulePreview=ref<any>(null),discoveryNote=ref('')
const coveragePage=ref(''),runningExplore=ref(false),stopExplore=ref(false)
const coverageRows=computed(()=>{const c=state.value?.coverage;return (c?.entries||[]).filter((e:any)=>e.page_key===(coveragePage.value||c.current_page_key))})
const outcome:Record<string,string>={pending:'等待响应',headers_received:'已收到响应头',received:'已收到响应',failed_or_blocked:'失败或被拦截',redirect_not_traced:'重定向后未跟踪',response_unavailable:'无法读取响应'}
const coverageStatus:Record<string,string>={observed_transition:'实际发生页面变化',unexplored_safe:'安全导航待探索',selected:'当前选中',review_required:'待复核',not_present_in_latest_observation:'最新快照未呈现',action_failed:'动作失败',blocked_requests:'有请求被拦截',no_page_transition:'未观察到页面变化',render_unsettled:'渲染未稳定',replay_mismatch:'回访结果不一致'}
const coverageReason:Record<string,string>={safe_candidate:'有导航依据',not_proven_navigation:'缺少安全导航依据',potential_side_effect:'可能有副作用',outside_origin:'非授权同源',disabled:'禁用',selected:'当前选中',unlabelled_control:'无可识别名称',offscreen:'视口外',outside_current_page:'不在当前页面',outside_panel_navigation:'不在面板导航组',panel_requires_review:'面板需确认',render_unsettled:'渲染未稳定',invalid_link:'无效链接',ambiguous_control_identity:'控件身份有歧义'}
const discoveryStatus:Record<string,string>={observed:'已观察一次实际交互（非全站覆盖）',revisited:'已沿已观察路径回访页面',revisit_mismatch:'回访结果与原观察不一致，需复核',render_unsettled:'页面尚未稳定，请等待并重新截图。',budget_reached:'本会话达到探索预算，未证实完整覆盖。',coverage_budget_reached:'覆盖账本达到预算或扫描上限，需进一步复核。',panel_requires_review:'面板无可安全探索的导航组，需人工或视觉确认。',observed_frontier_exhausted:'已无可自动到达的待探索入口；检查账本中的未探索与待复核项目。',no_safe_candidate_on_current_page:'当前页无未探索的安全链接；仍需检查其他页面和交互。',action_failed:'实际动作失败，需复核。'}

const sourceType=ref<'local'|'github'>('local'),sourceSubpath=ref(''),sourceBranch=ref(''),allowBuild=ref(false),sourceBusy=ref(false),runtimeId=ref(''),runtimeUrl=ref('')
// Required inputs are computed from their trimmed values so deleting or
// clearing a field immediately updates the button, including keyboard use.
const localAddress=ref(''),githubAddress=ref(''),directoryGrant=ref(''),sourcePickBusy=ref(false)
const manualSource=ref(false),pickerFallback=ref(false)
const localLaunchMode=ref<'local_runtime'|'static'>('local_runtime'),sourceStopping=ref(false)
const runtimeStage=ref(''),runtimeAdapter=ref(''),runtimeStages:Record<string,string>={checking:'检查本机环境',installing:'正在安装缺失依赖',starting:'正在启动并检查 HTTP 就绪',ready:'真实服务已就绪',error:'启动失败',stopping:'正在停止进程'}
let runtimeEpoch=0
const isLocalRuntimeMode=computed(()=>sourceType.value==='local'&&!manualSource.value&&localLaunchMode.value==='local_runtime')
const sourceFormBusy=computed(()=>busy.value||sourceBusy.value||sourcePickBusy.value||sourceStopping.value)
const sourceAddress=computed({
  get:()=>sourceType.value==='local'?localAddress.value:githubAddress.value,
  set:v=>{if(sourceType.value==='local'){localAddress.value=v;directoryGrant.value=''}else githubAddress.value=v},
})
function toggleManualSource(){manualSource.value=!manualSource.value}
async function pickLocalDirectory(){
  if(sourceFormBusy.value||sourceType.value!=='local')return
  const project=props.projectId,n=epoch
  sourcePickBusy.value=true;error.value=''
  try{
    const r=await api.sourcePreview(project,'/pick-directory')
    if(n!==epoch||project!==props.projectId||!visible.value)return
    if(r.cancelled)return
    if(typeof r.path!=='string'||!r.path||typeof r.directory_grant!=='string'||!r.directory_grant)throw new Error('文件夹选择结果无效，请重新选择')
    localAddress.value=r.path;directoryGrant.value=r.directory_grant
    sourceSubpath.value='';pickerFallback.value=false
  }catch(e:any){if(n===epoch&&project===props.projectId){error.value=e.message;pickerFallback.value=true}}
  finally{sourcePickBusy.value=false}
}
const sourceInputError=computed(()=>{
  const address=sourceAddress.value.trim()
  if(!address)return sourceType.value==='local'?(manualSource.value?'请填写服务端可访问的源码目录。':'点击选择本机项目文件夹。'):'请填写 GitHub 仓库地址。'
  if(sourceType.value==='github'){
    if(/^git@github\.com:[^/\s]+\/[^/\s]+$/.test(address))return ''
    try{
      const parsed=new URL(address)
      if(parsed.protocol==='https:'&&parsed.hostname&&parsed.pathname.split('/').filter(Boolean).length>=2)return ''
    }catch{}
    return '请输入有效的 HTTPS 仓库地址，例如 https://github.com/owner/repo。'
  }
  return ''
})
const urlInputError=computed(()=>{
  const address=url.value.trim()
  if(!address)return '请填写已启动的被测产品 URL'
  try{
    const parsed=new URL(address)
    if(/^https?:\/\//i.test(address)&&parsed.hostname&&!parsed.username&&!parsed.password&&!/\s/.test(address))return ''
  }catch{}
  return '请输入有效的 HTTP 或 HTTPS 运行地址'
})
const validImage=computed(()=>typeof state.value?.screenshot==='string'&&state.value.screenshot.startsWith('data:image/jpeg;base64,'))
let timer:number|undefined, epoch=0
const clearValues=()=>{for(const k of Object.keys(values))delete values[k]}
function setState(s:any){ if(!s||s.session_id!==selected.value)return; if(state.value?.revision!==s.revision){clearValues();modulePreview.value=null;}state.value=s; }
async function list(){try{const r=await api.browserSession(props.projectId,'/list');sessions.value=r.sessions||[]}catch(e:any){error.value=e.message}}
async function refreshSessions(){error.value='';await list()}
async function attach(){const id=selected.value;const n=++epoch;state.value=null;coveragePage.value='';vision.value='';clearValues();if(!id)return;try{const r=await api.browserSession(props.projectId,'/'+id+'/latest');if(n===epoch)setState(r.state)}catch(e:any){if(n===epoch)error.value=e.message}}
async function open(fromSource=false){
  if(busy.value||sourcePickBusy.value||(!fromSource&&sourceBusy.value)||urlInputError.value)return
  busy.value=true;error.value='';const n=++epoch
  try{
    if(allowWrites.value){try{await ElMessageBox.confirm('确认这是允许写入和恢复测试数据的隔离环境？','授权写请求',{type:'warning'})}catch{return}}
    const r=await api.browserSession(props.projectId,'',{url:url.value.trim(),allow_writes:allowWrites.value,runtime_id:url.value.trim()===runtimeUrl.value?runtimeId.value:undefined});if(n!==epoch)return;selected.value=r.state.session_id;coveragePage.value='';setState(r.state);vision.value='';allowWrites.value=false;await list()}
  catch(e:any){error.value=e.message}finally{busy.value=false}}
async function launchSource(){
  if(sourceFormBusy.value||sourceInputError.value)return
  sourceBusy.value=true;error.value=''
  const project=props.projectId,local=isLocalRuntimeMode.value,n=++runtimeEpoch
  const current=()=>n===runtimeEpoch&&project===props.projectId
  try{
    if(local){
      if(!directoryGrant.value)throw new Error('请重新选择本机项目文件夹')
      try{await ElMessageBox.confirm('允许 Platform 使用你电脑上的 Node/npm 为所选项目安装缺失依赖并运行 npm dev？项目脚本会在本机执行，请确认该项目可信。','运行本机被测项目',{type:'warning',confirmButtonText:'启动项目',cancelButtonText:'取消'})}catch{return}
    }
    if(!current())return
    const r=await api.sourcePreview(project,'',{source_type:sourceType.value,source_address:sourceAddress.value.trim(),subpath:sourceSubpath.value,branch:sourceBranch.value,allow_build:!local&&allowBuild.value,directory_grant:sourceType.value==='local'?directoryGrant.value:undefined,launch_mode:local?'local_runtime':'static',allow_local_run:local})
    if(!current())return
    runtimeId.value=r.runtime_id;runtimeUrl.value=r.url||'';allowBuild.value=false;allowWrites.value=false
    runtimeStage.value=local?r.status:''
    runtimeAdapter.value=r.adapter||''
    if(local){
      const deadline=Date.now()+9*60_000
      while(current()&&runtimeStage.value!=='ready'){
        if(runtimeStage.value==='error')throw new Error(r.error||'被测项目启动失败，请停止后重试')
        if(Date.now()>deadline)throw new Error('等待本机项目超时，可停止后重新启动')
        await new Promise(resolve=>setTimeout(resolve,900))
        if(!current())return
        const next=await api.sourcePreview(project,'/'+runtimeId.value+'/status')
        if(!current())return
        runtimeStage.value=next.status;runtimeUrl.value=next.url||'';runtimeAdapter.value=next.adapter||''
        if(next.status==='error')throw new Error(next.error||'被测项目启动失败，请停止后重试')
      }
    }
    if(!current())return
    url.value=runtimeUrl.value
    await open(true)
  }catch(e:any){if(current())error.value=e.message}finally{sourceBusy.value=false}
}
async function reopenRuntime(){
  if(!runtimeUrl.value||sourceFormBusy.value)return
  url.value=runtimeUrl.value;allowWrites.value=false;await open()
}
async function restoreRuntime(){
  if(runtimeId.value||sourceBusy.value)return
  const project=props.projectId,n=runtimeEpoch
  try{
    const r=await api.sourcePreview(project,'/list')
    if(project!==props.projectId||n!==runtimeEpoch||runtimeId.value)return
    const matches=(r.previews||[]).filter((x:any)=>x.mode==='local_runtime')
    if(matches.length===1){const item=matches[0];runtimeId.value=item.runtime_id;runtimeUrl.value=item.url||'';runtimeStage.value=item.status;runtimeAdapter.value=item.adapter||''}
  }catch{}
}
async function refreshRuntimeStatus(){
  if(!runtimeId.value||!runtimeStage.value||sourceBusy.value||sourceStopping.value)return
  const id=runtimeId.value,project=props.projectId,n=runtimeEpoch
  try{
    const r=await api.sourcePreview(project,'/'+id+'/status')
    if(n!==runtimeEpoch||project!==props.projectId||id!==runtimeId.value)return
    runtimeStage.value=r.status;runtimeUrl.value=r.url||'';runtimeAdapter.value=r.adapter||''
    if(r.status==='error'&&r.error)error.value=r.error
  }catch{}
}
async function stopSource(){
  if(!runtimeId.value||busy.value||sourceStopping.value)return
  const project=props.projectId,id=runtimeId.value
  sourceStopping.value=true;++runtimeEpoch
  try{
    await api.sourcePreview(project,'/'+id+'/close')
    if(project===props.projectId&&runtimeId.value===id){runtimeId.value='';runtimeUrl.value='';runtimeStage.value='';runtimeAdapter.value='';url.value=''}
    // Close only the browser session associated with this stopped runtime.
    if(state.value?.source_snapshot?.runtime_id===id&&selected.value&&project===props.projectId)await close()
  }catch(e:any){if(project===props.projectId)error.value=e.message}finally{sourceStopping.value=false}
}
async function action(name:string,extra:any={}){if(!state.value||busy.value)return;const id=selected.value,rev=state.value.revision,n=epoch
  busy.value=true;error.value='';vision.value='';discoveryNote.value=''
  try{const r=await api.browserSession(props.projectId,'/'+id+'/action',{action:name,revision:rev,...extra});if(n===epoch){setState(r.state);if(r.discovery)discoveryNote.value=discoveryStatus[r.discovery.status]||r.discovery.status}}
  catch(e:any){error.value=e.message;try{const r=await api.browserSession(props.projectId,'/'+id+'/latest');if(n===epoch)setState(r.state)}catch{}}
  finally{busy.value=false}}
async function setApiAccess(c:any){
  if(!state.value||busy.value)return
  const id=selected.value,revision=state.value.revision,n=epoch,decision=c.approved?'revoke':'approve'
  try{await ElMessageBox.confirm(decision==='approve'
    ?'允许此会话的只读 API 请求发送到 '+c.origin+'？该来源会收到应用原本发送的查询和授权信息。不会允许写请求、重定向、媒体或外部导航。'
    :'停止向 '+c.origin+' 发起新的只读 API 请求？已发出的请求可能完成。','外部 API 授权',{type:'warning'})}catch{return}
  if(n!==epoch||id!==selected.value||state.value?.revision!==revision)return
  busy.value=true;error.value=''
  try{const r=await api.browserSession(props.projectId,'/'+id+'/api-access',{origin:c.origin,decision,revision,confirm:true});if(n===epoch)setState(r.state)}
  catch(e:any){error.value=e.message}finally{busy.value=false}
}
async function exploreBatch(){
  if(!state.value||busy.value||state.value.allow_writes)return
  const id=selected.value,n=epoch;runningExplore.value=true;stopExplore.value=false;busy.value=true;error.value='';vision.value=''
  try{
    let step=0
    for(;step<12&&!stopExplore.value&&n===epoch&&visible.value&&selected.value===id;step++){
      const r=await api.browserSession(props.projectId,'/'+id+'/action',{action:'explore',revision:state.value.revision})
      if(n!==epoch||selected.value!==id)break
      setState(r.state)
      const status=r.discovery?.status||''
      discoveryNote.value='本轮 '+(step+1)+' 步：'+(discoveryStatus[status]||status)
      if(!['observed','revisited'].includes(status))return
    }
    if(n===epoch)discoveryNote.value=stopExplore.value?'已停止连续探索，可继续或查看账本。':'本轮有界探索结束，可继续；不代表完整覆盖。'
  }catch(e:any){error.value=e.message;try{const r=await api.browserSession(props.projectId,'/'+id+'/latest');if(n===epoch)setState(r.state)}catch{}}
  finally{busy.value=false;runningExplore.value=false}
}
function clickScreen(e:MouseEvent){if(!state.value||busy.value)return;const rect=(e.currentTarget as HTMLElement).getBoundingClientRect()
  void action('click_point',{x:Math.floor((e.clientX-rect.left)*state.value.viewport.width/rect.width),y:Math.floor((e.clientY-rect.top)*state.value.viewport.height/rect.height)})}
function fill(id:string){const v=values[id]||'';delete values[id];void action('fill',{target:id,value:v})}
async function recognize(){if(!state.value||busy.value)return;const id=selected.value, revision=state.value.revision
  try{await ElMessageBox.confirm('将此浏览器当前截图发送到平台已配置的模型服务。请先确认画面不含敏感数据。','授权截图识别',{type:'warning'})}catch{return}
  busy.value=true;error.value=''
  try{const r=await api.browserSession(props.projectId,'/'+id+'/visual',{revision,consent:true,question:'识别当前页面及可见导航、模块和异常，未知请标明'});if(selected.value===id)vision.value=r.analysis}
  catch(e:any){error.value=e.message}finally{busy.value=false}}
const visionProof=ref<{session:string,proof:string}|null>(null)
async function visionProbe(){
  if(!state.value||busy.value)return;const id=selected.value,revision=state.value.revision
  try{await ElMessageBox.confirm('发送无业务数据的随机图形图片，检测所配置模型能否真正识图，可能消耗少量模型额度。','视觉能力自检',{type:'warning'})}catch{return}
  busy.value=true;error.value='';visionProof.value=null
  try{const r=await api.browserSession(props.projectId,'/'+id+'/vision-probe',{revision,consent:true})
    if(selected.value===id){vision.value=r.passed?('视觉自检通过：'+r.correct_quadrants+'/'+r.total_quadrants):('视觉自检未通过：'+r.correct_quadrants+'/'+r.total_quadrants);if(r.passed&&r.probe_proof)visionProof.value={session:id,proof:r.probe_proof}}
  }catch(e:any){error.value=e.message}finally{busy.value=false}
}
async function visionNext(){
  if(!state.value||busy.value)return;const id=selected.value,revision=state.value.revision
  const proof=visionProof.value?.session===id?visionProof.value.proof:''
  if(!proof){error.value='请先运行视觉能力自检并通过。';return}
  try{await ElMessageBox.confirm('发送当前真实截图，模型选择一处导航，只有当前快照中通过二次安全校验的导航控件会被点击。请确认画面不含敏感数据。','授权视觉探索',{type:'warning'})}catch{return}
  busy.value=true;error.value=''
  try{const r=await api.browserSession(props.projectId,'/'+id+'/visual-next',{revision,consent:true,goal:'探索未访问的真实页面或子视图',execute_safe:true,probe_proof:proof})
    if(selected.value===id){if(r.state)setState(r.state);vision.value=(r.executed?'已实际操作：':r.requires_confirmation?'建议待人工确认：':'未执行：')+(r.label||'')+' '+(r.reason||'')}
  }catch(e:any){error.value=e.message}finally{busy.value=false}
}
async function previewModules(){
  if(!state.value||busy.value)return;busy.value=true;error.value=''
  try{modulePreview.value=await api.changeProductModules(props.projectId,{action:'preview',session_id:selected.value})}
  catch(e:any){error.value=e.message}finally{busy.value=false}
}
async function saveModules(){
  if(!modulePreview.value||busy.value)return;busy.value=true;error.value=''
  try{await api.changeProductModules(props.projectId,{action:'capture',session_id:selected.value,revision:modulePreview.value.revision,confirm:true});modulePreview.value=null;emit('modules-changed')}
  catch(e:any){error.value=e.message}finally{busy.value=false}
}
async function close(){if(!selected.value||busy.value)return;busy.value=true
  try{await api.browserSession(props.projectId,'/'+selected.value+'/close');selected.value='';state.value=null;vision.value='';clearValues();await list()}catch(e:any){error.value=e.message}finally{busy.value=false}}
function stop(){stopExplore.value=true;if(timer!==undefined)window.clearInterval(timer);timer=undefined;epoch++}
watch(visible, async(v)=>{stop();if(!v)return;await list();if(!visible.value)return
  if(selected.value)await attach();await restoreRuntime();timer=window.setInterval(async()=>{if(!visible.value)return;await refreshRuntimeStatus();if(busy.value||!selected.value)return
    const id=selected.value,n=epoch;try{const r=await api.browserSession(props.projectId,'/'+id+'/latest');if(n===epoch&&!busy.value)setState(r.state)}catch{}},2500)
})
watch(()=>props.projectId,()=>{stop();runtimeEpoch++;selected.value='';state.value=null;runtimeId.value='';runtimeUrl.value='';runtimeStage.value='';runtimeAdapter.value='';localLaunchMode.value='local_runtime';localAddress.value='';directoryGrant.value='';githubAddress.value='';sourceSubpath.value='';sourceBranch.value='';manualSource.value=false;pickerFallback.value=false;clearValues()})
onBeforeUnmount(stop)
</script>
<style scoped>
/* 与平台其他 Element Plus 弹窗共用圆角、遮罩、阴影、标题与主题色。
   传送到 body 后，弹窗不再受主内容区的层叠上下文/裁剪影响。
   --app-vh 已考虑平台自己的全局缩放。 */
:global(.bw-dialog) {
  display: flex;
  flex-direction: column;
  max-height: calc(var(--app-vh, 100vh) - 48px);
  min-width: 0;
}
:global(.bw-dialog > .el-dialog__header),
:global(.bw-dialog > .el-dialog__footer) {
  flex: none;
}
:global(.bw-dialog > .el-dialog__body) {
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  padding-bottom: 18px;
}
:global(.bw-dialog > .el-dialog__footer) {
  border-top: 1px solid var(--line-soft);
}
.bw-content { min-width: 0; container: browser-workspace / inline-size; }
.bw-source {
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--fill-2);
  margin-bottom: 14px;
}
.bw-source summary { cursor: pointer; margin-bottom: 10px; color: var(--ink); font-weight: 600; }
.bw-source small { color: var(--ink-2); overflow-wrap: anywhere; }
.bw-top, .bw-bar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }
.bw-top .el-input { flex: 1 1 260px; min-width: min(240px, 100%); max-width: 100%; }
.bw-top .el-select { flex: 0 1 320px; min-width: min(220px, 100%); max-width: 100%; }
.bw-top .bw-folder-input { flex: 1 1 260px; min-width: min(240px, 100%); max-width: 100%; text-align: left; }
.bw-folder-input :deep(> span) { display: flex; flex: 1; min-width: 0; align-items: center; justify-content: space-between; gap: 12px; }
.bw-folder-path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; color: var(--ink-2); }
.bw-folder-action { color: var(--el-color-primary); flex-shrink: 0; }
.bw-top .bw-source-type { flex: 0 1 145px; min-width: min(145px, 100%); }
.bw-top .bw-source-subpath { flex: 1 1 180px; min-width: min(140px, 100%); max-width: 220px; }
.bw-top .bw-source-branch { flex: 1 1 140px; min-width: min(120px, 100%); max-width: 180px; }
.bw-top :deep(.el-button + .el-button), .bw-bar :deep(.el-button + .el-button) { margin-left: 0; }
.bw-write-check { height: auto; max-width: 100%; align-items: flex-start; white-space: normal; }
.bw-write-check :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; line-height: 1.5; min-width: 0; }
.bw-write-check :deep(.el-checkbox__input) { flex-shrink: 0; margin-top: 2px; }
.bw-form-hint { margin: -4px 0 10px; color: var(--ink-2); font-size: 12px; overflow-wrap: anywhere; }
.bw-note { color: var(--ink-2); font-size: 13px; overflow-wrap: anywhere; }
.bw-bar { margin-top: 12px; }
.bw-bar span { font-size: 12px; overflow-wrap: anywhere; min-width: 0; }
.bw-bar :deep(.el-tag) { max-width: 100%; height: auto; white-space: normal; }
.bw-bar :deep(.el-tag__content) { overflow-wrap: anywhere; }
.bw-grid { display: grid; grid-template-columns: minmax(0,2.3fr) minmax(270px,1fr); gap: 14px; align-items: start; }
.bw-screen { min-width: 0; border: 1px solid var(--line); border-radius: var(--r-md); padding: 8px; }
.bw-screen img { display: block; width: 100%; height: auto; cursor: crosshair; }
.bw-screen img.disabled { opacity: .65; pointer-events: none; }
.bw-side { min-width: 0; max-height: min(680px, calc(var(--app-vh, 100vh) - 180px)); overflow: auto; padding: 10px; overflow-wrap: anywhere; }
.bw-controls { max-height: 340px; overflow: auto; }
.bw-row { display: flex; gap: 5px; align-items: center; border-bottom: 1px solid var(--line); padding: 6px 0; }
.bw-row > span { flex: 1; min-width: 0; font-size: 12px; overflow-wrap: anywhere; }
.bw-row .el-input { max-width: 108px; }
.bw-event { font-size: 12px; margin: 6px 0; color: var(--ink-2); overflow-wrap: anywhere; }
.bw-vision { white-space: pre-wrap; overflow-wrap: anywhere; }
.bw-coverage { border: 1px solid var(--line); padding: 8px; border-radius: var(--r-sm); margin-top: 10px; }
.bw-coverage summary { cursor: pointer; font-weight: 600; }
@container browser-workspace (max-width: 740px) {
  .bw-grid { grid-template-columns: minmax(0,1fr); }
  .bw-side { max-height: none; }
}
</style>
