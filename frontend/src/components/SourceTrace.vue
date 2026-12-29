<template>
  <details class="source-trace" data-testid="source-trace" @toggle="toggle">
    <summary>从操作定位源码</summary>
    <p>仅核对授权目录或本项目已有的代码缓存。按实际脚本内容定位，不调用模型。</p>
    <el-select v-model="selected" multiple placeholder="选择已关联的仓库源" size="small" style="width:100%">
      <el-option v-for="s in sources" :key="s.id" :value="s.id" :disabled="s.id===sourceId"
        :label="'#'+s.id+' '+(s.name||s.role)+' · '+s.source_type"/>
    </el-select>
    <el-button size="small" :disabled="disabled" :loading="busy" @click="resolve" data-testid="resolve-trace">核对快照 {{revision}}</el-button>
    <el-alert v-if="error" :title="error" type="warning" :closable="false"/>
    <AtomicCandidates :project-id="projectId" :session-id="sessionId" :revision="revision" :source-ids="selected" :disabled="disabled||busy" @saved="emit('saved')" />
    <template v-if="result">
      <div v-for="d in result.snapshots" :key="d.source_id">
        源 #{{d.source_id}} · {{d.files}} 个文件 · 快照 {{d.version.slice(0,12)}}
      </div>
      <div v-for="(g,i) in result.gaps" :key="i" class="gap">{{gapText(g.reason)}} {{g.count||''}}</div>
      <details v-if="result.external_api_context?.observations?.length">
        <summary>会话级真实外部 API 响应 · {{result.external_api_context.observations.length}}</summary>
        <small>独立于控件调用链；表名匹配不代表数据库执行或业务通过。</small>
        <div v-for="(r,i) in result.external_api_context.observations" :key="i" class="frame">
          {{r.method}} {{r.origin}}{{r.path}} · {{r.status||'无状态码'}} · {{r.outcome}}
          <small v-if="r.sql_schema?.status==='candidate'"> · SQL 声明候选 {{r.sql_schema.schema.table}}</small>
        </div>
      </details>
      <p v-if="!result.actions.length">还没有控件操作。请在真实页面操作后重新核对。</p>
      <details v-if="result.unlinked_operations?.length">
        <summary>未关联页面的契约操作 · {{result.unlinked_operations.length}}</summary>
        <div class="locations">
          <div v-for="op in result.unlinked_operations" :key="op.route_id">
            {{op.method}} {{op.template}} · {{op.source.file}}:{{op.source.line}}
          </div>
        </div>
      </details>
      <details v-if="result.unlinked_endpoints?.length||result.route_gaps?.length">
        <summary>未关联的后端操作 {{result.unlinked_endpoints.length}} · 解析缺口 {{result.route_gaps.length}}</summary>
        <div class="locations">
          <div v-for="(op,i) in result.unlinked_endpoints" :key="i">
            {{op.method}} {{op.template}} · {{op.source.file}}:{{op.source.line}} {{op.source.symbol}}
          </div>
          <div v-for="(g,i) in result.route_gaps" :key="'rg'+i" class="gap">
            {{gapText(g.reason)}} · {{g.source?.file||g.file}} {{g.source?.line}}
          </div>
        </div>
      </details>
      <details v-if="result.sql_schema_inventory?.length||result.sql_schema_gaps?.length" data-testid="sql-schema-evidence">
        <summary>SQL 数据库声明 · {{result.sql_schema_inventory?.length||0}} 张表 · {{result.sql_schema_gaps?.length||0}} 项解析缺口</summary>
        <p>来自实际 SQL 文件。迁移次序、数据库部署、实际执行与线上数据均未核实；不把表名推断为业务页面。</p>
        <div class="locations">
          <details v-for="t in result.sql_schema_inventory" :key="t.source_id+':'+t.table">
            <summary>{{t.table}} · {{t.declarations.length}} 项声明</summary>
            <div v-for="(d,i) in t.declarations" :key="i" class="frame">
              {{d.kind}} {{d.field||d.fields?.join(', ')||''}} {{d.type||''}} {{limits(d.constraints)}} {{d.conditional?'（条件式）':''}} · {{d.source.file}}:{{d.source.line}}
              <small v-if="d.references"> → {{d.references.table}} {{d.references.fields.join(', ')}}</small>
            </div>
          </details>
          <div v-for="(g,i) in result.sql_schema_gaps" :key="'sql'+i" class="gap">{{g.reason}} · {{g.source?.file}}:{{g.source?.line}}</div>
        </div>
      </details>
      <div class="locations">
        <article v-for="a in result.actions" :key="a.sequence">
          <b>#{{a.sequence}} {{a.control.label||a.control.tag}}</b>
          <div v-if="!a.handlers.length">未定位事件处理函数</div>
          <TraceFrame v-for="(frame,i) in a.handlers" :key="i" :frame="frame"/>
          <div v-for="q in a.requests" :key="q.request_id">
            <b>{{q.method}} {{q.network_scope==='approved_external_api'?q.origin:''}}{{q.path}} · 请求 {{q.request_id}}</b>
            <TraceFrame v-for="(frame,i) in [...q.stack].reverse()" :key="i" :frame="frame"/>
            <div v-if="q.implementation" data-testid="route-binding">
              <template v-if="q.implementation.status==='candidate'">
                <b>注册路由匹配 · 运行版本待确认</b>
                <div v-for="(ref,j) in q.implementation.registration" :key="j">
                  {{ref.symbol}} · {{ref.file}}:{{ref.line}}
                </div>
                <div>处理入口 {{q.implementation.source.symbol}} · {{q.implementation.source.file}}:{{q.implementation.source.line}}</div>
              </template>
              <span v-else class="gap">{{q.implementation.status==='ambiguous'?'多条后端路由可能匹配，暂不绑定':'未定位到注册的后端路由'}}</span>
            </div>
            <div v-if="q.sql_schema" class="frame"><b>数据表关联候选（请求路径约定）</b> · {{q.sql_schema.status==='candidate'?q.sql_schema.schema.table:q.sql_schema.status==='ambiguous'?'存在歧义':'未定位'}} · 不是数据库执行证明</div>
            <details v-if="q.backend_flow" data-testid="backend-flow">
              <summary>后端与数据库证据 · {{q.backend_flow.database.length}} 个关联操作</summary>
              <p>源码静态路径与模型定义；服务器部署版本、实际 SQL 执行和数据库状态未验证。</p>
              <div v-for="(fn,j) in q.backend_flow.functions" :key="'bf'+j">{{fn.source.symbol}} · {{fn.source.file}}:{{fn.source.line}}</div>
              <div v-for="(r,j) in q.backend_flow.rules" :key="'br'+j" class="frame">当 {{r.condition}} {{r.branch?'成立':'不成立'}} → {{r.effect}} · {{r.source.file}}:{{r.source.line}}</div>
              <div v-for="(d,j) in q.backend_flow.database" :key="'db'+j" class="frame">
                {{d.model}} · {{d.chain.map((op:any)=>op.operation+'('+op.field_keys.join(', ')+')').join(' → ')}} · {{d.access==='write_candidate'?'潜在写入':'潜在查询'}}<br/>
                操作 {{d.source.file}}:{{d.source.line}} · 模型 {{d.model_source.file}}:{{d.model_source.line}}
                <div v-for="f in d.fields" :key="f.field">{{f.field}} {{f.type}} {{limits(f.constraints)}} · {{f.source.file}}:{{f.source.line}}</div>
                <div v-for="(c,k) in d.constraints" :key="k">{{c.kind}} {{c.fields?.join(', ')||c.condition}} · {{c.source.file}}:{{c.source.line}}</div>
              </div>
              <div v-for="g in q.backend_flow.gaps" :key="g" class="gap">{{gapText(g)}}</div>
            </details>
            <div v-if="q.contract" data-testid="contract">
              <b>{{q.status||'无响应码'}} · {{contractStatus[q.contract.status]}}</b>
              <div v-for="(d,k) in q.contract.references" :key="'d'+k">文档提及，非验收结论 · {{d.source.file}}:{{d.source.line}}</div>
              <div v-if="q.contract.operation">
                {{q.contract.operation.method}} {{q.contract.operation.template}}
                · {{q.contract.operation.source.file}}:{{q.contract.operation.source.line}}
                <div v-for="p in q.contract.operation.parameters" :key="p.in+p.name">
                  {{p.in}} · {{p.name}} {{p.type}} {{p.required?'必填':'可选'}} {{limits(p.constraints)}}
                </div>
              </div>
              <div v-for="(c,j) in q.contract.conflicts" :key="j" class="gap">
                {{gapText(c.reason)}} {{c.field||c.status||''}} {{c.expected?c.expected+' / '+c.observed:''}} · {{c.source.file}}:{{c.source.line}}
              </div>
              <div v-for="(g,j) in q.contract.gaps" :key="'g'+j" class="gap">{{gapText(g)}}</div>
            </div>
          </div>
          <details v-if="a.static_database_links?.length" data-testid="static-table-links">
            <summary>静态页面→API→数据库声明候选 · {{a.static_database_links.length}}</summary>
            <p>已定位事件的潜在调用链与 REST 表路径；没有证明网络调用、SQL 执行或数据库部署。</p>
            <div v-for="(l,i) in a.static_database_links" :key="i" class="frame">
              <b>{{l.table}}</b> · {{l.status==='candidate'?'唯一源码表声明匹配':l.status==='ambiguous'?'多份表定义待确认':'未找到数据库声明'}}<br/>
              <div v-if="l.callsite">调用 {{l.callsite.file}}:{{l.callsite.line}} · {{l.callsite.symbol}}</div>
              路径 {{l.source.file}}:{{l.source.line}} · {{l.source.symbol}}
              <details v-if="l.schema"><summary>{{l.schema.table}} · {{l.schema.declarations.length}} 项声明</summary>
                <div v-for="(d,j) in l.schema.declarations" :key="j">{{d.kind}} {{d.field||d.fields?.join(', ')||''}} · {{d.source.file}}:{{d.source.line}}</div>
              </details>
            </div>
          </details>
          <details v-if="a.component_flow" data-testid="component-flow">
            <summary>组件调用与条件 · {{a.component_flow.rules.length}} 条静态线索</summary>
            <p>调用栈可证明运行位置。下面的分支和调用关系由语法分析得到，执行路径及产品意图有待核实。</p>
            <div v-for="(fn,i) in a.component_flow.functions" :key="'f'+i">
              {{fn.basis==='runtime_frame'?'栈中函数':'潜在调用'}} · {{fn.source.symbol}} · {{fn.source.file}}:{{fn.source.line}}
            </div>
            <div v-for="(edge,i) in a.component_flow.calls" :key="'c'+i" class="frame">
              {{edge.caller.symbol}}:{{edge.caller.line}} → {{edge.callee.symbol}} · {{edge.callee.file}}:{{edge.callee.line}}
              <div v-for="(cond,j) in edge.conditions" :key="j">当 {{cond.condition}} {{cond.branch?'成立':'不成立'}}</div>
            </div>
            <div v-for="(rule,i) in a.component_flow.rules" :key="'r'+i" class="frame">
              {{rule.source.symbol}}:{{rule.source.line}} · {{rule.condition}} {{rule.branch===false?'不成立':''}} → {{rule.effect}}
            </div>
            <div v-for="g in a.component_flow.gaps" :key="g" class="gap">{{gapText(g)}}</div>
          </details>
        </article>
      </div>
    </template>
  </details>
</template>

<script setup lang="ts">
import {defineComponent, h, ref, watch} from 'vue'
import {api} from '../api'
import AtomicCandidates from './AtomicCandidates.vue'

const props=defineProps<{projectId:number; sessionId:string; revision:number; sourceId?:number; disabled:boolean}>()
const emit=defineEmits<{(e:'saved'):void}>()
const selected=ref<number[]>([]),sources=ref<any[]>([]),result=ref<any>(null),error=ref(''),busy=ref(false)
const contractStatus:Record<string,string>={candidate:'方法和路径匹配，契约待确认',conflict:'响应或请求与契约冲突',ambiguous:'多份契约匹配',unmatched:'缺少契约'}
const limits=(fields:Record<string,string>)=>Object.entries(fields||{}).map(([k,v])=>k+' '+v).join(' · ')
const gapText=(reason:string)=>({
  database_access_not_resolved:'未定位到明确绑定的数据库访问',inherited_handler_unresolved:'继承的处理方法需进一步核对',backend_flow_budget:'后端分析预算已用完',backend_call_depth:'更深后端调用未展开',condition_not_resolved:'条件表达式待解析',method_unresolved:'没有明确的方法声明',urlconf_unresolved:'未能解析路由引用',urlconf_dynamic:'动态路由或路径待核实',
  urlconf_missing:'路由表缺失',urlconf_cycle:'递归挂载或嵌套过深',python_not_parsed:'后端源码未解析',
  operation_not_found:'无匹配的 OpenAPI 操作',ambiguous_operation:'存在多个可能的操作，尚未绑定',
  invalid_contract:'接口契约解析失败',invalid_template:'不支持的路径模板',variable_server_prefix:'服务前缀不确定',
  unresolved_contract_reference:'引用无法在同一契约中解析',complex_schema_not_evaluated:'组合或正则约束尚未核对',
  non_json_contract:'非 JSON 契约尚未核对',query_shape_incomplete:'查询字段采集不完整',no_complete_response:'未收到完整响应',
  response_undeclared:'契约未声明响应',response_shape_incomplete:'响应字段采集不完整',missing_response_field:'缺少必填响应字段',
  missing_query_field:'缺少必填查询字段',undeclared_status:'未声明的状态码',response_type_mismatch:'响应类型不一致，声明与实测',
  enclosing_function_not_found:'运行位置未定位到函数',script_not_parsed:'源码未能解析',syntax_incomplete:'语法不完整',
  static_traversal_budget:'调用分析已达预算',call_depth_limit:'更深调用尚未展开',dynamic_dispatch:'动态调用目标未知',
  lazy_module_unconfirmed:'异步模块的最终调用待核实',
  local_not_authorized:'本地目录未授权或不可用',cache_missing:'缺少本地缓存，请先在项目中同步源码',
  script_digest_unmatched:'没有与运行脚本内容相符的版本',ambiguous_script:'多份相同脚本，无法确定来源',
  source_unavailable:'没有可读的项目源码',source_budget:'文件超过读取预算',trace_budget:'采集预算已用完',
  trace_unavailable:'缺少可信事件记录',source_map_missing:'缺少源码映射文件',invalid_source_map:'源码映射无法解析',
  nonlocal_source_map:'只解析本地映射',source_map_mismatch:'打包文件与映射不符',unmapped_segment:'这段代码没有映射',
  mapped_source_missing:'映射对应的原文件不可用',mapped_source_changed:'原文件和构建时内容不一致',
  invalid_coordinates:'行列位置无效',unsafe_file:'跳过不安全路径',unreadable:'文件无法读取',
  source_changed_or_binary:'文件有变化或不是文本'
} as Record<string,string>)[reason]||reason
const TraceFrame=defineComponent({
  props:{frame:{type:Object,required:true}},
  setup(p){
    return ()=>{
      const {runtime:r,source:s,gap}=p.frame
      const label=s ? '#'+s.source_id+' '+s.file+':'+s.line+':'+s.column : r.path+':'+r.line+':'+r.column
      return h('div',{class:'frame'},[
        h('div',r.symbol+' · '+label),
        s?h('small',{title:s.sha256},(s.commit?'Git '+s.commit.slice(0,12)+' · ':'')+'SHA256 '+s.sha256.slice(0,12)):null,
        s?.generated?h('div','来自构建映射 · '+s.generated.file+':'+r.line+':'+r.column):null,
        gap?h('div',{class:'gap'},gapText(gap)):null
      ])
    }
  }
})
let epoch=0
watch(()=>[props.projectId,props.sessionId],()=>{
  selected.value=props.sourceId?[props.sourceId]:[]
  sources.value=[];error.value='';result.value=null;busy.value=false;epoch++
},{immediate:true})
watch(()=>[props.revision,...selected.value],()=>{result.value=null;busy.value=false;epoch++})
async function toggle(e:Event){
  if(!(e.target as HTMLDetailsElement).open)return
  const session=props.sessionId
  try{
    const r=await api.requirementDiscovery(props.projectId,'sources')
    if(props.sessionId===session)sources.value=r.sources
  }catch(err:any){if(props.sessionId===session)error.value=err.message}
}
async function resolve(){
  const seq=++epoch
  busy.value=true;error.value='';result.value=null
  try{
    const r=await api.requirementDiscovery(props.projectId,'trace',{
      session_id:props.sessionId,revision:props.revision,source_ids:selected.value
    })
    if(epoch===seq)result.value=r
  }catch(err:any){if(epoch===seq)error.value=err.message}
  finally{if(epoch===seq)busy.value=false}
}
</script>

<style scoped>
.source-trace{margin:10px 0;font-size:13px;overflow-wrap:anywhere}
summary{cursor:pointer;font-weight:600}
.el-button{margin:8px 0}
.locations{max-height:310px;overflow:auto}
article{padding:8px 0;border-bottom:1px solid var(--el-border-color)}
.frame{margin:5px 0;padding-left:8px;border-left:2px solid var(--el-color-primary)}
.gap{color:var(--el-color-warning-dark-2)}
</style>
