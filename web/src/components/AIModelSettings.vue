<script setup>
import { onMounted, ref } from 'vue'
import { getAISettings, saveAISettings, clearAISettings } from '../api/rab.js'
const emit = defineEmits(['close','changed'])
const configured = ref(null)
const key = ref('')
const busy = ref(false)
const error = ref('')
const notice = ref('')
async function refresh() {
  try {
    const result = await getAISettings()
    configured.value = result.configured === true
    emit('changed', configured.value)
  } catch {
    configured.value = null
    error.value = '无法读取模型配置，请稍后刷新。'
  }
}
async function save() {
  if (busy.value || !key.value.trim()) return
  busy.value = true; error.value = ''; notice.value = ''
  const credential = key.value.trim()
  key.value = ''
  try {
    const result = await saveAISettings({api_key:credential})
    configured.value = result.configured === true
    emit('changed',configured.value)
    notice.value = configured.value ? '设置已保存。' : '尚未确认配置。'
  } catch (failure) {
    error.value = failure?.details?.outcome_unknown ? '保存结果未知，请刷新核验配置状态；不会自动重试。' : '无法保存模型设置，请检查输入后重试。'
    await refresh()
  } finally { busy.value = false }
}
async function remove() {
  if (busy.value || !configured.value) return
  busy.value = true; key.value = ''; error.value = ''; notice.value = ''
  try {
    const result = await clearAISettings()
    configured.value = result.configured === true
    emit('changed',configured.value)
    notice.value = !configured.value ? '已清除本地模型配置。' : '尚未确认清除。'
  } catch (failure) {
    error.value = failure?.details?.outcome_unknown ? '清除结果未知，请刷新核验；不会自动重试。' : '无法清除模型配置。'
    await refresh()
  } finally { busy.value = false }
}
function close() { if (!busy.value) { key.value = ''; emit('close') } }
async function check() { if (busy.value) return; busy.value=true; error.value=''; try { await refresh() } finally { busy.value=false } }
onMounted(check)
</script>
<template>
  <div class="model-settings-overlay" @click.self="close">
    <section class="model-settings-dialog" role="dialog" aria-modal="true" aria-labelledby="ai-model-settings-title" data-test="model-settings-dialog">
      <header class="model-settings-heading"><div><p>设置</p><h2 id="ai-model-settings-title">AI 模型设置</h2></div><button type="button" data-test="model-settings-close" :disabled="busy" aria-label="关闭模型设置" @click="close">×</button></header>
      <div class="model-settings-body">
        <p class="model-settings-status">DeepSeek <strong data-test="model-settings-status">{{ configured === null ? '状态未知' : configured ? '已配置' : '未配置' }}</strong></p>
        <p>API Key 由本地应用保管，不会回显。保存或清除设置不会发起模型请求。普通聊天仅发送问题和本次会话中最近完成的普通对话，不附带服务器配置或诊断记录；服务商可能收费。之后主动发送 AI 诊断时，问题、工具名称、匿名运行状态、部分资源数值和证据编号及状态将发送至 DeepSeek，服务商可能收取费用。请勿在问题中输入密码、SSH 密钥或个人信息。</p>
        <form @submit.prevent="save" data-test="model-settings-form">
          <label>DeepSeek API Key<input type="password" autocomplete="off" spellcheck="false" v-model="key" data-test="model-settings-key" :disabled="busy" required placeholder="输入新的 API Key"></label>
          <p>保留空白不会替换已保存的密钥。</p>
          <button class="model-settings-primary" data-test="model-settings-save" type="submit" :disabled="busy || !key.trim()">保存配置</button>
        </form>
        <p v-if="error" class="model-settings-error" role="alert">{{ error }}</p>
        <p v-if="notice" role="status">{{ notice }}</p>
        <div class="model-settings-actions">
          <button type="button" class="model-settings-secondary" :disabled="busy" data-test="model-settings-refresh" @click="check">刷新状态</button>
          <button type="button" class="model-settings-secondary" :disabled="busy || !configured" data-test="model-settings-delete" @click="remove">清除 API Key</button>
        </div>
      </div>
    </section>
  </div>
</template>
<style scoped>
.model-settings-overlay{position:fixed;inset:0;display:grid;place-items:center;background:#11182759;z-index:150;padding:24px}
.model-settings-dialog{width:min(480px,100%);max-height:calc(100dvh - 48px);overflow:auto;border:1px solid #E5E7EB;border-radius:12px;background:#fff;color:#1F2937;box-shadow:0 16px 50px #11182726;font-size:14px}
.model-settings-heading{display:flex;justify-content:space-between;align-items:flex-start;border-bottom:1px solid #E5E7EB;padding:20px 24px 15px}
.model-settings-heading p{font-size:12px;color:#6B7280;margin:0 0 5px}
.model-settings-heading h2{font-size:22px;font-weight:600;margin:0;color:#1F2937}
.model-settings-heading button{border:1px solid #E5E7EB;border-radius:7px;background:#fff;color:#374151;padding:4px 10px;font-size:20px}
.model-settings-body{padding:18px 24px 24px;line-height:1.65;color:#475569}
.model-settings-body p{margin:0 0 12px;color:#475569}
.model-settings-status{display:flex;align-items:center;justify-content:space-between;font-weight:600}
.model-settings-status strong{background:#EFF6FF;border-radius:999px;color:#1D4ED8;padding:4px 12px;font-size:12px}
.model-settings-body label{display:block;color:#374151;font-weight:600}
.model-settings-body input{display:block;width:100%;height:44px;background:#fff;color:#1F2937;border:1px solid #CBD5E1;border-radius:8px;padding:10px;margin:6px 0}
.model-settings-body input:focus{border-color:#2563EB;outline:2px solid #DBEAFE}
.model-settings-body form p{font-size:12px}
.model-settings-body button{border:1px solid #E5E7EB;border-radius:8px;padding:9px 14px;line-height:1.4;font-size:13px;font-weight:600}
.model-settings-primary{background:#2563EB;color:#fff;border-color:#2563EB!important}
.model-settings-secondary{background:#fff;color:#374151}
.model-settings-actions{display:flex;gap:8px;justify-content:space-between;margin-top:16px}
.model-settings-error{color:#B91C1C!important;margin-top:10px!important}
.model-settings-dialog{font-family:"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-size:14px;line-height:1.6;font-synthesis:none;}
.model-settings-dialog label{font-size:14px;color:#374151;}
</style>
