<script setup>
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import AIModelSettings from './AIModelSettings.vue'
import { runAIDiagnosis, cancelAIDiagnosis, getAISettings, prepareNaturalConnect, confirmNaturalConnect, verifyNaturalConnect } from '../api/rab.js'

const props = defineProps({ profiles: { type: Array, required: true } })
const selected = ref('')
const question = ref('请检查连接与服务器资源，并基于证据诊断。')
const configured = ref(null)
const settingsOpen = ref(false)
const pending = ref(null)
const cancelling = ref(false)
const statusNotice = ref('')
let epoch = 0
let disposed = false
const result = ref(null)
const error = ref(null)
const connectText = ref('')
const connectPlan = ref(null)
const connectStatus = ref('')
const connectBusy = ref(false)
const connectProfile = ref('')

async function prepareConnection() {
  if (connectBusy.value) return
  connectBusy.value = true
  connectPlan.value = null
  connectProfile.value = ''
  connectStatus.value = ''
  try { connectPlan.value = await prepareNaturalConnect(connectText.value) }
  catch (failure) { connectStatus.value = `无法识别连接请求（${failure.code || 'CONNECT_FAILED'}）` }
  finally { connectBusy.value = false }
}

async function confirmConnection() {
  if (connectBusy.value || !connectPlan.value) return
  connectBusy.value = true
  const plan = connectPlan.value
  connectPlan.value = null
  try {
    const started = await confirmNaturalConnect(plan.confirmation_token, true)
    if (started.status === 'failed') {
      connectProfile.value = ''
      connectStatus.value = '连接启动失败，请查看运行状态或诊断。'
    } else {
      connectProfile.value = started.profile_name
      connectStatus.value = '已发起连接，尚未确认连接成功。'
    }
  } catch (failure) {
    if (failure?.details?.outcome_unknown) {
      connectProfile.value = plan.profile_name
      connectStatus.value = failure.message
    } else {
      connectStatus.value = `连接请求失败（${failure.code || 'CONNECT_FAILED'}）`
    }
  }
  finally { connectBusy.value = false }
}

async function verifyConnection() {
  if (connectBusy.value || !connectProfile.value) return
  connectBusy.value = true
  try {
    const result = await verifyNaturalConnect(connectProfile.value)
    connectStatus.value = result.status === 'connected' ? '连接成功：状态及连通性检查已通过。' : `尚未确认连接成功（${result.runtime_state}）。`
  } catch (failure) { connectStatus.value = `连接检查失败（${failure.code || 'CONNECT_CHECK_FAILED'}）` }
  finally { connectBusy.value = false }
}

async function refreshModelSettings() {
  try { configured.value = (await getAISettings()).configured === true }
  catch { configured.value = null }
}
function setConfigured(value) { configured.value = value === true }
function closeSettings() { settingsOpen.value = false; refreshModelSettings() }
watch(selected, () => { epoch++; result.value = null; error.value = null; statusNotice.value = '' }, {flush:'sync'})
onMounted(refreshModelSettings)
onBeforeUnmount(() => { disposed = true; epoch++ })
function current(attempt) { return !disposed && epoch === attempt.stamp && selected.value === attempt.target }
async function stopDiagnosis() {
  const attempt = pending.value
  if (!attempt || attempt.stopRequested || cancelling.value || !current(attempt)) return
  attempt.stopRequested = true
  cancelling.value = true
  statusNotice.value = '\u6b63\u5728\u8bf7\u6c42\u505c\u6b62\u540e\u7eed\u8c03\u7528\u3002'
  try {
    const stopped = await cancelAIDiagnosis(attempt.target, {request_id:attempt.requestId})
    if (current(attempt)) statusNotice.value = stopped.cancelled
      ? '\u5df2\u8bf7\u6c42\u505c\u6b62\u540e\u7eed\u8c03\u7528\uff0c\u5f53\u524d\u8bf7\u6c42\u53ef\u80fd\u4ecd\u5728\u5b8c\u6210\u5e76\u5df2\u4ea7\u751f\u8d39\u7528\u3002'
      : '\u672a\u786e\u8ba4\u505c\u6b62\uff0c\u539f\u8bf7\u6c42\u53ef\u80fd\u5df2\u7ed3\u675f\u3002\u4e0d\u81ea\u52a8\u91cd\u8bd5\u3002'
  } catch {
    if (current(attempt)) statusNotice.value = '\u505c\u6b62\u8bf7\u6c42\u672a\u786e\u8ba4\uff0c\u540e\u53f0\u53ef\u80fd\u4ecd\u5728\u6267\u884c\u5e76\u4ea7\u751f\u8d39\u7528\u3002'
  } finally { cancelling.value = false }
}
async function run() {
  if (pending.value || cancelling.value || !selected.value || !question.value.trim() || configured.value !== true) return
  const requestId = globalThis.crypto?.randomUUID?.()
  if (!requestId) { error.value = {code:'REQUEST_ID_UNAVAILABLE'}; return }
  pending.value = {target:selected.value,stamp:epoch,requestId,stopRequested:false}
  const attempt = pending.value
  result.value = null
  error.value = null
  statusNotice.value = ''
  try {
    const response = await runAIDiagnosis(attempt.target, { question: question.value, request_id: requestId })
    if (current(attempt) && !attempt.stopRequested) result.value = response
  } catch (failure) {
    if (failure?.code === 'AI_KEY_NOT_CONFIGURED' || failure?.code === 'AI_SETTINGS_UNAVAILABLE') configured.value = false
    if (current(attempt) && !attempt.stopRequested) error.value = { code: failure?.code || 'AI_UNAVAILABLE' }
  } finally { pending.value = null }
}
</script>

<template>
  <section class="section-card dashboard-section ai-workbench" aria-labelledby="ai-title">
    <div class="section-heading"><div><p class="panel-kicker">AI WORKBENCH</p><h2 id="ai-title">AI 故障诊断</h2><p>基于受控工具和真实证据，辅助分析连接问题。</p></div><span class="ai-provider">DeepSeek · 只读诊断</span></div>
    <p class="ai-notice">问题、工具名称、匿名运行状态、部分资源数值及证据编号和状态会发送给 DeepSeek。请勿在问题中输入密码、密钥或个人信息。可能产生 API 费用。</p>
    <div class="ai-connect" aria-label="自然语言连接">
      <label>自然语言连接 <input v-model="connectText" data-test="connect-intent" placeholder="例如：连接 codex-17890" maxlength="200" @input="connectPlan = null" /></label>
      <button class="secondary-button" data-test="connect-prepare" type="button" :disabled="connectBusy || !connectText.trim()" @click="prepareConnection">识别配置</button>
      <template v-if="connectPlan"><span>确认连接 {{ connectPlan.profile_name }}（{{ connectPlan.ssh_target }}，远端端口 {{ connectPlan.remote_port }}）？</span><button class="primary-button" data-test="connect-confirm" type="button" :disabled="connectBusy" @click="confirmConnection">确认连接</button><button class="secondary-button" type="button" @click="connectPlan = null">取消</button></template>
      <button v-if="connectProfile" class="secondary-button" data-test="connect-verify" type="button" :disabled="connectBusy" @click="verifyConnection">验证连接</button>
      <p v-if="connectStatus" role="status">{{ connectStatus }}</p>
    </div>
    <div class="ai-layout"><form class="ai-form" @submit.prevent="run">
      <p><label>连接配置 <select v-model="selected" data-test="ai-profile" required><option value="" disabled>选择连接</option><option v-for="profile in props.profiles" :key="profile.name" :value="profile.name">{{ profile.name }}</option></select></label></p>
      <p><label>诊断问题 <textarea v-model="question" data-test="ai-question" maxlength="500" required /></label></p>
      <p>模型配置：{{ configured === null ? '状态未知' : configured ? '已配置' : '未配置' }} <button class="secondary-button" data-test="ai-model-settings" type="button" @click="settingsOpen = true">AI 模型设置</button></p>
      <button class="primary-button" data-test="ai-submit" type="submit" :disabled="!!pending || cancelling || configured !== true || !selected || !question.trim()">{{ pending ? '诊断中，请稍候…' : '开始 AI 诊断' }}</button>
    </form>
    <div class="ai-output" aria-live="polite">
    <div class="ai-output-heading"><span class="ai-output-icon" aria-hidden="true">✧</span><div><strong>诊断工作区</strong><span>工具记录与证据将在此显示</span></div></div>
    <p v-if="pending && !pending.stopRequested" role="status">正在运行工具和模型；完成后显示执行记录。</p>
    <button v-if="pending && !pending.stopRequested && pending.stamp === epoch" type="button" data-test="ai-stop" class="secondary-button" :disabled="cancelling" @click="stopDiagnosis">停止诊断</button>
    <p v-if="statusNotice" role="status" data-test="ai-stop-status">{{ statusNotice }}</p>
    <p v-if="error" role="alert">AI 诊断不可用（{{ error.code }}）。仍可使用原有“运行诊断”。</p>
    <div v-if="result" data-test="ai-result">
      <p>诊断状态：{{ result.status === 'completed' ? '完成' : result.status === 'partial' ? '基础诊断 · AI报告未完成' : '失败' }} <span v-if="result.error_code">{{ result.error_code }}</span></p>
      <p v-if="result.status === 'partial'" data-test="ai-partial">仅基于已完成的检测，未获得完整模型报告。以下为检测结果和基础排查提示，不是模型结论，不会自动修复。</p>
      <p v-if="result.status !== 'completed'">可使用原有“运行诊断”继续排查。</p>
      <h3>工具执行记录</h3><ul><li v-for="(tool, index) in result.tools" :key="index">{{ tool.name }}：{{ tool.ok ? '执行成功' : '执行失败' }}</li></ul>
      <template v-if="result.diagnosis">
        <h3>{{ result.status === 'partial' ? '已完成检测结果' : '诊断结论' }}</h3><p>{{ result.diagnosis.summary }}</p><p v-if="result.diagnosis.verdict" data-test="diagnosis-verdict">{{ { fault: '\u6545\u969c\u8bc1\u636e', healthy: '\u5df2\u901a\u8fc7\u6240\u5f15\u7528\u8303\u56f4', unknown: '\u8bc1\u636e\u4e0d\u8db3' }[result.diagnosis.verdict] || '\u8bc1\u636e\u4e0d\u8db3' }}</p>
        <p>类别：{{ result.diagnosis.stage }}<template v-if="result.status !== 'partial'"> · 置信度：{{ { low: '低', medium: '中', high: '高' }[result.diagnosis.confidence] || '未知' }}</template></p>
        <p v-if="result.status === 'completed'">以下为模型分析建议，需结合证据判断。</p>
        <p v-else-if="result.status === 'partial'">以下为基础排查提示，仅供手动排查。</p>
        <h3>{{ result.status === 'partial' ? '检测相关提示' : '可能原因' }}</h3><ul v-if="result.diagnosis.possible_causes?.length"><li v-for="(item, index) in result.diagnosis.possible_causes" :key="index">{{ item }}</li></ul><p v-else>暂无</p>
        <h3>{{ result.status === 'partial' ? '基础排查建议' : '建议操作' }}</h3><ul v-if="result.diagnosis.recommended_actions?.length"><li v-for="(item, index) in result.diagnosis.recommended_actions" :key="index">{{ item }}</li></ul><p v-else>暂无</p>
        <h3>引用证据</h3><ul><li v-for="id in result.diagnosis.evidence_ids" :key="id">{{ id }}</li></ul>
      </template>
      <h3>证据</h3><ul><li v-for="item in result.evidence" :key="item.id">{{ item.id }}：<span v-if="item.observed_statuses?.length > 1" data-test="ai-evidence-conflict">证据冲突 / 需复核 ({{ item.observed_statuses.join(' / ') }}) · 最后：{{ item.status }}</span><span v-else>{{ item.status }}</span> <span v-if="item.error_code">（{{ item.error_code }}）</span></li></ul>
    </div>
    <div v-else-if="!pending && !error" class="ai-output-empty">选择连接并描述问题，开始一次诊断。</div>
    </div></div>
    <AIModelSettings v-if="settingsOpen" @changed="setConfigured" @close="closeSettings" />
  </section>
</template>
