<template>
  <details class="atoms" data-testid="atomic-candidates">
    <summary>生成原子需求（实际证据 · 待复核）</summary>
    <p>先捕获页面模块目录，再根据实际操作、源码、接口及数据库声明生成；不读取历史需求，不把候选当成已通过。</p>
    <el-select v-if="technicalModules.length" v-model="technicalId" placeholder="可选：将未关联 SQL 声明归到技术模块" clearable size="small" style="width:100%">
      <el-option v-for="m in technicalModules" :key="m.id" :value="m.id" :label="m.path"/>
    </el-select>
    <el-button type="primary" plain size="small" :disabled="disabled||busy" :loading="busy" data-testid="atoms-preview" @click="preview">生成候选</el-button>
    <el-alert v-if="error" :title="error" type="warning" :closable="false"/>
    <template v-if="report">
      <p data-testid="atoms-count">{{report.candidates.length}} 个可审核候选 · {{report.gaps.length}} 项证据缺口 · {{report.unassigned_technical_count}} 个未归属技术入口 · 不代表完整需求覆盖。</p>
      <el-input v-model="keyword" placeholder="筛选需求、模块" clearable size="small"/>
      <div v-if="report.candidates.length" class="atom-actions">
        <el-button :disabled="disabled||busy||!visibleRows.length" size="small" @click="selectPage">选择本页</el-button>
        <el-button :disabled="disabled||busy" size="small" @click="selected=[]">清空选择</el-button>
        <small>选中 {{selected.length}} 项</small>
      </div>
      <div class="atom-scroll">
        <article v-for="a in visibleRows" :key="a.origin_key" class="atom">
          <el-checkbox :model-value="selected.includes(a.origin_key)" :disabled="disabled||busy" :data-testid="'atom-'+a.origin_key" @change="(v:any)=>toggle(a.origin_key,!!v)"><b>{{a.title}}</b></el-checkbox>
          <div>{{a.module}} · {{a.evidence_basis==='observed_behavior'?'观察到的行为':a.evidence_basis==='technical_sql_declaration'?'独立技术声明':'静态证据候选'}} · 待审核</div>
          <dl>
            <dt>触发条件</dt><dd>{{a.trigger}}</dd>
            <dt>前置条件</dt><dd>{{a.preconditions}}</dd>
            <dt>业务限制</dt><dd>{{a.restrictions}}</dd>
            <dt>异常处理</dt><dd>{{a.exceptions}}</dd>
            <dt>预期结果</dt><dd>{{a.expected}}</dd>
            <dt>验收标准</dt><dd>{{a.acceptance_criteria}}</dd>
          </dl>
          <details><summary>证据来源（{{a.evidences.length}}）</summary>
            <div v-for="(e,i) in a.evidences" :key="i">
              {{e.source_type==='runtime_state'?'实际操作 #'+e.sequence+' · 快照 '+e.revision:e.source_type==='runtime_api'?'实际请求 '+e.method+' '+e.path+' · '+(e.status||e.outcome):e.file+':'+e.line+' · '+e.symbol}}
              <small v-if="e.commit||e.sha256"> · {{(e.commit||e.sha256).slice(0,12)}}</small>
            </div>
          </details>
        </article>
      </div>
      <el-pagination v-if="filtered.length>12" v-model:current-page="page" :page-size="12" :total="filtered.length" small layout="prev, pager, next"/>
      <details v-if="report.gaps.length">
        <summary>待复核缺口 {{report.gaps.length}}</summary>
        <div class="atom-scroll">
          <div v-for="(g,i) in report.gaps" :key="i">{{reasonText(g.reason)}}{{g.sequence?' · 动作 '+g.sequence:''}}{{g.source?' · '+g.source.file+':'+g.source.line:''}}</div>
        </div>
      </details>
      <details v-if="report.unassigned_technical_count">
        <summary>未归属技术入口 {{report.unassigned_technical_count}}（勿归入任意页面）</summary>
        <div class="atom-scroll"><div v-for="(t,i) in report.unassigned_technical" :key="i">{{t.method}} {{t.template}} · {{t.source?.file}}:{{t.source?.line}}</div></div>
      </details>
      <details v-if="report.unassigned_database?.length">
        <summary>未关联页面的数据库表 {{report.unassigned_database.length}} · 需技术模块</summary>
        <div class="atom-scroll"><div v-for="(t,i) in report.unassigned_database" :key="i">{{t.table}} · {{t.declarations}} 项源码声明</div></div>
        <p>如需形成技术候选，请先在共享模块目录创建技术模块，选择它后重新生成。不会自动把表归入业务页面。</p>
      </details>
      <el-button type="primary" size="small" :disabled="disabled||busy||!selected.length" :loading="busy" data-testid="atoms-save" @click="save">审核选中并保存</el-button>
      <p v-if="saved" data-testid="atoms-saved">{{saved}}</p>
    </template>
  </details>
</template>
<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {ElMessageBox} from 'element-plus'
import {api} from '../api'
const props=defineProps<{projectId:number;sessionId:string;revision:number;sourceIds:number[];disabled:boolean}>()
const emit=defineEmits<{(e:'saved'):void}>()
const technicalModules=ref<any[]>([]),technicalId=ref<number|null>(null)
const report=ref<any>(null),busy=ref(false),error=ref(''),selected=ref<string[]>([]),keyword=ref(''),page=ref(1),saved=ref('')
const filtered=computed(()=>{const k=keyword.value.trim().toLowerCase();return (report.value?.candidates||[]).filter((a:any)=>!k||(a.title+' '+a.module).toLowerCase().includes(k))})
const visibleRows=computed(()=>filtered.value.slice((page.value-1)*12,page.value*12))
const reasonText=(r:string)=>({page_module_not_confirmed:'页面模块尚未确认／保存',user_trigger_not_resolved:'用户触发入口未定位',effect_only_internal_call:'仅有内部函数调用，业务效果待核对',no_checkable_source:'缺少可追溯源码',no_observed_handler_or_request:'未观察到事件或请求依据',page_observation_unsettled:'页面未稳定',atomic_budget:'本轮生成达到预算',conditional_database_constraint:'条件式数据库约束需核对'} as Record<string,string>)[r]||r
let epoch=0
watch(()=>[props.projectId,props.sessionId,props.revision,...props.sourceIds],()=>{epoch++;report.value=null;selected.value=[];busy.value=false;saved.value='';page.value=1})
watch(keyword,()=>{page.value=1})
watch(()=>props.projectId,()=>{technicalModules.value=[];technicalId.value=null})
watch(technicalId,()=>{epoch++;report.value=null;selected.value=[];busy.value=false;saved.value=''})
function toggle(key:string,on:boolean){selected.value=on?[...new Set([...selected.value,key])]:selected.value.filter(x=>x!==key)}
function selectPage(){for(const row of visibleRows.value)toggle(row.origin_key,true)}
const body=()=>({session_id:props.sessionId,revision:props.revision,source_ids:[...props.sourceIds],technical_module_id:technicalId.value||undefined})
async function preview(){
 if(busy.value||props.disabled)return;const n=++epoch;busy.value=true;error.value='';saved.value='';selected.value=[];report.value=null
 try{const r=await api.requirementDiscovery(props.projectId,'atomic-preview',body());if(n===epoch){report.value=r;technicalModules.value=r.technical_modules||[];page.value=1}}
 catch(e:any){if(n===epoch)error.value=e.message}finally{if(n===epoch)busy.value=false}
}
async function save(){
 if(busy.value||props.disabled||!report.value||!selected.value.length)return
 const n=epoch,chosen=[...selected.value],payload={...body(),fingerprint:report.value.fingerprint,selected:chosen,confirm:true}
 try{await ElMessageBox.confirm('确认已经审核这 '+chosen.length+' 个候选？保存会新增需求与复核问题，不覆盖历史、不代表业务测试通过。','审核候选入库',{type:'warning'})}catch{return}
 if(n!==epoch)return
 busy.value=true;error.value=''
 try{const r=await api.requirementDiscovery(props.projectId,'atomic-save',payload);if(n===epoch){saved.value='新增 '+r.created.length+' 条，已存在 '+r.existing.length+' 条（未修改）';selected.value=[];emit('saved')}}
 catch(e:any){if(n===epoch)error.value=e.message}finally{if(n===epoch)busy.value=false}
}
</script>
<style scoped>
.atoms{padding:8px;border:1px solid var(--el-border-color);border-radius:8px;margin-top:8px;font-size:13px;overflow-wrap:anywhere}.atoms summary{cursor:pointer;font-weight:600}.atoms .el-button{margin:6px 0}.atom-scroll{max-height:420px;overflow:auto}.atom{border-bottom:1px solid var(--el-border-color);padding:8px 0}.atom dl{margin:6px 0}.atom dt{font-weight:600}.atom dd{margin:0 0 5px 8px}.atom-actions{display:flex;gap:6px;align-items:center}
</style>
