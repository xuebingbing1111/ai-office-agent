<script setup lang="ts">
import {computed,ref,onMounted,onBeforeUnmount,nextTick} from 'vue'
import {ElMessage, ElMessageBox} from 'element-plus'
import {getHealth,getConversations,createConversation,deleteConversation,getMessages,getOutputs,getLatestRun,sendMessage,downloadUrl,getPendingApprovals,decideApproval,type Conversation,type ChatMessage,type OfficeEvent,type OutputFile,type Approval,type RunInfo} from './api'
// Vue 响应式状态：会话、消息、事件、成果和审批变化后自动刷新页面。
const conversations=ref<Conversation[]>([]),active=ref<Conversation|null>(null),messages=ref<ChatMessage[]>([]),events=ref<OfficeEvent[]>([]),outputs=ref<OutputFile[]>([]),pendingApprovals=ref<Approval[]>([])
const prompt=ref(''),files=ref<File[]>([]),busy=ref(false),streamingText=ref(''),uploadInput=ref<HTMLInputElement|null>(null),mode=ref<'demo'|'deepagents'>('demo'),activeRun=ref<RunInfo|null>(null)
let source:EventSource|null=null
async function refresh(){conversations.value=await getConversations()}
function closeStream(){source?.close();source=null}
// 打开会话时先关闭旧 SSE，再加载历史数据并建立当前会话事件流。
async function connectRunEvents(c:Conversation,runId?:string){
 closeStream()
 const suffix=runId?`?run_id=${encodeURIComponent(runId)}`:''
 source=new EventSource(`/api/conversations/${c.id}/events${suffix}`)
 source.addEventListener('office_event',async(e:MessageEvent)=>{
  const item=JSON.parse(e.data) as OfficeEvent
  if(runId && item.run_id!==runId)return
  // token 增量只更新聊天临时气泡，不作为独立业务事件展示，避免事件面板被 token 刷屏。
  if(item.event_type==='assistant_delta'){streamingText.value+=item.message;return}
  if(!events.value.some(x=>x.id===item.id))events.value.push(item)
  // 完整业务事件才进入执行时间线。
  if(item.event_type==='started')activeRun.value=await getLatestRun(c.id)
  if(item.event_type==='assistant_stream_start'){streamingText.value='';return}
  if(['completed','error','approval_required'].includes(item.event_type)){
   messages.value=await getMessages(c.id);outputs.value=await getOutputs(c.id);pendingApprovals.value=await getPendingApprovals(c.id)
   activeRun.value=await getLatestRun(c.id)
   streamingText.value=''
  }else{
   if(item.event_type==='agent_streaming' && !streamingText.value)streamingText.value=''
   outputs.value=await getOutputs(c.id);pendingApprovals.value=await getPendingApprovals(c.id)
  }
  await refresh()
 })
 source.onerror=()=>{
  // EventSource 会自动重连；服务端通过 Last-Event-ID 支持从断点续传。
 }
}
async function openConversation(c:Conversation){
 closeStream();active.value=c;streamingText.value='';messages.value=await getMessages(c.id);outputs.value=await getOutputs(c.id);pendingApprovals.value=await getPendingApprovals(c.id);events.value=[]
 activeRun.value=await getLatestRun(c.id)
 await connectRunEvents(c,activeRun.value?.id)
}
async function fresh(){closeStream();const conversation=await createConversation();await refresh();await openConversation(conversation)}
// 删除会话：确认后调接口，删的是当前会话时关闭事件流并切到剩余第一条或新建。
async function removeConversation(c:Conversation){
 try{
  await ElMessageBox.confirm(`确定删除会话「${c.title}」吗？消息、成果文件和 Agent 状态会一并删除，不可恢复。`,'删除会话',{type:'warning',confirmButtonText:'删除',cancelButtonText:'取消'})
 }catch{return}
 try{
  await deleteConversation(c.id)
  ElMessage.success('会话已删除')
  if(active.value?.id===c.id){
   closeStream();active.value=null;messages.value=[];events.value=[];outputs.value=[];pendingApprovals.value=[];streamingText.value=''
   const rest=(await getConversations()).filter(x=>x.id!==c.id)
   if(rest.length)await openConversation(rest[0]);else await fresh()
  }else{
   await refresh()
  }
 }catch(e:any){ElMessage.error(e?.response?.data?.detail||'删除失败，请稍后重试')}
}
// 把 interrupt payload 摊平成可读动作列表（工具名+目标文件），避免把整段 rows_json 甩给用户。
function approvalActions(a:Approval){
 const out:{name:string;file:string}[]=[]
 for(const it of (a.payload?.interrupts||[])){
  for(const req of (it?.action_requests||[])){
   const args=req.args||{}
   out.push({name:req.name||'未知工具',file:String(args.filename||args.title||'')})
  }
 }
 return out.length?out:[{name:'受保护操作',file:''}]
}
// 审批按钮由真实用户点击触发；前端只提交决定，后端负责恢复 Graph。
async function approvalAction(a:Approval,decision:'approve'|'reject'){if(!active.value)return;try{await decideApproval(active.value.id,a.id,decision,decision==='reject'?'用户拒绝本次文件生成操作':'');ElMessage.success(decision==='approve'?'已批准，Agent 将继续执行':'已拒绝，Agent 将调整任务');pendingApprovals.value=await getPendingApprovals(active.value.id)}catch(e:any){ElMessage.error(e?.response?.data?.detail||'审批提交失败')}}
function onFiles(e:Event){const el=e.target as HTMLInputElement;if(el.files)files.value.push(...Array.from(el.files));el.value=''}
// 发送任务时阻止重复点击，提交消息和文件后刷新当前会话数据。
async function send(){if(!active.value||!prompt.value.trim()||busy.value)return;busy.value=true;const p=prompt.value.trim();try{const result=await sendMessage(active.value.id,p,files.value);prompt.value='';files.value=[];events.value=[];streamingText.value='';activeRun.value={id:result.run_id,conversation_id:active.value.id,user_prompt:p,status:'queued',result_text:'',error_text:'',created_at:new Date().toISOString(),updated_at:new Date().toISOString()};await refresh();messages.value=await getMessages(active.value.id);await connectRunEvents(active.value,result.run_id);ElMessage.success('本轮任务已提交')}catch(e:any){ElMessage.error(e?.response?.data?.detail||'提交失败')}finally{busy.value=false}}
function time(s:string){return new Date(s).toLocaleString('zh-CN',{hour12:false})}
// 轻量 markdown 渲染：先转义 HTML 防注入，再白名单转换加粗/列表/标题；模型输出直接 v-html 必须走这一步。
function renderMarkdown(src:string){
 const esc=String(src||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
 const bold=(t:string)=>t.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>')
 let html='',inList=false,listTag=''
 for(const raw of esc.split('\n')){
  const line=raw.trim()
  const ordered=/^\d+[.、)]\s+/.test(line)
  if(/^[-*]\s+/.test(line)||ordered){
   const tag=ordered?'ol':'ul'
   if(!inList||listTag!==tag){if(inList)html+='</'+listTag+'>';html+='<'+tag+'>';inList=true;listTag=tag}
   html+='<li>'+bold(line.replace(/^([-*]|\d+[.、)])\s+/,''))+'</li>';continue
  }
  if(inList){html+='</'+listTag+'>';inList=false}
  if(/^###\s+/.test(line))html+='<h3>'+bold(line.slice(4))+'</h3>'
  else if(/^##\s+/.test(line))html+='<h2>'+bold(line.slice(3))+'</h2>'
  else if(/^#\s+/.test(line))html+='<h2>'+bold(line.slice(2))+'</h2>'
  else if(!line)html+='<div class="md-gap"></div>'
  else html+='<p>'+bold(line)+'</p>'
 }
 if(inList)html+='</ul>'
 return html
}
function eventLabel(t:string){const labels:Record<string,string>={started:'任务',planning_policy:'任务分析',assistant_stream_start:'模型',agent_streaming:'Agent',assistant_delta:'模型输出',agent_stream_closed:'Agent',node:'节点',tool_call:'工具调用',tool_result:'工具结果',tool_error:'工具失败',subagent_dispatch:'Subagent委派',validation:'成果验收',validation_error:'验收失败',completed:'任务完成',error:'执行失败',approval_required:'人工审批',upload:'文件上传',warning:'提示'};return labels[t]||t}
// 从文件名提取交付物类型，用于文件卡片的角标着色（docx/xlsx/pptx/pdf/csv）。
function fileKind(name:string){const m=name.toLowerCase().match(/\.(docx?|xlsx?|pptx?|pdf|csv|md|txt)$/);return m?m[1].replace(/^\./,'').toUpperCase():'FILE'}
// 事件筛选：默认"关键事件"折叠 node 等中间过程，避免时间线被框架内部节点刷屏。
const eventFilter=ref<'key'|'all'>('key'),eventsExpanded=ref(false)
const KEY_EVENTS=['started','planning_policy','tool_call','tool_result','tool_error','subagent_dispatch','validation','validation_error','completed','error','approval_required','upload','agent_finished','warning','pdf_detected']
const filteredEvents=computed(()=>{
 const list=eventFilter.value==='key'?events.value.filter(x=>KEY_EVENTS.includes(x.event_type)):events.value
 const recent=[...list].reverse()
 return eventsExpanded.value?recent:recent.slice(0,40)
})
const hiddenCount=computed(()=>{
 const total=eventFilter.value==='key'?events.value.filter(x=>KEY_EVENTS.includes(x.event_type)).length:events.value.length
 return Math.max(0,total-40)
})
function runStatusLabel(s?:string){const labels:Record<string,string>={queued:'排队中',running:'执行中',waiting_approval:'等待审批',completed:'已完成',failed:'失败'};return s?labels[s]||s:'暂无任务'}
// 页面启动：读取运行模式、会话列表，优先恢复最近一次会话。
onMounted(async()=>{try{const health=await getHealth();mode.value=health.mode}catch{}await refresh();if(conversations.value.length)await openConversation(conversations.value[0]);else await fresh()})
// 组件卸载时关闭 SSE，避免页面离开后仍保持无用连接。
onBeforeUnmount(closeStream)
</script>
<template>
<div class="app-shell">
 <aside class="sidebar"><div class="brand"><span class="brand-mark">AI</span><div><b>智办公 Agent</b><small>DEEP AGENTS 2.3.1</small></div></div><button class="new-chat" @click="fresh">＋ 新建会话</button><div class="side-label">历史会话</div><div class="side-list"><div v-for="c in conversations" :key="c.id" class="conversation" :class="{selected:active?.id===c.id}"><button class="conversation-open" @click="openConversation(c)">{{c.title}}</button><button class="conversation-delete" title="删除会话" @click.stop="removeConversation(c)">×</button></div></div><div class="side-tip">同一会话内连续交流，Agent 会恢复历史上下文与工作区。</div></aside>
 <main class="main" v-if="active"><header><div><b>AI Office Agent</b><span>复杂办公任务规划、专业协作与文件交付</span></div><span class="mode">{{mode==='deepagents'?'Deep Agents 实时模式':'Demo 模式（不调用模型）'}}</span></header>
 <div class="content"><section class="chat"><div class="chat-title"><h1>{{active.title}}</h1><p>可以连续追问、修改上一轮成果，或基于已有文件继续工作。</p></div>
 <div class="messages"><div v-if="!messages.length" class="empty"><div class="spark">✦</div><h2>今天有什么办公任务？</h2><p>例如：分析销售数据、生成报告，再把报告整理成 PPT。</p></div>
 <article v-for="m in messages" :key="m.id" class="message" :class="m.role"><div class="avatar">{{m.role==='user'?'我':'AI'}}</div><div class="bubble"><div class="role-label">{{m.role==='user'?'你':'智办公 Agent'}}</div><div class="md" v-html="renderMarkdown(m.content)"></div><small>{{time(m.created_at)}}</small></div></article><article v-if="streamingText" class="message assistant streaming"><div class="avatar">AI</div><div class="bubble"><div class="role-label">智办公 Agent · 正在生成</div><div class="md" v-html="renderMarkdown(streamingText)+'<span class=cursor>▍</span>'"></div></div></article></div>
 <div v-if="pendingApprovals.length" class="inline-approvals"><div v-for="a in pendingApprovals" :key="a.id" class="inline-approval"><div class="approval-head"><span class="approval-badge">需要你确认</span><span>Agent 准备执行 {{approvalActions(a).length}} 个受保护操作</span></div><div class="approval-body"><div v-for="(act,i) in approvalActions(a)" :key="i" class="approval-action"><b>{{act.name}}</b><span v-if="act.file" class="mono">{{act.file}}</span></div></div><div class="approval-foot"><button @click="approvalAction(a,'reject')">拒绝</button><button class="primary" @click="approvalAction(a,'approve')">批准执行</button></div></div></div>
 <div class="composer"><textarea v-model="prompt" placeholder="继续描述你的办公需求……（Ctrl + Enter 发送）" @keydown.ctrl.enter="send"/><div class="composer-foot"><button class="attach" @click="uploadInput?.click()">＋ 上传文件</button><input ref="uploadInput" type="file" hidden multiple accept=".pdf,.docx,.xlsx,.csv,.txt,.md" @change="onFiles"/><span>{{files.length ? `已选择 ${files.length} 个附件（不会显示在聊天记录中）` : '支持 PDF / DOCX / XLSX / CSV / TXT / MD'}}</span><button v-if="files.length" class="attach" @click="files=[]">清空附件</button><button class="send" :disabled="busy||!prompt.trim()" @click="send">{{busy?'提交中…':'发送任务 ↑'}}</button></div></div></section>
 <aside class="activity"><section class="panel event-panel"><h3>本轮执行过程 <small><select class="event-filter" v-model="eventFilter" @change="eventsExpanded=false"><option value="key">关键事件</option><option value="all">全部事件</option></select>{{events.length}} 条 · {{runStatusLabel(activeRun?.status)}}</small></h3><div class="event-scroll"><div v-if="!filteredEvents.length" class="muted">提交任务后显示本轮 Agent 规划、模型输出、工具调用、Subagent 协作和成果验收记录。</div><div v-for="ev in filteredEvents" :key="ev.id" class="event" :class="`event-${ev.event_type}`" :data-kind="ev.event_type"><i></i><div><b>{{ev.message}}</b><small>{{eventLabel(ev.event_type)}} · {{time(ev.created_at)}}</small></div></div></div><button v-if="hiddenCount" class="event-more" @click="eventsExpanded=!eventsExpanded">{{eventsExpanded?'收起更早事件':`展开更早 ${hiddenCount} 条`}}</button></section><section class="panel"><h3>交付成果 <small>{{outputs.length}} 个文件</small></h3><div v-if="!outputs.length" class="muted">生成的 Word、Excel、PPT 将显示在这里。</div><a v-for="f in outputs" :key="f.filename" class="file-card" :href="downloadUrl(active.id,f.filename)"><span class="file-badge" :class="fileKind(f.filename)">{{fileKind(f.filename)}}</span><span class="file-name">{{f.filename}}</span><small>{{(f.size/1024).toFixed(1)}} KB</small></a></section><section class="panel principle"><h3>连续对话机制</h3><p>conversation_id → LangGraph thread_id</p><p>审批通过后使用 Command(resume=...) 恢复同一执行线程。</p><p>SQLite Checkpointer 恢复 Agent 状态；独立工作区保存中间文件；StoreBackend 保存跨会话长期记忆；业务消息表负责前端展示。</p></section></aside></div></main>
</div>
</template>
