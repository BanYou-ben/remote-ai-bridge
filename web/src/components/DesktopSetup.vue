<script setup>
import { computed, watch, ref } from 'vue'
import { useManagedSetup } from '../composables/useManagedSetup.js'

defineProps({ assistantOpen: { type: Boolean, default: false } })
const emit = defineEmits(['close', 'created', 'reconcile', 'step'])
const setup = useManagedSetup()
const step = computed(() => setup.currentStep.value)
const busy = computed(() => setup.submitting.value || setup.checkingProfile.value)
const heading = computed(() => ({
  1: '添加服务器',
  2: '核对服务器身份',
  4: '检测本地代理',
  5: '首次认证',
  6: '服务器已添加',
})[step.value])
const phase = computed(() => ({1: 1, 2: 2, 4: 3, 5: 4, 6: 4})[step.value])
const fingerprintOpened=ref(false)
watch(() => [step.value,setup.hostPreparation.value?.fingerprint],()=>{fingerprintOpened.value=false})
watch(phase, value => emit('step', value), { immediate: true })

function close() {
  if (!busy.value) {
    setup.form.password = ''
    emit('close')
  }
}
async function submit() {
  await setup.submit()
  if (setup.result.value && setup.currentStep.value === 6) emit('created', setup.result.value)
}
function reconcile() {
  emit('reconcile', setup.uncertainSetup.value)
}
watch(() => setup.uncertainSetup.value, name => {
  if (name) setup.form.password = ''
})
</script>

<template>
  <div class="desk-modal-backdrop" :class="{ 'assistant-open': assistantOpen }" @click.self="close">
    <section class="desk-modal" role="dialog" aria-modal="false" aria-labelledby="desk-setup-title" data-test="desk-setup">
      <header class="desk-modal-header">
        <div>
          <p class="desk-overline">新建连接 · 步骤 {{ phase }} / 4</p>
          <h2 id="desk-setup-title">{{ heading }}</h2>
        </div>
        <button type="button" class="desk-icon-button" aria-label="关闭" :disabled="busy" @click="close">×</button>
      </header>
      <div class="desk-modal-body">
        <p v-if="setup.error.value" class="desk-alert" role="alert"><strong>{{ setup.error.value.code }}</strong> {{ setup.error.value.message }}</p>
        <div v-if="setup.uncertainSetup.value" data-test="desk-setup-unknown" class="desk-stack" role="status">
          <h3>操作结果尚未确认</h3>
          <p v-if="setup.checkingProfile.value">正在核实实际配置…</p>
          <p v-else-if="setup.observedProfile.value === 'present'">已发现同名配置，请查看实际内容，不能据此确认本次创建成功。</p>
          <p v-else-if="setup.observedProfile.value === 'absent'">暂未发现同名配置，后台可能仍在处理。请勿重复创建。</p>
          <p v-else>暂时无法核实配置，请稍后刷新。</p>
          <div class="desk-row">
            <button type="button" class="desk-secondary" :disabled="busy" @click="setup.checkSetupOutcome">刷新核实</button>
            <button type="button" class="desk-primary" :disabled="busy" @click="reconcile">查看服务器列表</button>
          </div>
        </div>
        <form v-else-if="step === 1" class="desk-stack" @submit.prevent="setup.prepare">
          <p class="desk-help">填入远程 Linux 服务器的 SSH 信息，先验证身份，再进行首次认证。</p>
          <label>连接名称<input v-model.trim="setup.form.name" data-test="desk-name" required :disabled="busy" placeholder="lab-demo" pattern="[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}" title="字母、数字及 . _ -，最多 64 字符" maxlength="64" autocomplete="off"></label>
          <label>服务器地址<input v-model.trim="setup.form.host" data-test="desk-host" required :disabled="busy" placeholder="example.test" autocomplete="off"></label>
          <div class="desk-grid2">
            <label>SSH 用户名<input v-model.trim="setup.form.username" data-test="desk-user" required :disabled="busy" autocomplete="username" placeholder="例如：ubuntu"></label>
            <label>SSH 端口<input v-model.number="setup.form.port" data-test="desk-port" required :disabled="busy" type="number" min="1" max="65535"></label>
          </div>
          <label>认证方式<select data-test="desk-auth" disabled><option>SSH 密码（仅首次认证）</option></select></label>
          <p class="desk-help">建立托管连接后使用独立 SSH 密钥；本步骤不发送密码。</p>
          <button type="submit" class="desk-primary" data-test="desk-prepare" :disabled="busy">{{ busy ? '正在读取主机身份…' : '下一步：验证身份' }}</button>
        </form>
        <div v-else-if="step === 2" class="desk-stack">
          <p>请通过可信渠道核对服务器的 SSH 主机密钥指纹。</p>
          <div class="desk-detail"><strong>{{ setup.hostPreparation.value.host }}:{{ setup.hostPreparation.value.port }}</strong><span>{{ setup.hostPreparation.value.key_type }}</span>
            <details :open="fingerprintOpened"><summary data-test="desk-fingerprint-details" @click.prevent="fingerprintOpened = !fingerprintOpened">查看完整 SSH 主机指纹</summary><code>{{ setup.hostPreparation.value.fingerprint }}</code></details>
            <small>展开后核对可信来源提供的指纹；存在记录不代表你已核对。</small>
          </div>
          <p v-if="setup.confirmationRequired.value" class="desk-warning">这是未知主机。只有核对指纹一致后才能确认，不能跳过。</p>
          <div class="desk-row">
            <button type="button" class="desk-secondary" :disabled="busy" @click="setup.editServer">返回</button>
            <button v-if="setup.confirmationRequired.value" type="button" class="desk-primary" data-test="desk-confirm" :disabled="busy || !fingerprintOpened" @click="fingerprintOpened && setup.confirmFingerprint()">{{ busy ? '正在确认…' : '确认指纹一致' }}</button>
            <button v-else type="button" class="desk-primary" data-test="desk-known-host" :disabled="busy || !fingerprintOpened" @click="fingerprintOpened && setup.acceptKnownFingerprint()">继续</button>
          </div>
        </div>
        <div v-else-if="step === 4" class="desk-stack">
          <p>RAB 将使用 Windows 本地已运行的 HTTP/Mixed 代理。请先启动你的代理软件。</p>
          <details class="desk-small-details">
            <summary>高级：检测地址</summary>
            <label>检测 URL<input v-model.trim="setup.form.endpointProbeUrl" required type="url" :disabled="busy"></label>
          </details>
          <button type="button" class="desk-secondary" data-test="desk-discover" :disabled="busy" @click="setup.discoverProxy">{{ busy ? '正在检测本地代理…' : setup.proxyDiscovery.value ? '重新检测' : '自动检测代理' }}</button>
          <div v-if="setup.proxyDiscovery.value" class="desk-stack" aria-label="代理候选">
            <label v-for="candidate in setup.proxyDiscovery.value.candidates" :key="candidate.port" class="desk-radio">
              <input type="radio" name="desktop-proxy" :data-test="'desk-proxy-' + candidate.port" :checked="setup.selectedProxy.value === candidate.port" :disabled="busy || !setup.isHealthyCandidate(candidate)" @change="setup.selectProxy(candidate)">
              <span>{{ candidate.host }}:{{ candidate.port }}</span>
              <small>{{ setup.isHealthyCandidate(candidate) ? '可用' : '检测未通过' }}</small>
            </label>
          </div>
          <div class="desk-row">
            <button type="button" class="desk-secondary" :disabled="busy" @click="setup.editServer">返回</button>
            <button type="button" class="desk-primary" data-test="desk-proxy-next" :disabled="busy || !setup.selectedProxy.value" @click="setup.continueToSetup">下一步：首次认证</button>
          </div>
        </div>
        <form v-else-if="step === 5" class="desk-stack" @submit.prevent="submit">
          <p>首次登录将创建专用托管凭据。密码仅用于本次认证，不会保存到页面。</p>
          <label>SSH 密码<input v-model="setup.form.password" data-test="desk-password" required type="password" autocomplete="current-password" :disabled="busy"></label>
          <details class="desk-small-details">
            <summary>高级连接设置</summary>
            <div class="desk-grid2">
              <label>起始远端端口<input v-model.number="setup.form.startRemotePort" type="number" min="1" max="65535" :disabled="busy"></label>
              <label>最大尝试次数<input v-model.number="setup.form.maxRemotePortAttempts" type="number" min="1" :disabled="busy"></label>
            </div>
            <label class="desk-radio"><input v-model="setup.form.autoReconnect" type="checkbox" :disabled="busy">自动重连</label>
          </details>
          <div class="desk-row">
            <button type="button" class="desk-secondary" :disabled="busy" @click="setup.currentStep.value = 4">返回</button>
            <button type="submit" class="desk-primary" data-test="desk-create" :disabled="busy || !!setup.uncertainSetup.value">{{ busy ? '正在创建连接…' : '创建连接' }}</button>
          </div>
        </form>
      </div>
    </section>
  </div>
</template>

<style scoped>
.desk-modal-backdrop {position:fixed;inset:0;z-index:100;display:flex;align-items:center;justify-content:center;background:rgba(17,24,39,.35);padding:24px;}
.desk-modal {width:min(510px,100%);max-height:calc(100vh - 48px);overflow:auto;background:#fff;border:1px solid #dfe3ea;border-radius:16px;box-shadow:0 18px 60px #11182726;}
.desk-modal-header {display:flex;justify-content:space-between;align-items:flex-start;padding:24px 28px 18px;border-bottom:1px solid #e8ebf0;}
.desk-modal-header h2 {font-size:22px;line-height:1.3;margin:4px 0 0;font-weight:650;color:#1d2532;}
.desk-overline{font-size:12px;color:#697486;margin:0;font-weight:600;}
.desk-modal-body{padding:24px 28px 28px;color:#253042;font-size:14px;line-height:1.6;}
.desk-modal-body p{margin:0;color:#647084;}
.desk-stack{display:flex;flex-direction:column;gap:15px;}
.desk-modal label{color:#344054;}
.desk-modal label:not(.desk-radio){display:flex;flex-direction:column;gap:6px;font-size:13px;font-weight:600;}
.desk-modal input:not([type=radio]):not([type=checkbox]),.desk-modal select{width:100%;height:40px;border:1px solid #d8dde5;border-radius:7px;padding:0 11px;background:#fff;color:#1d2532;font-size:14px;outline:none;}
.desk-modal input:focus,.desk-modal select:focus{border-color:#527cd1;box-shadow:0 0 0 3px #527cd118}
.desk-modal select:disabled{opacity:1;background:#f6f7f9;color:#526071}
.desk-grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px;}
.desk-row{display:flex;gap:10px;justify-content:flex-end;align-items:center;}
.desk-primary,.desk-secondary,.desk-icon-button{border-radius:7px;font-size:14px;font-weight:600;padding:10px 16px;border:1px solid transparent;line-height:1.3;}
.desk-primary{background:#2b5fba;color:#fff}.desk-primary:not(:disabled):hover{background:#214d9e}
.desk-secondary{background:#fff;border-color:#dce1e8;color:#344054}.desk-secondary:not(:disabled):hover{background:#f3f5f8}
.desk-icon-button{background:transparent;color:#647084;padding:5px 9px;font-size:20px;line-height:1}
.desk-alert,.desk-warning{padding:10px 12px;border-radius:7px;background:#fff4e5;color:#8b4d13!important;border:1px solid #f5d8af;margin-bottom:12px!important;overflow-wrap:anywhere}
.desk-detail{display:flex;flex-direction:column;gap:6px;padding:14px;background:#f4f6f9;border-radius:8px;overflow-wrap:anywhere}
.desk-detail code{font-size:12px;}
.desk-small-details{border:1px solid #e2e6ed;border-radius:8px;padding:10px 12px}.desk-small-details summary{cursor:pointer;font-weight:550;color:#4c596b}.desk-small-details[open] summary{margin-bottom:9px}
.desk-radio{display:flex;gap:8px;font-weight:500;align-items:center;padding:7px 0}
.desk-radio small{margin-left:auto;color:#647084;font-size:12px}
.desk-help{font-size:13px;}

.desk-modal-backdrop{right:var(--desktop-ai-width,0px);padding:24px 24px 96px;transition:right 200ms ease-out;}
.desk-modal{width:min(560px,100%);max-height:calc(100dvh - 120px);border-radius:12px;border-color:#E5E7EB;animation:desk-modal-enter 150ms ease-out;}
.desk-modal-header{border-color:#E5E7EB}.desk-modal-header h2{color:#1F2937;font-size:22px;font-weight:600}
.desk-modal-body{color:#1F2937}.desk-modal-body p,.desk-overline{color:#6B7280}
.desk-modal input:not([type=radio]):not([type=checkbox]),.desk-modal select{height:44px;border:1px solid #E5E7EB;border-radius:8px;color:#1F2937}
.desk-modal input:focus,.desk-modal select:focus{border-color:#2563EB;box-shadow:0 0 0 3px #2563EB18}
.desk-primary,.desk-secondary{height:40px;border-radius:8px;display:inline-flex;align-items:center;justify-content:center}
.desk-primary{background:#2563EB;color:#fff}.desk-primary:not(:disabled):hover{background:#1D4ED8}
.desk-secondary{border-color:#E5E7EB;color:#374151}
.desk-modal-backdrop.assistant-open{padding-left:calc(var(--desktop-nav-width) + 16px);padding-right:16px;}
@media(max-width:1120px){.desk-modal-backdrop.assistant-open{padding-left:16px}}
@keyframes desk-modal-enter{from{opacity:.3;transform:scale(.985)}to{opacity:1;transform:scale(1)}}
@media(prefers-reduced-motion:reduce){.desk-modal-backdrop,.desk-modal{transition:none;animation:none}}
.desk-modal{font-family:"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-size:14px;line-height:1.6;font-synthesis:none;}
.desk-modal label{font-size:14px;color:#374151;}
.desk-modal{animation:none;}.desk-help{font-size:13px;color:#4B5563;}
</style>
