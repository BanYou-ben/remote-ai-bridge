<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { runAIDiagnosis, cancelAIDiagnosis, runAIChat, cancelAIChat, prepareNaturalConnect, confirmNaturalConnect, verifyNaturalConnect } from '../api/rab.js'

const props = defineProps({
  open: Boolean, profile: { type: Object, default: null },
  mode: { type: String, default: 'empty' }, step: { type: [Number, String], default: 1 },
  runtime: { type: Object, default: null },
  configured: { type: Boolean, default: null },
})
const emit = defineEmits(['close', 'refresh', 'settings', 'configuration-missing'])
const draft = ref('')
const routeMode = ref('auto')
const chatHistory = ref([])
const messages = ref([])
const conversation = ref(null)
const plan = ref(null)
const remaining = ref(0)
const cancelling = ref(false)
const pending = ref(null)
const verifyTarget = ref('')
const epoch = ref(0)
let countdown = null
let disposed = false
const profileName = computed(() => props.mode === 'connected' ? props.profile?.name || '' : '')
const runtimeState = computed(() => props.runtime?.profile_name === profileName.value ? props.runtime?.state || '' : '')
const localMode = computed(() => props.mode !== 'connected' || !profileName.value)
const context = computed(() => props.mode === 'setup' ? '添加服务器 · 步骤 ' + (props.step || 1) + ' / 4' : profileName.value || '尚未添加服务器')
const stepText = computed(() => ({
  1: '填写 SSH 地址、用户名与端口。默认 SSH 端口为 22，实际端口以服务器配置为准。此步骤不发送密码。',
  2: '请核对服务器 SSH 指纹与可信来源一致。未经确认不得继续；指纹变更时需重新核实。',
  3: '请先启动 Windows 本地 HTTP/Mixed 代理，再选择通过检测的本地回环端口。',
  4: 'SSH 密码仅用于此次首次认证；建立托管连接后使用独立 SSH 密钥。请只在添加服务器的密码字段输入。',
}[Number(props.step)] || '请按添加服务器的引导操作。'))
const greeting = computed(() => props.mode === 'setup' ? stepText.value : localMode.value
  ? '你好，我是 Remote AI 助手。这里可以了解如何添加服务器、配置本地代理和安全连接。使用帮助由本地规则提供，也支持普通 AI 聊天。'
  : '\u5df2\u7ed1\u5b9a\u5f53\u524d\u670d\u52a1\u5668 ' + profileName.value + '\u3002\u4f60\u53ef\u4ee5\u76f4\u63a5\u95ee\u666e\u901a\u95ee\u9898\uff0c\u81ea\u52a8\u6a21\u5f0f\u4f1a\u533a\u5206\u804a\u5929\u548c\u670d\u52a1\u5668\u8bca\u65ad\u3002')
const suggestions = computed(() => localMode.value
  ? props.mode === 'setup' ? ['默认端口是多少？', '密码会被保存吗？', '连接失败怎么办？'] : ['如何添加服务器？', '支持哪些系统？', '本地代理怎么启动？']
  : ['连接 ' + profileName.value, '运行全量诊断', '检查端口连通性', '查看系统负载', '排查连接卡顿'])

const verdictLabel = { fault: '故障证据', healthy: '已通过所引用范围', unknown: '证据不足' }
const statusLabel = { PASS: '通过', FAIL: '异常', SKIP: '未检查' }
const stateLabel = { READY: '运行中（连通性需核验）', STARTING: '启动中', CONNECTING: '连接中', DEGRADED: '状态异常', FAILED: '连接失败', STOPPING: '停止中', STOPPED: '已停止', UNSUPERVISED: '未监督' }
function append(item) {
  messages.value.push(item)
  nextTick(() => {
    const el = conversation.value
    if (el) el.scrollTop = el.scrollHeight
  })
}
function reply(text) { append({ type: 'reply', text }) }
function user(text) { append({ type: 'user', text }) }
function clearTimer() {
  if (countdown !== null) clearInterval(countdown)
  countdown = null
  remaining.value = 0
}
function revokeToken(token) {
  if (!token) return
  // Backend consumes a rejected confirmation and may return a validation error.
  // This is token cancellation only; it never starts a connection.
  void confirmNaturalConnect(token, false).catch(() => {})
}
function discardPlan(revoke = true) {
  const token = plan.value?.confirmation_token
  plan.value = null
  clearTimer()
  if (revoke) revokeToken(token)
}
function reset() {
  epoch.value++
  discardPlan()
  draft.value = ''
  messages.value = []
  chatHistory.value = []
  routeMode.value = 'auto'
  verifyTarget.value = ''
}
watch(() => [props.open, props.mode, props.profile?.name, props.profile?.ssh_target, props.profile?.remote_port, props.profile?.local_proxy_port, props.step], reset, { flush: 'sync' })
onBeforeUnmount(() => { disposed = true; reset() })
function close() { reset(); emit('close') }
function newConversation() { reset() }
function stillCurrent(startEpoch, target) {
  return !disposed && props.open && epoch.value === startEpoch && profileName.value === target
}
function containsSecret(text) {
  return /(?:password|passwd|api[ _-]?key|token|密码|密钥|令牌)\s*[:=：]\s*\S+|\bsk-[A-Za-z0-9_-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----/i.test(text)
}
function localAnswer(text) {
  if (/^(?:如何|怎么|怎样)?添加(?:第一台)?服务器[?？。]?$/.test(text)) return '点击「添加服务器」，填写 SSH 地址、用户名与端口；核对主机指纹，选择已启动并通过检测的 Windows 本地代理，最后在表单里输入一次性 SSH 密码。'
  if (/^(?:RAB|Remote AI Bridge|这个工具|本工具)?\s*支持(?:哪些系统|Windows|Linux)[?？。]?$/i.test(text)) return '本工具运行于 Windows，连接经过授权、可通过 SSH 访问的 Linux 服务器。它是 SSH 反向代理连接管理工具，不是 VPN 或任意公网中转服务。'
  if (/本地代理.*启动|代理.*开启|代理.*配置/.test(text)) return '请先自行启动 Windows 本地 HTTP/Mixed 代理，确认它监听回环地址（例如 127.0.0.1:7897，实际端口以你的代理为准），再在添加服务器过程中执行代理检测。RAB 不负责启动或安装第三方代理。'
  if (/默认.*端口|端口.*多少/.test(text)) return 'SSH 默认端口为 22；如果管理员修改过 SSH 监听端口，请使用实际端口。远程代理端口由 RAB 在回环地址上选择，和 SSH 端口不同。'
  if (/密码.*保存|密码.*安全|密码.*使用|密码.*发送/.test(text)) return '首次认证的 SSH 密码只用于当前 Bootstrap 请求，不会持久化、通过 API 返回或写入日志。建立托管连接后使用独立 SSH 密钥。不要在聊天区输入密码、密钥或令牌。'
  if (/连接失败怎么办|连接失败.*排查/.test(text)) return '先确认本地代理已启动、SSH 地址与端口正确、主机指纹已核验；选中已保存的服务器后，可在主页面运行诊断。AI 诊断是可选功能，可在 AI 模型设置中配置。'
  if (/指纹.*核验|如何.*指纹|指纹.*确认/.test(text)) return '与服务器管理员或其他可信渠道提供的 SSH 指纹核对一致后再确认。指纹不一致时停止操作，不要直接信任新的指纹。'
  return ''
}
function selectSuggestion(text) { draft.value = text }
function explicitDiagnostic(text) {
  const compact=text.replace(/\s+/g,'').replace(/[?\uff1f\u3002\uff01!]+$/,'').replace(/^(?:\u8bf7\u5e2e\u6211|\u8bf7|\u5e2e\u6211)/,'')
  if (/^(?:\u8fd0\u884c|\u5f00\u59cb|\u6267\u884c)?(?:\u5168\u91cf\u8bca\u65ad|\u670d\u52a1\u5668\u8bca\u65ad|\u8fde\u63a5\u8bca\u65ad)$/.test(compact)) return true
  if (/^(?:\u68c0\u67e5|\u67e5\u770b|\u68c0\u6d4b)(?:\u5f53\u524d)?(?:SSH\u914d\u7f6e|SSH\u8fde\u63a5|\u8fde\u63a5\u72b6\u6001|\u7aef\u53e3\u8fde\u901a\u6027|\u7cfb\u7edf\u8d1f\u8f7d|\u7cfb\u7edf\u8d44\u6e90|Linux\u670d\u52a1\u5668\u8d1f\u8f7d|\u670d\u52a1\u5668\u8d1f\u8f7d|\u672c\u5730\u4ee3\u7406|\u5185\u5b58|\u78c1\u76d8|CPU)$/i.test(compact)) return true
  return /^\u6392\u67e5(?:\u8fde\u63a5\u5361\u987f|\u8fde\u63a5\u5931\u8d25|\u8fde\u63a5\u5f02\u5e38)$/.test(compact)
}
function statusQuestion(text){
  return /^(?:\u8bf7)?(?:\u67e5\u770b|\u544a\u8bc9\u6211)?(?:\u5f53\u524d)?(?:\u8fde\u63a5\u72b6\u6001|\u670d\u52a1\u5668\u8fde\u63a5\u72b6\u6001|\u8fde\u4e0a\u4e86\u5417|\u5df2\u8fde\u63a5\u5417|\u8fde\u63a5\u6210\u529f\u4e86\u5417)[?\uff1f\u3002]?$/.test(text.replace(/\s+/g,''))
}
function answerStatus(text){
  user(text)
  if(!profileName.value){reply('\u5c1a\u672a\u9009\u62e9\u670d\u52a1\u5668\uff0c\u65e0\u6cd5\u6838\u5b9e\u8fde\u63a5\u72b6\u6001\u3002');return}
  const r=props.runtime
  if(!r||r.profile_name!==profileName.value){reply('\u5f53\u524d\u65e0\u6cd5\u83b7\u53d6\u8fd0\u884c\u72b6\u6001\uff0c\u8bf7\u5148\u5237\u65b0\u3002');return}
  const verified=r.state==='READY'&&r.runtime_present===true&&r.process_alive===true&&r.last_successful_probe_at&&!Number.isNaN(new Date(r.last_successful_probe_at).valueOf())
  if(verified)reply('\u6839\u636e\u5f53\u524d\u8fd0\u884c\u8bb0\u5f55\uff0c\u6700\u8fd1\u6838\u9a8c\u901a\u8fc7\u3002\u540e\u7eed\u8bf7\u6c42\u4ee5\u5b9e\u9645\u4e3a\u51c6\u3002')
  else reply('\u6839\u636e\u5f53\u524d\u8fd0\u884c\u8bb0\u5f55\uff1a'+(stateLabel[r.state]||'\u72b6\u6001\u672a\u77e5')+'\u3002\u672a\u786e\u8ba4\u5b8c\u6574\u94fe\u8def\u5065\u5eb7\u3002')
}
function mentionsProfile(text){
 const p=props.profile
 if(!p)return false
 const exact=token=>{
   if(!token||typeof token!=='string')return false
   const source=text.toLowerCase(), needle=token.toLowerCase()
   for(let i=source.indexOf(needle);i>=0;i=source.indexOf(needle,i+1)){
     const before=source[i-1], after=source[i+needle.length]
     if((!before||!/[A-Za-z0-9_.-]/.test(before))&&(!after||!/[A-Za-z0-9_.-]/.test(after)))return true
   }
   return false
 }
 const explicitContext=/\u670d\u52a1\u5668|\u4e3b\u673a|SSH\s*\u76ee\u6807|\u8fde\u63a5\u914d\u7f6e|\bprofile\b/i.test(text)
 if(p.ssh_target?.includes('@')&&exact(p.ssh_target))return true
 if(exact(p.host)&&(/[.:]/.test(p.host)||explicitContext))return true
 return exact(p.name)&&(text.trim()===p.name||explicitContext||/[-_.]/.test(p.name))
}
function requireConfiguration(){
 if(props.configured===true)return true
 reply('\u5c1a\u672a\u914d\u7f6e AI \u6a21\u578b\u3002\u8bf7\u5148\u6253\u5f00 AI \u6a21\u578b\u8bbe\u7f6e\uff0c\u4e4b\u540e\u518d\u63d0\u95ee\u3002\u672a\u53d1\u9001\u6a21\u578b\u8bf7\u6c42\u3002')
 return false
}
async function submit() {
 const text=draft.value.trim()
 if(!props.open||pending.value||cancelling.value||!text||plan.value)return
 if(text.length>2000){reply('\u95ee\u9898\u8bf7\u63a7\u5236\u5728 2000 \u5b57\u7b26\u4ee5\u5185\uff0c\u672a\u53d1\u9001\u3002');return}
 draft.value=''
 if(containsSecret(text)){reply('\u8bf7\u52ff\u5728\u5bf9\u8bdd\u4e2d\u586b\u5199\u5bc6\u7801\u3001API Key \u6216\u4ee4\u724c\u3002\u8be5\u5185\u5bb9\u672a\u53d1\u9001\u3002');return}
 if(statusQuestion(text)){answerStatus(text);return}
 if(routeMode.value==='auto'){
   const answer=localAnswer(text)
   if(answer){user(text);reply(answer);return}
 }
 if(routeMode.value!=='chat'){
   const match=text.match(/^\s*(?:\u8bf7\s*)?(?:\u8fde\u63a5\u5230|\u8fde\u63a5|\u542f\u52a8\u8fde\u63a5|connect\s+)\s*(\S+)\s*$/i)
   if(match&&!/(?:\u662f\u4ec0\u4e48|\u4ec0\u4e48\u610f\u601d|\u600e\u4e48\u7406\u89e3|\u539f\u7406|[?\uff1f])/.test(text)){
     if(!profileName.value||match[1]!==profileName.value){reply('\u8fde\u63a5\u8bf7\u6c42\u5fc5\u987b\u4e0e\u5f53\u524d\u9009\u4e2d\u670d\u52a1\u5668\u4e00\u81f4\u3002\u8bf7\u5148\u9009\u62e9\u76ee\u6807\u670d\u52a1\u5668\u3002');return}
     user('\u8fde\u63a5 '+profileName.value);await prepare(profileName.value);return
   }
   if(/^(?:\u8bf7\s*)?(?:\u8fde\u63a5\u5230|\u542f\u52a8\u8fde\u63a5|connect\s+)/i.test(text)){
     reply('\u8bf7\u5148\u9009\u62e9\u76ee\u6807\u670d\u52a1\u5668\uff0c\u5e76\u4f7f\u7528\u660e\u786e\u7684\u8fde\u63a5\u6307\u4ee4\u3002');return
   }
   if(routeMode.value==='diagnosis'||explicitDiagnostic(text)){
     if(!profileName.value){reply('\u670d\u52a1\u5668\u8bca\u65ad\u9700\u8981\u5148\u9009\u62e9\u670d\u52a1\u5668\u3002');return}
     if(!requireConfiguration())return
     if(text.length>500){reply('\u8bca\u65ad\u95ee\u9898\u8bf7\u63a7\u5236\u5728 500 \u5b57\u7b26\u4ee5\u5185\uff0c\u672a\u53d1\u9001\u3002');return}
     user(text);await runDiagnosis(text);return
   }
   if(/\u5f53\u524d\u670d\u52a1\u5668|\u6211\u7684\u670d\u52a1\u5668|\u8fd9\u53f0\u670d\u52a1\u5668|\u8fde\u4e0d\u4e0a|\u8fde\u63a5\u5931\u8d25|\u4e3a\u4ec0\u4e48\u8fde\u63a5/.test(text)||mentionsProfile(text)){
     reply('\u4f60\u662f\u60f3\u54a8\u8be2\u6982\u5ff5\uff0c\u8fd8\u662f\u8bca\u65ad\u5f53\u524d\u670d\u52a1\u5668\uff1f\u8bf7\u9009\u62e9\u300c\u666e\u901a\u804a\u5929\u300d\u6216\u300c\u670d\u52a1\u5668\u8bca\u65ad\u300d\u518d\u53d1\u9001\u3002\u672a\u8c03\u7528\u6a21\u578b\u6216\u5de5\u5177\u3002');return
   }
 }
 if(routeMode.value==='chat' && (explicitDiagnostic(text)||/(?:\u5f53\u524d|\u6211\u7684|\u8fd9\u53f0)\u670d\u52a1\u5668|(?:\u5f53\u524d|\u6211\u7684|\u8fd9\u6761)\u8fde\u63a5/.test(text))){
   reply('\u666e\u901a\u804a\u5929\u65e0\u6cd5\u6838\u9a8c\u6b64\u670d\u52a1\u5668\u5b9e\u9645\u72b6\u6001\uff0c\u8bf7\u9009\u62e9\u670d\u52a1\u5668\u8bca\u65ad\u6216\u4f7f\u7528\u672c\u5730\u5237\u65b0\u3002');return
 }
 if(mentionsProfile(text)){reply('\u666e\u901a\u804a\u5929\u4e0d\u53d1\u9001\u5177\u4f53\u670d\u52a1\u5668\u6807\u8bc6\u3002\u8bf7\u53bb\u9664\u8be5\u6807\u8bc6\u6216\u9009\u62e9\u670d\u52a1\u5668\u8bca\u65ad\u3002');return}
 if(!requireConfiguration())return
 user(text);await runChat(text)
}
async function prepare(target) {
  if (!target || pending.value) return
  const stamp = epoch.value
  pending.value = { target, kind: 'prepare', stamp }
  try {
    const value = await prepareNaturalConnect('connect ' + target)
    if (!stillCurrent(stamp, target)) { revokeToken(value?.confirmation_token); return }
    if (value?.profile_name !== target || !value.confirmation_token) {
      revokeToken(value?.confirmation_token)
      reply('返回的连接请求与当前服务器不一致，未执行连接。')
      return
    }
    const seconds = Math.min(60, Number(value.expires_in_seconds) || 60)
    if (seconds <= 0) { revokeToken(value.confirmation_token); reply('连接确认已过期，请重新准备。'); return }
    plan.value = { ...value, expiresAt: Date.now() + seconds * 1000 }
    remaining.value = seconds
    countdown = setInterval(() => {
      if (!plan.value) { clearTimer(); return }
      remaining.value = Math.max(0, Math.ceil((plan.value.expiresAt - Date.now()) / 1000))
      if (!remaining.value) { discardPlan(); reply('连接确认已过期，未执行连接。') }
    }, 250)
  } catch {
    if (stillCurrent(stamp, target)) reply('无法准备连接请求，请检查当前服务器配置后重试。')
  } finally { pending.value = null }
}
function cancelConnection() {
  if (!plan.value) return
  discardPlan()
  reply('已取消连接确认，未发起连接。')
}
async function confirmConnection() {
  if (pending.value || !plan.value || plan.value.profile_name !== profileName.value) return
  if (plan.value.expiresAt <= Date.now()) { discardPlan(); reply('连接确认已过期，未执行连接。'); return }
  const target = profileName.value
  const stamp = epoch.value
  const token = plan.value.confirmation_token
  discardPlan(false)
  pending.value = { target, kind: 'connect', stamp }
  try {
    const result = await confirmNaturalConnect(token, true)
    if (!disposed) emit('refresh')
    if (!stillCurrent(stamp, target)) return
    if (result?.profile_name !== target || result.status === 'failed') {
      reply('未确认连接成功，请检查该服务器的实际运行状态。')
      return
    }
    verifyTarget.value = target
    reply('已发起连接，尚未确认连接成功。请核验连接。')
  } catch (error) {
    if (!disposed) emit('refresh')
    if (!stillCurrent(stamp, target)) return
    if (error?.details?.outcome_unknown) {
      verifyTarget.value = target
      reply('连接请求结果未知，后台可能仍在执行。请先核验连接，不要直接重试。')
    } else reply('连接确认失败，请检查实际状态后重新准备。')
  } finally { pending.value = null }
}
async function verifyConnection() {
  const target = profileName.value
  if (pending.value || !target || verifyTarget.value !== target) return
  const stamp = epoch.value
  pending.value = { target, kind: 'verify', stamp }
  try {
    const result = await verifyNaturalConnect(target)
    if (!disposed) emit('refresh')
    if (!stillCurrent(stamp, target)) return
    if (result?.profile_name !== target) { reply('返回的核验结果与当前服务器不一致。'); return }
    reply(result.status === 'connected' ? '连接成功：运行状态及连通性检查均通过。' : '尚未确认连接成功。请查看运行状态与诊断结果。')
  } catch {
    if (stillCurrent(stamp, target)) reply('暂时无法完成连接核验，请稍后重新检测。')
  } finally { pending.value = null }
}
async function stopRequest() {
  const attempt = pending.value
  if (!attempt || !['diagnosis','chat'].includes(attempt.kind) || attempt.stopRequested || cancelling.value || attempt.stamp !== epoch.value) return
  attempt.stopRequested = true
  cancelling.value = true
  try {
    const result = attempt.kind==='chat' ? await cancelAIChat({request_id:attempt.requestId}) : await cancelAIDiagnosis(attempt.target, {request_id:attempt.requestId})
    if (stillCurrent(attempt.stamp,attempt.target)) reply(result.cancelled
      ? '\u5df2\u8bf7\u6c42\u505c\u6b62\u540e\u7eed\u8c03\u7528\uff0c\u5f53\u524d\u8bf7\u6c42\u53ef\u80fd\u4ecd\u5728\u5b8c\u6210\u5e76\u5df2\u4ea7\u751f\u8d39\u7528\u3002'
      : '\u672a\u786e\u8ba4\u505c\u6b62\uff0c\u539f\u8bf7\u6c42\u53ef\u80fd\u5df2\u7ed3\u675f\u3002\u4e0d\u81ea\u52a8\u91cd\u8bd5\u3002')
  } catch {
    if (stillCurrent(attempt.stamp,attempt.target)) reply('\u505c\u6b62\u8bf7\u6c42\u672a\u786e\u8ba4\uff0c\u540e\u53f0\u53ef\u80fd\u4ecd\u5728\u6267\u884c\u5e76\u4ea7\u751f\u8d39\u7528\u3002')
  } finally { cancelling.value = false }
}
function boundedHistory(question){
  const history=chatHistory.value.slice(-12).map(item=>({role:item.role,content:item.content}))
  while(history.length && question.length+history.reduce((total,item)=>total+item.content.length,0)>6000)history.splice(0,2)
  return history
}
function rememberChat(question,answer){
  chatHistory.value=[...chatHistory.value,{role:'user',content:question},{role:'assistant',content:answer}].slice(-12)
  while(chatHistory.value.length&&chatHistory.value.reduce((n,item)=>n+item.content.length,0)>6000)chatHistory.value.splice(0,2)
}
function chatError(code){
  const labels={
    AI_CHAT_CANCELLED:'\u804a\u5929\u5df2\u505c\u6b62\uff0c\u6ca1\u6709\u8bb0\u5165\u6b64\u8f6e\u5386\u53f2\u3002',
    AI_CHAT_BUSY:'AI \u6b63\u5728\u5904\u7406\u5176\u4ed6\u8bf7\u6c42\uff0c\u8bf7\u7a0d\u540e\u624b\u52a8\u53d1\u9001\u3002',
    AI_KEY_NOT_CONFIGURED:'\u5c1a\u672a\u914d\u7f6e AI \u6a21\u578b\uff0c\u8bf7\u6253\u5f00 AI \u6a21\u578b\u8bbe\u7f6e\u3002',
    AI_CHAT_UNSAFE_INPUT:'\u95ee\u9898\u4e2d\u5305\u542b\u4e0d\u9002\u5408\u53d1\u9001\u7684\u4fe1\u606f\uff0c\u8bf7\u5220\u9664\u654f\u611f\u5185\u5bb9\u3002',
    AI_CHAT_TIMEOUT:'\u804a\u5929\u8bf7\u6c42\u8d85\u65f6\uff0c\u53ef\u80fd\u5df2\u4ea7\u751f\u8d39\u7528\u3002\u4e0d\u4f1a\u81ea\u52a8\u91cd\u8bd5\u3002',
    AI_CHAT_PROVIDER_ERROR:'\u6a21\u578b\u670d\u52a1\u8fd4\u56de\u9519\u8bef\uff0c\u8bf7\u68c0\u67e5\u914d\u7f6e\u6216\u7a0d\u540e\u624b\u52a8\u53d1\u9001\u3002',
    AI_CHAT_INVALID_RESPONSE:'\u6a21\u578b\u672a\u8fd4\u56de\u53ef\u7528\u56de\u7b54\uff0c\u672c\u8f6e\u4e0d\u8bb0\u5165\u5386\u53f2\u3002',
  }
  append({type:'chat-error',text:labels[code]||'\u666e\u901a\u804a\u5929\u6682\u65f6\u4e0d\u53ef\u7528\uff0c\u4e0d\u4f1a\u81ea\u52a8\u91cd\u8bd5\u3002'})
}
async function runChat(question){
 if(!props.open||pending.value||cancelling.value||props.configured!==true||!question.trim())return
 const target=profileName.value,stamp=epoch.value,requestId=globalThis.crypto?.randomUUID?.()
 if(!requestId){chatError('AI_CHAT_INVALID_INPUT');return}
 pending.value={target,kind:'chat',stamp,requestId,stopRequested:false}
 const attempt=pending.value
 try{
   const result=await runAIChat({request_id:requestId,question,history:boundedHistory(question)})
   if(attempt.stopRequested||!stillCurrent(stamp,target))return
   if(result?.request_id!==requestId){chatError('AI_CHAT_INVALID_RESPONSE');return}
   if(result.status==='completed'&&typeof result.answer==='string'&&result.answer.trim()){
     const answer=result.answer.trim()
     append({type:'chat-answer',text:answer})
     rememberChat(question,answer)
   }else{
     if(result.error_code==='AI_KEY_NOT_CONFIGURED')emit('configuration-missing')
     chatError(result.error_code||'AI_CHAT_INVALID_RESPONSE')
   }
 }catch(error){
   if(attempt.stopRequested||!stillCurrent(stamp,target))return
   if(error?.code==='AI_KEY_NOT_CONFIGURED'||error?.code==='AI_SETTINGS_UNAVAILABLE')emit('configuration-missing')
   chatError(error?.details?.outcome_unknown?'AI_CHAT_TIMEOUT':error?.code)
 }finally{pending.value=null}
}
async function runDiagnosis(question) {
  const target = profileName.value
  if (!props.open || !target || localMode.value || pending.value || cancelling.value || props.configured !== true || !question.trim()) return
  const stamp = epoch.value
  // Secure localhost supports crypto.randomUUID; no generated ID is ever reused.
  const requestId = globalThis.crypto?.randomUUID?.()
  if (!requestId) { reply('\u65e0\u6cd5\u5206\u914d\u8bf7\u6c42\u7f16\u53f7\uff0c\u8bca\u65ad\u672a\u53d1\u9001\u3002'); return }
  pending.value = { target, kind: 'diagnosis', stamp, requestId, stopRequested: false }
  const attempt = pending.value
  try {
    const result = await runAIDiagnosis(target, { question, request_id: requestId })
    if (!attempt.stopRequested && stillCurrent(stamp, target)) append({ type: 'result', target, result })
  } catch (error) {
    if (error?.code === 'AI_KEY_NOT_CONFIGURED' || error?.code === 'AI_SETTINGS_UNAVAILABLE') {
      if (!disposed) emit('configuration-missing')
    }
    if (!attempt.stopRequested && stillCurrent(stamp, target)) reply(error?.code === 'AI_KEY_NOT_CONFIGURED'
      ? '\u5c1a\u672a\u914d\u7f6e AI \u6a21\u578b\uff0c\u8bf7\u6253\u5f00 AI \u6a21\u578b\u8bbe\u7f6e\u3002'
      : error?.details?.outcome_unknown
      ? 'AI \u8bca\u65ad\u7ed3\u679c\u672a\u77e5\uff0c\u53ef\u80fd\u4ecd\u5728\u6267\u884c\u5e76\u4ea7\u751f\u8d39\u7528\u3002\u4e0d\u4f1a\u81ea\u52a8\u91cd\u8bd5\u3002'
      : 'AI \u8bca\u65ad\u6682\u4e0d\u53ef\u7528\u3002\u53ef\u4f7f\u7528\u4e3b\u9875\u7684\u300c\u8fd0\u884c\u8bca\u65ad\u300d\u7ee7\u7eed\u6392\u67e5\u3002')
  } finally { pending.value = null }
}
const pendingLabel = computed(() => pending.value?.stopRequested ? '\u6b63\u5728\u505c\u6b62\u7b49\u5f85\uff0c\u5f53\u524d\u8bf7\u6c42\u53ef\u80fd\u4ecd\u5728\u5b8c\u6210\u3002' : pending.value?.stamp !== epoch.value
  ? '上一请求仍在处理，不会自动重试。'
  : ({ prepare: '正在准备连接确认…', connect: '正在提交已确认的连接请求…', verify: '正在核验连接…', diagnosis: '正在调用诊断工具与模型…', chat: '正在等待聊天回答…' }[pending.value?.kind] || ''))
</script>

<template>
  <aside v-show="open" class="desktop-ai-drawer" aria-label="Remote AI 助手">
    <header class="desktop-ai-header">
      <div class="desktop-ai-avatar" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="5" y="7" width="14" height="12" rx="4"/><path d="M12 3v4M9 12h.01M15 12h.01M9.5 16h5M3 12v3M21 12v3" stroke-linecap="round"/></svg>
      </div>
      <div class="desktop-ai-heading"><strong>Remote AI 助手</strong>
        <span data-test="drawer-context">当前会话：{{ context }}</span>
      </div>
      <button type="button" class="desktop-ai-icon" title="新对话" aria-label="新对话" data-test="drawer-new" @click="newConversation">
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M10 4v12M4 10h12" stroke-linecap="round"/></svg>
      </button>
      <button type="button" class="desktop-ai-icon" title="收起助手" aria-label="收起助手" data-test="drawer-close" @click="close">
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="m6 6 8 8m0-8-8 8" stroke-linecap="round"/></svg>
      </button>
    </header>
    <div class="desktop-ai-body" ref="conversation" aria-live="polite">
      <div class="desktop-ai-source">{{ localMode ? '使用帮助 · 本地规则' : '当前服务器 · 按需诊断' }}</div>
      <div v-if="!localMode && runtimeState" class="desktop-ai-state"><span>运行状态</span><strong>{{ stateLabel[runtimeState] || '未知' }}</strong></div>
      <div class="desktop-ai-reply">{{ greeting }}</div>
      <template v-for="(message, index) in messages" :key="index">
        <div v-if="message.type === 'user'" class="desktop-ai-user">{{ message.text }}</div>
        <div v-else-if="message.type === 'reply'" class="desktop-ai-reply">{{ message.text }}</div>
        <div v-else-if="message.type === 'chat-answer'" class="desktop-ai-reply desktop-ai-chat-message" data-test="drawer-chat-answer">{{ message.text }}</div>
        <div v-else-if="message.type === 'chat-error'" class="desktop-ai-reply desktop-ai-chat-message" data-test="drawer-chat-error" role="status">{{ message.text }}</div>
        <article v-else-if="message.type === 'result'" class="desktop-ai-result" data-test="drawer-result">
          <div class="desktop-ai-result-heading"><strong>{{ message.target }} · {{ message.result.status === 'partial' ? '基础诊断 · AI报告未完成' : 'AI 诊断' }}</strong><span v-if="message.result.status !== 'partial'">{{ message.result.status === 'completed' ? '完成' : '未完成' }}</span></div>
          <p v-if="message.result.status === 'partial'" data-test="drawer-partial">仅基于已完成的检测，未获得完整模型报告。以下为检测结果和基础排查提示，不是模型结论，不会自动修复。</p>
          <p v-if="message.result.error_code">{{ message.result.error_code }}</p>
          <p v-if="message.result.status !== 'completed'">未获得完整诊断。可使用主页面的「运行诊断」继续排查。</p>
          <template v-if="message.result.diagnosis">
            <p>{{ verdictLabel[message.result.diagnosis.verdict] || '证据不足' }} · {{ message.result.diagnosis.stage }}</p>
            <p>{{ message.result.diagnosis.summary }}</p>
            <small v-if="message.result.status === 'completed'">以下为模型分析建议，需结合证据判断。</small>
            <small v-else-if="message.result.status === 'partial'">以下为基础排查提示，仅供手动排查。</small>
            <ul v-if="message.result.diagnosis.possible_causes?.length"><li v-for="(item,i) in message.result.diagnosis.possible_causes" :key="i">{{ item }}</li></ul>
            <h4 v-if="message.result.diagnosis.recommended_actions?.length">{{ message.result.status === 'partial' ? '基础排查建议' : '建议操作' }}</h4>
            <ul><li v-for="(item,i) in message.result.diagnosis.recommended_actions || []" :key="i">{{ item }}</li></ul>
            <p v-if="message.result.diagnosis.evidence_ids?.length" class="desktop-ai-evidence">引用证据：{{ message.result.diagnosis.evidence_ids.join('、') }}</p>
          </template>
          <template v-if="message.result.tools?.length"><h4>实际工具记录</h4><div v-for="(tool,i) in message.result.tools" :key="i" class="desktop-ai-tool"><span>{{ tool.name }}</span><span :class="tool.ok ? 'pass' : 'fail'">{{ tool.ok ? '执行成功' : '执行失败' }}</span></div></template>
          <template v-if="message.result.evidence?.length"><h4>检查证据</h4><div v-for="item in message.result.evidence" :key="item.id" class="desktop-ai-tool"><span>{{ item.id }}</span><span v-if="item.observed_statuses?.length > 1" data-test="drawer-evidence-conflict">证据冲突 / 需复核 ({{ item.observed_statuses.join(' / ') }}) · 最后：{{ item.status }}</span><span v-else :class="item.status === 'PASS' ? 'pass' : item.status === 'FAIL' ? 'fail' : ''">{{ statusLabel[item.status] || '未知' }}<template v-if="['PASS','FAIL','SKIP'].includes(item.status)"> ({{ item.status }})</template></span></div></template>
        </article>
      </template>
      <div v-if="pending" class="desktop-ai-progress" data-test="drawer-pending" role="status"><span class="desktop-ai-spinner" aria-hidden="true"></span>{{ pendingLabel }}</div>
      <button v-if="pending?.kind === 'diagnosis' && pending.stamp === epoch && !pending.stopRequested" type="button" class="desktop-ai-secondary" data-test="drawer-ai-stop" :disabled="cancelling" @click="stopRequest">停止诊断</button>
      <button v-if="pending?.kind === 'chat' && pending.stamp === epoch && !pending.stopRequested" type="button" class="desktop-ai-secondary" data-test="drawer-chat-stop" :disabled="cancelling" @click="stopRequest">停止聊天</button>
      <button v-if="configured !== true" type="button" class="desktop-ai-secondary" data-test="drawer-ai-settings" @click="emit('settings')">AI 模型设置</button>
      <div v-if="plan" class="desktop-ai-confirm">
        <strong>确认连接 {{ plan.profile_name }}</strong><p>{{ plan.ssh_target }} · 远程端口 {{ plan.remote_port }}</p>
        <small>一次性确认，{{ remaining }} 秒内有效。确认前不会发起连接。</small>
        <div class="desktop-ai-actions"><button type="button" class="desktop-ai-secondary" data-test="drawer-connect-cancel" @click="cancelConnection">取消</button>
          <button type="button" class="desktop-ai-primary" data-test="drawer-connect-confirm" :disabled="!!pending || remaining <= 0" @click="confirmConnection">确认连接</button></div>
      </div>
      <button v-if="verifyTarget === profileName && verifyTarget" type="button" class="desktop-ai-secondary desktop-ai-verify" data-test="drawer-connect-verify" :disabled="!!pending" @click="verifyConnection">核验连接</button>

    </div>
    <div class="desktop-ai-bottom">
      <div class="desktop-ai-mode"><label>对话模式 <select v-model="routeMode" data-test="drawer-mode" :disabled="!!pending || cancelling || !!plan"><option value="auto">自动</option><option value="chat">普通聊天</option><option value="diagnosis">服务器诊断</option></select></label></div>
      <div class="desktop-ai-shortcuts"><span>{{ localMode ? '常见问题' : '快捷指令' }}</span>
        <button v-for="item in suggestions" :key="item" type="button" class="desktop-ai-suggest" data-test="drawer-suggest" :disabled="!!pending || cancelling || !!plan" @click="selectSuggestion(item)">{{ item }}</button>
      </div>
      <form class="desktop-ai-compose" @submit.prevent="submit">
        <input v-model="draft" data-test="drawer-input" aria-label="输入问题" maxlength="2000" :placeholder="localMode ? '输入问题…' : '聊天、诊断或连接…'" :disabled="!!pending || cancelling || !!plan" />
        <button type="submit" data-test="drawer-send" class="desktop-ai-send" aria-label="发送" :disabled="!draft.trim() || !!pending || cancelling || !!plan"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M10 15V5m-4 4 4-4 4 4" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
      </form>
      <small>不要在对话中填写密码或密钥</small>
    </div>
  </aside>
</template>

<style scoped>
.desktop-ai-drawer{display:flex;flex-direction:column;width:100%;height:100%;min-height:0;min-width:0;background:#fff;border-left:1px solid #e5e7eb;color:#1f2937;font-size:14px;box-sizing:border-box}
.desktop-ai-header{display:flex;align-items:center;gap:9px;padding:18px 16px;border-bottom:1px solid #eef0f3;flex:none;min-width:0}
.desktop-ai-avatar{width:34px;height:34px;border-radius:10px;background:linear-gradient(145deg,#597df8,#7753e9);color:#fff;display:grid;place-items:center;flex:none}
.desktop-ai-avatar svg{width:22px;height:22px}
.desktop-ai-heading{display:grid;gap:3px;min-width:0;flex:1}
.desktop-ai-heading strong{font-size:14px;line-height:1.3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.desktop-ai-heading span{font-size:11px;color:#6b7280;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.desktop-ai-icon{border:0;background:transparent;color:#6b7280;display:grid;place-items:center;width:28px;height:28px;border-radius:7px;flex:none;cursor:pointer;padding:4px}
.desktop-ai-icon:hover{background:#f1f5f9;color:#2563eb}
.desktop-ai-icon svg{width:18px;height:18px}
.desktop-ai-body{overflow:auto;flex:1;min-height:0;display:flex;flex-direction:column;align-items:stretch;gap:12px;padding:17px 16px}
.desktop-ai-source{font-size:11px;color:#6b7280}
.desktop-ai-state{display:flex;justify-content:space-between;gap:6px;font-size:12px;color:#6b7280;background:#f6f8fb;border-radius:8px;padding:8px 10px}
.desktop-ai-state strong{font-weight:500;color:#374151;text-align:right}
.desktop-ai-reply,.desktop-ai-user,.desktop-ai-result,.desktop-ai-confirm{font-size:13px;line-height:1.6;padding:11px 12px;border-radius:9px;overflow-wrap:anywhere}
.desktop-ai-reply{align-self:flex-start;background:#f7f9fc;border-left:3px solid #2563eb}
.desktop-ai-user{align-self:flex-end;max-width:90%;background:#e9effe;color:#244c93}
.desktop-ai-result,.desktop-ai-confirm{border:1px solid #e5e7eb;background:#fff}
.desktop-ai-result{border-left:3px solid #2563eb}
.desktop-ai-result-heading{display:flex;justify-content:space-between;gap:8px;font-size:12px}
.desktop-ai-result-heading span,.desktop-ai-result small{color:#6b7280}
.desktop-ai-result p,.desktop-ai-confirm p{margin:6px 0;color:#4b5563}
.desktop-ai-result ul{padding-left:17px;margin:6px 0}
.desktop-ai-result h4{font-size:12px;margin:12px 0 5px;font-weight:600}
.desktop-ai-evidence{font-size:11px;color:#6b7280}
.desktop-ai-tool{display:flex;justify-content:space-between;gap:5px;font-size:11px;padding:7px 8px;background:#f5f7fa;border-radius:5px;margin-top:4px}
.desktop-ai-tool span:last-child{white-space:nowrap;color:#6b7280}.desktop-ai-tool .pass{color:#047857!important}.desktop-ai-tool .fail{color:#b91c1c!important}
.desktop-ai-progress{display:flex;gap:8px;align-items:center;padding:10px;background:#eff6ff;border-radius:8px;color:#305ea8;font-size:12px;line-height:1.5}
.desktop-ai-spinner{width:13px;height:13px;border:2px solid #9dbdff;border-top-color:#2563eb;border-radius:50%;animation:desktop-ai-spin .9s linear infinite;flex:none}
@keyframes desktop-ai-spin{to{transform:rotate(360deg)}}
.desktop-ai-confirm small,.desktop-ai-bottom small{font-size:11px;color:#6b7280}
.desktop-ai-actions{display:flex;gap:7px;margin-top:10px;justify-content:flex-end}
.desktop-ai-secondary,.desktop-ai-primary{height:34px;border-radius:7px;padding:0 11px;font-size:12px;cursor:pointer}
.desktop-ai-secondary{background:#fff;border:1px solid #dce2eb;color:#374151}.desktop-ai-primary{background:#2563eb;border:1px solid #2563eb;color:#fff}
.desktop-ai-primary:hover,.desktop-ai-send:hover{background:#1d4ed8}
.desktop-ai-secondary:hover,.desktop-ai-suggest:hover{border-color:#b8c9e8;background:#f3f7ff}
.desktop-ai-verify{align-self:flex-start}
.desktop-ai-confirm label{font-size:12px;display:grid;gap:5px;margin-top:8px;color:#374151}
.desktop-ai-key{width:100%;min-width:0;height:34px;border:1px solid #dce2eb;border-radius:7px;padding:0 8px;box-sizing:border-box}
.desktop-ai-confirm .desktop-ai-consent{display:flex;align-items:flex-start;gap:6px;font-size:11px;line-height:1.5}
.desktop-ai-consent input{width:auto;min-width:auto;margin-top:2px;accent-color:#2563eb}
.desktop-ai-question{background:#f6f8fb;border-radius:6px;padding:6px;overflow-wrap:anywhere}
.desktop-ai-bottom{flex:none;padding:10px 16px 13px;border-top:1px solid #eef0f3}
.desktop-ai-shortcuts{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:10px}
.desktop-ai-shortcuts>span{width:100%;font-size:11px;color:#6b7280;margin-bottom:2px}
.desktop-ai-suggest{min-width:0;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;border:1px solid #e5e7eb;background:#fff;border-radius:8px;padding:6px 9px;font-size:11px;color:#374151;text-align:left;cursor:pointer;line-height:1.4}
.desktop-ai-compose{display:flex;align-items:center;gap:6px;padding:5px;background:#fff;border:1px solid #dce2eb;border-radius:9px}
.desktop-ai-compose:focus-within{border-color:#8eb2f8}
.desktop-ai-compose input{background:#fff;border:0!important;outline:0;box-shadow:none!important;width:100%;min-width:0;height:32px;padding:0 5px;font-size:13px;color:#1f2937}
.desktop-ai-send{border:0!important;border-radius:50%;width:29px;height:29px;background:#2563eb;color:#fff;display:grid;place-items:center;flex:none;cursor:pointer;padding:4px}
.desktop-ai-send svg{width:19px;height:19px}
.desktop-ai-bottom small{display:block;margin-top:6px;text-align:center}
.desktop-ai-drawer button:disabled{opacity:.48;cursor:not-allowed}
@media(prefers-reduced-motion:reduce){.desktop-ai-spinner{animation:none}}

.desktop-ai-drawer{font-family:"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-synthesis:none;font-size:14px;line-height:1.55}
.desktop-ai-heading strong{font-size:15px;font-weight:600}
.desktop-ai-heading span,.desktop-ai-source,.desktop-ai-evidence,.desktop-ai-shortcuts>span,.desktop-ai-confirm small,.desktop-ai-bottom small{font-size:12px;color:#4B5563}
.desktop-ai-reply,.desktop-ai-user,.desktop-ai-result,.desktop-ai-confirm{font-size:14px;line-height:1.65}
.desktop-ai-result-heading,.desktop-ai-result h4,.desktop-ai-tool,.desktop-ai-suggest{font-size:12px}
.desktop-ai-tool span:last-child{white-space:normal;overflow-wrap:anywhere;color:#4B5563}
.desktop-ai-compose input{font-size:14px;height:36px}
.desktop-ai-secondary,.desktop-ai-primary{font-size:13px;min-height:36px}

.desktop-ai-mode{margin:0 0 8px}
.desktop-ai-mode label{display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12px;color:#4B5563}
.desktop-ai-mode select{height:31px;padding:4px 8px;border:1px solid #E5E7EB;border-radius:6px;background:#fff;color:#374151;font-size:13px;max-width:160px}
.desktop-ai-chat-message{white-space:pre-wrap;overflow-wrap:anywhere}
</style>
