<template>
  <el-dialog v-model="visible" title="被测产品 · 真实浏览器" fullscreen destroy-on-close>
    <details class="bw-source" open>
      <summary>从源码启动前端预览</summary>
      <div class="bw-top">
        <el-select v-model="sourceType" style="width:145px"><el-option value="local" label="本地目录"/><el-option value="github" label="GitHub 仓库"/></el-select>
        <el-input v-model="sourceAddress" placeholder="源码目录（服务端可访问）或 GitHub URL" data-testid="source-preview-address"/>
        <el-input v-model="sourceSubpath" placeholder="前端子目录（可选）" style="max-width:220px"/>
        <el-input v-if="sourceType==='github'" v-model="sourceBranch" placeholder="分支（可选）" style="max-width:140px"/>
        <el-checkbox v-model="allowBuild">授权隔离 Docker 构建</el-checkbox>
        <el-button :loading="sourceBusy" type="primary" data-testid="source-preview-launch" @click="launchSource">启动并打开</el-button>
        <el-button v-if="runtimeId" :disabled="sourceBusy" @click="stopSource">停止源码预览</el-button>
      </div>
      <small>静态项目可直接运行；未构建 npm 项目需要服务端启用隔离 Docker 构建。需要独立后端的全栈项目仍需完整运行环境。绝不在平台宿主机运行未授权构建脚本。</small>
    </details>
    <div class="bw-top">
      <el-input v-model="url" placeholder="输入已经启动的被测产品 URL" data-testid="browser-url" @keyup.enter="open" />
      <el-button type="primary" :loading="busy" data-testid="browser-open" @click="open">打开浏览器</el-button>
      <el-select v-model="selected" placeholder="接入 Master / CLI 的会话" clearable data-testid="browser-session-select" @change="attach">
        <el-option v-for="item in sessions" :key="item.session_id" :value="item.session_id" :label="(item.title || item.url)+' · '+item.session_id.slice(0,8)" />
      </el-select>
      <el-button :disabled="busy" @click="list">刷新会话</el-button>
    </div>
    <el-checkbox v-model="allowWrites">仅在已授权的隔离测试环境中允许写请求（默认只读）。</el-checkbox>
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
  </el-dialog>
</template>
<script setup lang="ts">
import {computed,onBeforeUnmount,reactive,ref,watch} from 'vue'
import {ElMessageBox} from 'element-plus'
import {api} from '../api'
const props=defineProps<{modelValue:boolean;projectId:number}>()
const emit=defineEmits<{(e:'update:modelValue',value:boolean):void;(e:'modules-changed'):void}>()
const visible=computed({get:()=>props.modelValue,set:v=>emit('update:modelValue',v)})
const url=ref(''), selected=ref(''), sessions=ref<any[]>([]),state=ref<any>(null),busy=ref(false),error=ref(''),allowWrites=ref(false),vision=ref('')
const values=reactive<Record<string,string>>({})
const modulePreview=ref<any>(null),discoveryNote=ref('')
const sourceType=ref<'local'|'github'>('local'),sourceAddress=ref(''),sourceSubpath=ref(''),sourceBranch=ref(''),allowBuild=ref(false),sourceBusy=ref(false),runtimeId=ref(''),runtimeUrl=ref('')
const validImage=computed(()=>typeof state.value?.screenshot==='string'&&state.value.screenshot.startsWith('data:image/jpeg;base64,'))
let timer:number|undefined, epoch=0
const clearValues=()=>{for(const k of Object.keys(values))delete values[k]}
function setState(s:any){ if(!s||s.session_id!==selected.value)return; if(state.value?.revision!==s.revision){clearValues();modulePreview.value=null;}state.value=s; }
async function list(){try{const r=await api.browserSession(props.projectId,'/list');sessions.value=r.sessions||[]}catch(e:any){error.value=e.message}}
async function attach(){const id=selected.value;const n=++epoch;state.value=null;vision.value='';clearValues();if(!id)return;try{const r=await api.browserSession(props.projectId,'/'+id+'/latest');if(n===epoch)setState(r.state)}catch(e:any){if(n===epoch)error.value=e.message}}
async function open(){if(busy.value||!url.value.trim())return
  if(allowWrites.value){try{await ElMessageBox.confirm('确认这是允许写入和恢复测试数据的隔离环境？','授权写请求',{type:'warning'})}catch{return}}
  busy.value=true;error.value='';const n=++epoch
  try{const r=await api.browserSession(props.projectId,'',{url:url.value.trim(),allow_writes:allowWrites.value,runtime_id:url.value.trim()===runtimeUrl.value?runtimeId.value:undefined});if(n!==epoch)return;selected.value=r.state.session_id;setState(r.state);vision.value='';allowWrites.value=false;await list()}
  catch(e:any){error.value=e.message}finally{busy.value=false}}
async function launchSource(){
  if(sourceBusy.value||!sourceAddress.value.trim())return
  sourceBusy.value=true;error.value=''
  try{
    const r=await api.sourcePreview(props.projectId,'',{source_type:sourceType.value,source_address:sourceAddress.value.trim(),subpath:sourceSubpath.value,branch:sourceBranch.value,allow_build:allowBuild.value})
    runtimeId.value=r.runtime_id;runtimeUrl.value=r.url;url.value=r.url;allowBuild.value=false;allowWrites.value=false
    await open()
  }catch(e:any){error.value=e.message}finally{sourceBusy.value=false}
}
async function stopSource(){
  if(!runtimeId.value||sourceBusy.value)return;sourceBusy.value=true
  try{await api.sourcePreview(props.projectId,'/'+runtimeId.value+'/close');runtimeId.value='';runtimeUrl.value=''}
  catch(e:any){error.value=e.message}finally{sourceBusy.value=false}
}
async function action(name:string,extra:any={}){if(!state.value||busy.value)return;const id=selected.value,rev=state.value.revision,n=epoch
  busy.value=true;error.value='';vision.value='';discoveryNote.value=''
  try{const r=await api.browserSession(props.projectId,'/'+id+'/action',{action:name,revision:rev,...extra});if(n===epoch){setState(r.state);if(r.discovery)discoveryNote.value=r.discovery.status==='observed'?'已观察一次真实交互（非全站覆盖）':r.discovery.status==='render_unsettled'?'页面尚未稳定，请等待并重新截图。':r.discovery.status==='budget_reached'?'本会话探索达到预算，未证实完整覆盖。':r.discovery.status==='panel_requires_review'?'面板没有可安全探索的导航组，需人工或视觉复核。':'当前页无未探索的安全链接；仍需检查其他页面和交互。'}}
  catch(e:any){error.value=e.message;try{const r=await api.browserSession(props.projectId,'/'+id+'/latest');if(n===epoch)setState(r.state)}catch{}}
  finally{busy.value=false}}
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
function stop(){if(timer!==undefined)window.clearInterval(timer);timer=undefined;epoch++}
watch(visible, async(v)=>{stop();if(!v)return;await list();if(!visible.value)return
  if(selected.value)await attach();timer=window.setInterval(async()=>{if(!visible.value||busy.value||!selected.value)return
    const id=selected.value,n=epoch;try{const r=await api.browserSession(props.projectId,'/'+id+'/latest');if(n===epoch&&!busy.value)setState(r.state)}catch{}},2500)
})
watch(()=>props.projectId,()=>{stop();selected.value='';state.value=null;runtimeId.value='';runtimeUrl.value='';clearValues()})
onBeforeUnmount(stop)
</script>
<style scoped>
.bw-source{padding:10px;border:1px solid var(--border);border-radius:8px;margin-bottom:14px}.bw-source summary{cursor:pointer;margin-bottom:8px}.bw-top,.bw-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.bw-top .el-input{flex:1;min-width:240px}.bw-top .el-select{width:320px}
.bw-note{color:var(--ink-2);font-size:13px}.bw-bar span{font-size:12px;overflow-wrap:anywhere}
.bw-grid{display:grid;grid-template-columns:minmax(0,2.3fr) minmax(290px,1fr);gap:14px}
.bw-screen{border:1px solid var(--border);border-radius:8px;padding:8px}.bw-screen img{display:block;width:100%;height:auto;cursor:crosshair}.bw-screen img.disabled{opacity:.65;pointer-events:none}
.bw-side{max-height:75vh;overflow:auto;padding:10px}.bw-controls{max-height:340px;overflow:auto}.bw-row{display:flex;gap:5px;align-items:center;border-bottom:1px solid var(--border);padding:6px 0}.bw-row>span{flex:1;font-size:12px;overflow-wrap:anywhere}.bw-row .el-input{max-width:108px}.bw-event{font-size:12px;margin:6px 0;color:var(--ink-2);overflow-wrap:anywhere}.bw-vision{white-space:pre-wrap}
@media(max-width:800px){.bw-grid{grid-template-columns:1fr}.bw-side{max-height:none}}
</style>
