<script setup>
import { computed } from 'vue'

import { formatCheckStatus } from '../utils/display.js'

const props = defineProps({
  state: { type: Object, required: true },
  compact: { type: Boolean, default: false },
})

defineEmits(['close', 'retry', 'repair'])

// Desktop uses the localized badge as primary status; retain substantive evidence.
// Hide only exact status words matching that check's actual status.
function showCheckText(value, status) {
  if (!props.compact) return true
  const normalized = String(value ?? '').trim().toLowerCase()
  const duplicate = { PASS: ['pass', 'passed', 'ok'], FAIL: ['fail', 'failed'], SKIP: ['skip', 'skipped'] }
  return !!normalized && !(duplicate[status] ?? []).includes(normalized)
}

const checks = computed(() => {
  const report = props.state.report
  if (!report) return []
  return [
    { section: '本地代理', check: report.local?.tcp },
    { section: 'HTTP 代理握手', check: report.local?.handshake },
    { section: '外部端点', check: report.local?.endpoint },
    { section: 'SSH', check: report.ssh },
    { section: '隧道进程', check: report.tunnel },
    { section: '远端监听', check: report.remote_listener },
    { section: '远端端点', check: report.remote_endpoint },
  ].filter((item) => item.check)
})

const passCount = computed(() => checks.value.filter((item) => item.check.status === 'PASS').length)
const failCount = computed(() => checks.value.filter((item) => item.check.status === 'FAIL').length)
const skippedCount = computed(() => checks.value.filter((item) => item.check.status === 'SKIP').length)
const fullyVerified = computed(() => checks.value.length===7 && passCount.value===7)
const explanation = computed(() => {
  const r=props.state.report
  if(!r)return ''
  if(r.local?.tcp?.status==='FAIL')return '\u672c\u5730\u4ee3\u7406\u7aef\u53e3\u65e0\u6cd5\u8fde\u63a5\uff0c\u8bf7\u5148\u542f\u52a8\u4ee3\u7406\u8f6f\u4ef6\u5e76\u6838\u5bf9\u7aef\u53e3\u3002'
  if(r.local?.handshake?.status==='FAIL')return '\u672c\u5730\u7aef\u53e3\u53ef\u8fbe\uff0c\u4f46 HTTP \u4ee3\u7406\u63e1\u624b\u5931\u8d25\u3002\u8bf7\u6838\u5bf9\u4ee3\u7406\u7c7b\u578b\u914d\u7f6e\u3002'
  if(r.local?.endpoint?.status==='FAIL')return '\u672c\u5730\u4ee3\u7406\u65e0\u6cd5\u8bbf\u95ee\u5916\u90e8\u7aef\u70b9\uff0c\u4ee3\u7406\u94fe\u8def\u672a\u901a\u8fc7\u9a8c\u8bc1\u3002'
  if(fullyVerified.value)return '\u672c\u6b21\u68c0\u6d4b\u4e2d\uff0c\u672c\u5730\u4ee3\u7406\u3001SSH \u96a7\u9053\u53ca\u8fdc\u7a0b\u7aef\u70b9\u5747\u901a\u8fc7\uff0c\u4e0d\u4ee3\u8868\u540e\u7eed\u8bf7\u6c42\u59cb\u7ec8\u6210\u529f\u3002'
  if(r.tunnel?.status==='PASS')return '\u68c0\u6d4b\u5230 SSH \u96a7\u9053\u8fdb\u7a0b\uff0c\u4f46\u4ecd\u4e0d\u80fd\u786e\u8ba4\u6574\u4e2a\u4ee3\u7406\u94fe\u8def\u6b63\u5e38\u3002'
  return '\u4ee5\u4e0b\u4e3a\u5b9e\u9645\u68c0\u6d4b\u7ed3\u679c\uff0c\u94fe\u8def\u5c1a\u672a\u5b8c\u6574\u9a8c\u8bc1\u3002'
})

const summaryLabel = computed(() => {
  if (props.state.loading) return '正在诊断'
  if (props.state.error) return '诊断失败'
  if (failCount.value > 0) return '发现异常'
  if (props.compact && checks.value.length > 0 && !fullyVerified.value) return '未完整核验'
  if (checks.value.length > 0) return '连接健康'
  return '等待诊断'
})
</script>

<template>
  <div v-if="state.open" class="doctor-backdrop" role="presentation" data-test="doctor-panel">
    <section class="doctor-panel" role="dialog" aria-modal="true" aria-labelledby="doctor-title">
      <header class="doctor-header">
        <div class="doctor-title-copy">
          <p v-if="!compact" class="panel-kicker">DIAGNOSTICS</p>
          <h2 id="doctor-title">连接诊断</h2>
          <p>{{ state.profileName }}</p>
        </div>
        <button class="close-button" type="button" aria-label="关闭诊断" @click="$emit('close')">×</button>
      </header>

      <section class="doctor-summary" :class="{ 'has-failure': failCount > 0 || state.error, 'has-unverified': compact && !fullyVerified && !failCount && !state.error }">
        <div class="doctor-summary-status">
          <span class="doctor-summary-mark" aria-hidden="true"></span>
          <div>
            <span v-if="!compact">HEALTH</span>
            <strong>{{ summaryLabel }}</strong>
          </div>
        </div>
        <div v-if="!state.loading && !state.error && checks.length" class="doctor-summary-counts">
          <div><strong>{{ passCount }}</strong><span>通过</span></div>
          <div><strong>{{ failCount }}</strong><span>失败</span></div>
          <div><strong>{{ skippedCount }}</strong><span>跳过</span></div>
        </div>
      </section>

      <div class="doctor-body">
        <div v-if="state.loading" class="doctor-loading-state">
          <span class="connections-loading-mark" aria-hidden="true"></span>
          <div>
            <strong>正在执行诊断</strong>
            <p>依次检查 Proxy、SSH、Tunnel、远端监听和 Endpoint。</p>
          </div>
        </div>

        <div v-else-if="state.error" class="doctor-error">
          <span class="doctor-error-mark" aria-hidden="true">!</span>
          <div>
            <strong>诊断失败</strong>
            <p>{{ state.error.message }}</p>
            <p v-if="state.error.code" class="error-code"><span v-if="compact">详细信息：</span>{{ state.error.code }}</p>
          </div>
        </div>

        <div v-else class="doctor-checks">
          <p v-if="compact && explanation" class="doctor-human-explanation" data-test="doctor-explanation">{{ explanation }}</p>
          <article v-for="(item, index) in checks" :key="item.section" class="doctor-check">
            <span class="doctor-check-index">{{ String(index + 1).padStart(2, '0') }}</span>
            <div class="doctor-check-main">
              <div class="doctor-check-heading">
                <div>
                  <strong>{{ item.section }}</strong>
                  <span v-if="showCheckText(item.check.name, item.check.status)">{{ item.check.name }}</span>
                </div>
                <span class="check-status" :class="`check-${item.check.status.toLowerCase()}`">
                  {{ formatCheckStatus(item.check.status) }}
                </span>
              </div>
              <p v-if="showCheckText(item.check.detail, item.check.status)">{{ item.check.detail }}</p>
              <p v-if="compact && (item.check.error_code || item.check.http_status)" class="doctor-detail-label">详细信息</p>
              <dl v-if="item.check.error_code || item.check.http_status">
                <div v-if="item.check.error_code"><dt>错误代码</dt><dd class="monospace">{{ item.check.error_code }}</dd></div>
                <div v-if="item.check.http_status"><dt>HTTP 状态</dt><dd>{{ item.check.http_status }}</dd></div>
              </dl>
            </div>
          </article>
        </div>
      </div>

      <footer class="doctor-actions">
        <button class="secondary-button" type="button" @click="$emit('close')">关闭</button>
        <button v-if="compact && !state.loading && state.report && !fullyVerified" class="primary-button" type="button" data-test="doctor-repair" @click="$emit('repair')">修复建议</button>
        <button class="primary-button" type="button" :disabled="state.loading" @click="$emit('retry', state.profileName)">
          重新诊断
        </button>
      </footer>
    </section>
  </div>
</template>
