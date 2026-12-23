<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { getHealth, listProfiles, listRuntime, getAISettings } from '../api/rab.js'
import AIModelSettings from '../components/AIModelSettings.vue'
import { useRuntimeControls } from '../composables/useRuntimeControls.js'
import DoctorPanel from '../components/DoctorPanel.vue'
import DesktopAIDrawer from '../components/DesktopAIDrawer.vue'
import DesktopSetup from '../components/DesktopSetup.vue'
import DesktopProfileSettings from '../components/DesktopProfileSettings.vue'
import DesktopProfileDelete from '../components/DesktopProfileDelete.vue'
import DesktopRepair from '../components/DesktopRepair.vue'
import { formatRuntimeState, formatRuntimeMessage } from '../utils/display.js'

const profiles = ref([])
const runtime = ref([])
const selectedName = ref('')
const loading = ref(true)
const backendError = ref(null)
const statusError = ref(null)
const setupOpen = ref(false)
const aiOpen = ref(false)
const setupPhase = ref(1)
const settingsOpen = ref(false)
const aiConfigured = ref(null)
const modelSettingsOpen = ref(false)
const profileSettingsName = ref('')
const menuTarget = ref('')
const menuPosition = ref({left:0,top:0})
const contextMenu = ref(null)
const menuDeleteItem = ref(null)
const deleteName = ref('')
let menuTrigger=null, deleteReturnFocus=null, deleteOrigin=''
function restoreFocus(element){nextTick(()=>{if(element?.isConnected&&!element.disabled)element.focus()})}
function closeMenu(restore=false){
  const trigger=menuTrigger
  menuTarget.value='';menuTrigger=null
  if(restore)restoreFocus(trigger)
}
function openMenu(event,name){
  if(deleteName.value||profileSettingsName.value||modelSettingsOpen.value||setupOpen.value||repairName.value)return
  const row=event.currentTarget.closest('.desktop-server-row')
  const trigger=row?.querySelector('.desktop-server-more')
  if(!trigger)return
  menuTrigger=trigger
  const box=trigger.getBoundingClientRect()
  const pointer=event.type==='contextmenu'&&(event.clientX||event.clientY)
  const left=pointer?event.clientX:box.left
  const top=pointer?event.clientY:box.bottom
  menuPosition.value={left:Math.max(8,Math.min(left,document.documentElement.clientWidth-184)),top:Math.max(8,Math.min(top,document.documentElement.clientHeight-62))}
  menuTarget.value=name
  nextTick(()=>menuDeleteItem.value?.focus())
}
function onOutsideMenu(event){
  if(menuTarget.value&&!contextMenu.value?.contains(event.target)&&!menuTrigger?.contains(event.target))closeMenu(false)
}
function onMenuKey(event){
  if(menuTarget.value&&event.key==='Escape'){event.preventDefault();closeMenu(true)}
}
function openDelete(name,origin){
  if(!name||deleteName.value)return
  deleteOrigin=origin
  deleteReturnFocus=origin==='menu'?menuTrigger:null
  closeMenu(false)
  if(origin==='settings')profileSettingsName.value=''
  deleteName.value=name
}
function deleteFromMenu(){const target=menuTarget.value;if(target)openDelete(target,'menu')}
function closeDelete(){
  const target=deleteName.value,trigger=deleteReturnFocus,origin=deleteOrigin
  deleteName.value='';deleteReturnFocus=null;deleteOrigin=''
  if(origin==='settings'&&profiles.value.some(p=>p.name===target)){profileSettingsName.value=target;nextTick(()=>document.querySelector('[data-test="desktop-profile-close"]')?.focus())}
  else restoreFocus(trigger)
}
async function deletedProfile(){
  deleteName.value='';deleteReturnFocus=null;deleteOrigin=''
  await refresh()
  if(!disposed)nextTick(()=>{const target=selectedName.value?document.querySelector('[data-test="desktop-select-'+selectedName.value+'"]'):document.querySelector('[data-test="desktop-add"]');target?.focus()})
}

const repairName = ref('')
const repairReport = ref(null)
function openRepair(fromDoctor=false) {
  const name=fromDoctor ? controls.doctor.profileName : selectedName.value
  if(!name)return
  repairReport.value=fromDoctor ? controls.doctor.report : null
  controls.closeDoctor()
  repairName.value=name
}
function closeRepair(){repairName.value='';repairReport.value=null;refresh()}
function openProfileSettings() { if (selected.value) profileSettingsName.value = selected.value.name }
function closeProfileSettings() { profileSettingsName.value = ''; refresh() }
async function refreshModelSettings() {
  try { aiConfigured.value = (await getAISettings()).configured === true }
  catch { aiConfigured.value = null }
}
function openModelSettings() { modelSettingsOpen.value = true }
function setModelConfigured(value) { aiConfigured.value = value === true }
function closeModelSettings() { modelSettingsOpen.value = false; refreshModelSettings() }
let disposed = false
let refreshSequence = 0
let timer
let runtimeRevision = 0
let statusInFlight = false

const selected = computed(() => profiles.value.find(p => p.name === selectedName.value) ?? null)
const snapshot = computed(() => runtime.value.find(r => r.profile_name === selectedName.value) ?? null)
const state = computed(() => snapshot.value?.state)
function verifiedReady(item){
  return item?.state==='READY' && item.runtime_present===true && item.process_alive===true
    && !!item.last_successful_probe_at && !Number.isNaN(new Date(item.last_successful_probe_at).valueOf())
}
const connected = computed(() => !statusError.value && !backendError.value && verifiedReady(snapshot.value))
const active = computed(() => ['STARTING','CONNECTING','READY','DEGRADED','STOPPING'].includes(state.value)
  || snapshot.value?.runtime_present === true || snapshot.value?.process_alive === true)
const statusLabel = computed(() => {
  if (backendError.value || statusError.value) return '状态未知'
  if (state.value === 'READY') return connected.value ? '已连接' : '待核验'
  if (snapshot.value && state.value === 'UNSUPERVISED') return formatRuntimeState(snapshot.value)
  if (snapshot.value) return formatRuntimeState(snapshot.value)
  return '未连接'
})
const action = computed(() => controls.stateFor(selectedName.value))
const currentError = computed(() => controls.actionErrors[selectedName.value])
const actionDisabled = computed(() => loading.value || !!backendError.value || !!statusError.value || action.value !== 'idle')
const controls = useRuntimeControls({onRuntimeUpdate(item) {
  if (disposed) return
  runtimeRevision++
  const idx = runtime.value.findIndex(r=>r.profile_name===item.profile_name)
  if (idx === -1) runtime.value.push(item)
  else runtime.value.splice(idx, 1, item)
}})

function select(name) {
  closeMenu(false)
  controls.closeDoctor()
  selectedName.value = name
  settingsOpen.value = false
}

async function refresh() {
  const sequence = ++refreshSequence
  loading.value = true
  const revision = runtimeRevision
  const [health, p, r] = await Promise.allSettled([getHealth(),listProfiles(),listRuntime()])
  if (disposed || sequence !== refreshSequence) return
  backendError.value = health.status === 'rejected' ? health.reason : p.status === 'rejected' ? p.reason : null
  statusError.value = r.status === 'rejected' ? r.reason : null
  if (p.status === 'fulfilled') {
    profiles.value = p.value
    if (!p.value.some(x=>x.name===selectedName.value)) selectedName.value = p.value[0]?.name || ''
  }
  if (r.status === 'fulfilled' && revision === runtimeRevision) runtime.value = r.value
  loading.value = false
}

async function updateStatuses() {
  if (disposed || statusInFlight || loading.value || backendError.value || Object.values(controls.actionState).some(s => s !== 'idle')) return
  statusInFlight = true
  const sequence = refreshSequence
  const revision = runtimeRevision
  try {
    const next = await listRuntime()
    if (disposed || sequence !== refreshSequence || revision !== runtimeRevision) return
    runtime.value = next
    statusError.value = null
  } catch (e) {
    if (!disposed && sequence === refreshSequence && revision === runtimeRevision) statusError.value = e
  } finally {
    statusInFlight = false
  }
}
function openSetup() { setupPhase.value = 1; setupOpen.value = true }
function closeSetup() { setupOpen.value = false; setupPhase.value = 1 }
function displayTime(value) {
  if (!value) return '\u6682\u65e0\u6570\u636e'
  const time = new Date(value)
  return Number.isNaN(time.valueOf()) ? value : time.toLocaleString('zh-CN', { hour12: false })
}
async function created(profile) {
  setupOpen.value = false
  await refresh()
  if (!disposed && profiles.value.some(p=>p.name===profile.name)) select(profile.name)
}
async function reconcile(name) {
  setupOpen.value = false
  await refresh()
  if (!disposed && profiles.value.some(p=>p.name===name)) select(name)
}
function mainAction() {
  if (!selected.value || actionDisabled.value) return
  if (active.value) controls.disconnect(selectedName.value)
  else controls.connect(selectedName.value)
}
function listLabel(name) {
  if (backendError.value || statusError.value) return '状态未知'
  const item = runtime.value.find(r=>r.profile_name===name)
  return item?.state === 'READY' ? (verifiedReady(item) ? '已连接' : '待核验') : item ? formatRuntimeState(item) : '未连接'
}
function listTone(name) {
  if (backendError.value || statusError.value) return 'muted'
  const item = runtime.value.find(r=>r.profile_name===name)
  return verifiedReady(item) ? 'good' : ['FAILED','DEGRADED'].includes(item?.state) ? 'bad' : 'muted'
}
onMounted(() => { refresh(); refreshModelSettings(); timer = setInterval(updateStatuses, 5000);document.addEventListener('pointerdown',onOutsideMenu);document.addEventListener('keydown',onMenuKey) })
onUnmounted(() => { disposed = true; ++refreshSequence; clearInterval(timer);document.removeEventListener('pointerdown',onOutsideMenu);document.removeEventListener('keydown',onMenuKey) })
</script>

<template>
  <div class="desktop-shell" :class="{ 'ai-open': aiOpen }" data-test="desktop-shell">
    <aside class="desktop-sidebar" :inert="setupOpen || modelSettingsOpen || !!profileSettingsName || !!repairName || !!deleteName">
      <div class="desktop-brand">
        <div class="desktop-logo" aria-hidden="true"><svg viewBox="0 0 32 32" fill="none"><path d="M7 10h7l4 12h7M7 22h7l4-12h7" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="6" cy="10" r="2" fill="currentColor"/><circle cx="26" cy="22" r="2" fill="currentColor"/><circle cx="6" cy="22" r="2" fill="currentColor"/><circle cx="26" cy="10" r="2" fill="currentColor"/></svg></div>
        <div><strong>Remote AI Bridge</strong><span>远程连接工具</span></div>
      </div>
      <div class="desktop-sidebar-heading"><span>服务器 <small>{{ profiles.length }}</small></span><button v-if="profiles.length" class="desktop-icon" data-test="desktop-add-sidebar" type="button" aria-label="添加服务器" :disabled="!!backendError" @click="openSetup">+</button></div>
      <nav v-if="profiles.length" class="desktop-server-list" aria-label="服务器列表">
        <div v-for="profile in profiles" :key="profile.name" class="desktop-server-row" :class="{selected:profile.name===selectedName}" @contextmenu.prevent="openMenu($event,profile.name)">
        <button type="button" class="desktop-server" :class="{ selected: profile.name === selectedName }" :aria-current="profile.name === selectedName ? 'true' : undefined" :data-test="'desktop-select-' + profile.name" @click="select(profile.name)">
          <span class="desktop-server-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none"><rect x="4" y="5" width="16" height="6" rx="2"/><rect x="4" y="13" width="16" height="6" rx="2"/><path d="M8 8h.01M8 16h.01"/></svg></span>
          <span class="desktop-server-copy"><strong>{{ profile.name }}</strong><small class="desktop-server-address">{{ profile.ssh_target }}{{ profile.ssh_port ? ':' + profile.ssh_port : '' }}</small><small><i class="desktop-dot" :class="listTone(profile.name)"></i>{{ listLabel(profile.name) }}</small></span>
        </button>
          <button class="desktop-server-more" type="button" :data-test="'desktop-more-' + profile.name" :aria-label="'更多操作：' + profile.name" aria-haspopup="menu" :aria-expanded="menuTarget===profile.name" @click="openMenu($event,profile.name)" @keydown.down.prevent="openMenu($event,profile.name)">⋯</button>
        </div>
      </nav>
      <p v-else class="desktop-sidebar-empty">{{ loading ? '正在读取配置…' : '还没有服务器' }}</p>
      <div class="desktop-sidebar-bottom">

        <div class="desktop-service"><i class="desktop-dot" :class="backendError ? 'bad' : loading ? 'muted' : 'good'"></i>{{ backendError ? '本地服务不可用' : loading ? '正在读取本地服务' : '本地服务正常' }}</div>
      </div>
    </aside>
    <main class="desktop-main" :inert="setupOpen || modelSettingsOpen || !!profileSettingsName || !!repairName || !!deleteName">
      <header class="desktop-topbar">
        <div><h1>远程连接</h1><p>管理服务器的 AI 网络访问</p></div>
        <div class="desktop-header-actions">
          <button class="desktop-secondary" data-test="desktop-refresh" type="button" :disabled="loading" @click="refresh">{{ loading ? '读取中…' : '刷新状态' }}</button>
          <button class="desktop-secondary" data-test="desktop-ai-settings" type="button" @click="openModelSettings">AI模型设置</button>
          <button v-if="selected" class="desktop-secondary" type="button" data-test="desktop-settings" @click="openProfileSettings">设置</button>
        </div>
      </header>
      <section v-if="backendError" class="desktop-alert" role="alert" data-test="desktop-backend-error"><strong>无法读取本地服务或服务器列表</strong><p>{{ backendError.message || backendError.code }}。请确认本地服务正常后刷新。</p></section>
      <section v-else-if="loading && !profiles.length" class="desktop-loading" role="status">正在加载服务器…</section>
      <section v-else-if="!selected" class="desktop-empty" data-test="desktop-empty">
        <div class="desktop-empty-symbol" aria-hidden="true"><svg viewBox="0 0 64 64" fill="none"><rect x="6" y="13" width="52" height="15" rx="5"/><rect x="6" y="36" width="52" height="15" rx="5"/><circle cx="15" cy="20.5" r="2"/><circle cx="15" cy="43.5" r="2"/><path d="M23 20.5h22M23 43.5h22"/></svg></div>
        <h2>添加你的第一台服务器</h2>
        <p>只需提供 SSH 地址、用户名和首次认证信息，即可配置反向代理连接。请先启动 Windows 本地代理。</p>
        <button type="button" class="desktop-primary" data-test="desktop-add" @click="openSetup">＋ 添加服务器</button>
        <small>凭据仅在本地管理，AI 诊断需要另行确认。</small>
      </section>
      <template v-else>
        <section class="desktop-connection" data-test="desktop-connection">
          <header class="desktop-connection-header"><div><p class="desktop-caption">当前服务器</p><h2>{{ selected.name }}</h2><p>{{ selected.ssh_target }}{{ selected.ssh_port ? ':' + selected.ssh_port : '' }}</p></div>
            <span class="desktop-status-pill" :class="connected ? 'is-good' : ['FAILED','DEGRADED'].includes(state) ? 'is-bad' : ''"><i class="desktop-dot" :class="connected ? 'good' : ['FAILED','DEGRADED'].includes(state) ? 'bad' : 'muted'"></i>{{ statusLabel }}</span>
          </header>
          <div class="desktop-state-main">
            <div class="desktop-state-symbol" :class="connected ? 'is-good' : ''" aria-hidden="true"><svg viewBox="0 0 48 48" fill="none"><path d="M24 5v18M14 10a17 17 0 1 0 20 0" stroke="currentColor" stroke-width="3" stroke-linecap="round"/></svg></div>
            <div>
              <h3 data-test="desktop-status">{{ statusLabel }}</h3>
              <p v-if="statusError">无法获取最新运行状态，请刷新后再执行连接操作。</p>
              <p v-else-if="connected">最近核验通过，时间见下方。后续请求是否成功以实际为准。</p>
              <p v-else-if="snapshot?.process_alive === true">SSH 进程已核验仍在运行，但完整代理链路尚待核验。</p>
              <p v-else-if="active">后台正在处理连接或存在运行记录，请先核实状态。</p>
              <p v-else>点击连接，建立从远程服务器到 Windows 本地代理的通道。</p>
            </div>

          </div>
          <div v-if="currentError" class="desktop-alert" role="alert"><strong>{{ currentError.code }}</strong><p>{{ currentError.message }}</p></div>
          <div class="desktop-metrics">
            <div><span>服务器地址</span><strong>{{ selected.host || selected.ssh_target || '暂无数据' }}</strong></div>
            <div><span>SSH 端口</span><strong>{{ selected.ssh_port ?? '未提供' }}</strong></div>
            <div><span>最近探测成功</span><strong class="desktop-metric-time">{{ statusError ? '状态未知' : displayTime(snapshot?.last_successful_probe_at) }}</strong></div>
          </div>
          <div class="desktop-connection-footer">
            <span>状态异常？运行诊断检查连接链路。</span>
            <div class="desktop-connection-actions"><button type="button" data-test="desktop-repair" class="desktop-secondary" :disabled="actionDisabled" @click="openRepair(false)">故障处理</button><button type="button" data-test="desktop-doctor" class="desktop-secondary" :disabled="actionDisabled" @click="controls.diagnose(selectedName)">运行诊断</button>
              <button type="button" class="desktop-primary desktop-main-action" :class="{ 'is-disconnect': active }" data-test="desktop-main-action" :disabled="actionDisabled" @click="mainAction">{{ action === 'connecting' ? '正在连接…' : action === 'disconnecting' ? '正在断开…' : active ? '断开连接' : '连接服务器' }}</button>
            </div>
          </div>
        </section>
        <section class="desktop-tunnel-card" aria-labelledby="desktop-tunnel-title">
          <h3 id="desktop-tunnel-title">隧道信息</h3><p>本地代理与远程环回端点</p>
          <div class="desktop-connection-path">
            <div><span>Windows 本地代理</span><strong>{{ selected.local_proxy_host }}:{{ selected.local_proxy_port }}</strong></div>
            <span class="desktop-path-arrow" aria-hidden="true">→</span>
            <div><span>远程服务器环回代理</span><strong>{{ selected.remote_bind_host }}:{{ snapshot?.remote_port ?? selected.remote_port }}</strong></div>
          </div>
        </section>
        <details class="desktop-details" :open="settingsOpen" @toggle="settingsOpen = $event.target.open">
          <summary data-test="desktop-advanced-settings">连接设置与运行信息 <span>高级</span></summary>
          <dl class="desktop-dl">
            <div><dt>本地代理端口</dt><dd>{{ selected.local_proxy_port }}</dd></div>
            <div><dt>远端端口</dt><dd>{{ selected.remote_port }}</dd></div>
            <div><dt>自动重连</dt><dd>{{ selected.auto_reconnect ? '开启' : '关闭' }}</dd></div>
            <div><dt>客户端运行记录</dt><dd>{{ statusError ? '状态未知' : formatRuntimeMessage(snapshot?.message) || '暂无' }}</dd></div>
            <div><dt>异常代码</dt><dd>{{ snapshot?.error_code || '无' }}</dd></div>
          </dl>
          <button type="button" class="desktop-secondary desktop-link" data-test="desktop-profile-details" @click="openProfileSettings">配置详情</button>
        </details>
        <button type="button" class="desktop-details desktop-ai-entry" data-test="desktop-ai" :aria-expanded="aiOpen" @click="aiOpen = !aiOpen">
          <span><span class="desktop-chevron" aria-hidden="true">›</span> AI 连接助手与故障诊断</span><span class="desktop-assistant-tag">可选</span>
        </button>
        <details class="desktop-details desktop-record-card" data-test="desktop-runtime-record" aria-labelledby="desktop-runtime-record-title">
          <summary id="desktop-runtime-record-title">最近运行记录 <span>高级</span></summary>
          <p v-if="statusError">无法获取最新记录</p>
          <div v-else-if="snapshot?.message || snapshot?.updated_at" class="desktop-record-line"><span>{{ displayTime(snapshot?.updated_at) }}</span><strong>{{ formatRuntimeMessage(snapshot?.message) }}</strong></div>
          <p v-else>暂无运行记录</p>
        </details>
      </template>
      <footer class="desktop-footer">本地工具 · SSH 反向代理</footer>
    </main>
    <div id="desktop-ai-drawer" class="desktop-ai-slot" data-test="desktop-ai-drawer" :aria-hidden="!aiOpen" :inert="!aiOpen || modelSettingsOpen || !!profileSettingsName || !!repairName || !!deleteName">
      <DesktopAIDrawer :configured="aiConfigured" @settings="openModelSettings" @configuration-missing="aiConfigured = false" :open="aiOpen" :profile="setupOpen ? null : selected" :mode="setupOpen ? 'setup' : selected ? 'connected' : 'empty'" :step="setupPhase" :runtime="setupOpen || backendError || statusError ? null : snapshot" @close="aiOpen = false" @refresh="refresh" />
    </div>
    <button class="desktop-float-ai" type="button" data-test="desktop-ai-toggle" aria-label="AI 助手" aria-controls="desktop-ai-drawer" :aria-expanded="aiOpen" :disabled="modelSettingsOpen || !!profileSettingsName || !!repairName || !!deleteName" @click="aiOpen = !aiOpen">
      <svg viewBox="0 0 32 32" fill="none" aria-hidden="true"><rect x="6" y="9" width="20" height="17" rx="6" stroke="currentColor" stroke-width="2"/><path d="M16 9V5m0 0h3M11 16h.01m10 0h.01M12 21h8" stroke="currentColor" stroke-linecap="round" stroke-width="2.5"/><circle cx="16" cy="5" r="1.5" fill="currentColor"/></svg>
      <span>AI 助手</span>
    </button>
    <DesktopSetup v-if="setupOpen" :assistant-open="aiOpen" @step="setupPhase = $event" @close="closeSetup" @created="created" @reconcile="reconcile" />
    <DesktopRepair v-if="repairName" :name="repairName" :initial-report="repairReport" @close="closeRepair" @changed="refresh" />
    <div v-if="menuTarget" ref="contextMenu" class="desktop-profile-context-menu" role="menu" data-test="desktop-profile-context-menu" :style="{left:menuPosition.left+'px',top:menuPosition.top+'px'}" :aria-label="menuTarget+' 配置操作'">
      <button ref="menuDeleteItem" class="desktop-context-delete" role="menuitem" type="button" data-test="desktop-context-delete" @click="deleteFromMenu">删除配置</button>
    </div>
    <DesktopProfileDelete v-if="deleteName" :key="deleteName" :name="deleteName" @close="closeDelete" @changed="refresh" @deleted="deletedProfile" />
    <DesktopProfileSettings v-if="profileSettingsName" :name="profileSettingsName" @close="closeProfileSettings" @changed="refresh" @delete="openDelete($event,'settings')" />
    <AIModelSettings v-if="modelSettingsOpen" @changed="setModelConfigured" @close="closeModelSettings" />
    <DoctorPanel compact @repair="openRepair(true)" :state="controls.doctor" @close="controls.closeDoctor" @retry="controls.diagnose" />
  </div>
</template>

<style scoped>
.desktop-shell{display:grid;min-height:100vh;background:#f5f6f8;color:#202938;font:14px/1.5 "Segoe UI","Microsoft YaHei",sans-serif;}
.desktop-sidebar{background:#f0f2f5;border-right:1px solid #dfe3e9;display:flex;flex-direction:column;min-height:100vh;padding:22px 14px 16px;position:sticky;top:0;height:100vh;}
.desktop-brand{display:flex;align-items:center;gap:10px;padding:0 8px 26px;}
.desktop-logo{width:38px;height:38px;border-radius:10px;background:#2c5fb6;color:white;display:grid;place-items:center;flex:none;}
.desktop-logo svg{width:28px;height:28px}
.desktop-brand strong{font-size:13px;display:block;line-height:1.2;white-space:nowrap;font-weight:650}.desktop-brand span{display:block;font-size:11px;color:#6c7687;margin-top:4px;}
.desktop-sidebar-heading{display:flex;align-items:center;justify-content:space-between;color:#687486;font-weight:600;font-size:12px;padding:8px 9px;}
.desktop-sidebar-heading small{margin-left:5px;color:#8994a4}
.desktop-icon{font-size:20px;display:grid;place-items:center;width:28px;height:28px;padding:0;background:transparent;border:1px solid transparent;border-radius:6px;color:#526175;line-height:1;}
.desktop-icon:hover{border-color:#d5dde8;background:white;}
.desktop-server-list{display:flex;flex-direction:column;gap:3px;overflow:auto;}
.desktop-server{border:1px solid transparent;background:transparent;border-radius:9px;display:flex;gap:10px;align-items:center;text-align:left;color:#26364a;padding:11px 9px;min-width:0;}
.desktop-server:hover{background:#e8ecf2}.desktop-server.selected{background:#e2eafa;border-color:#d7e3f8;color:#244c97}
.desktop-server-icon{display:grid;place-items:center;width:32px;height:32px;background:#fff;border:1px solid #e2e7ed;border-radius:7px;flex:none}
.desktop-server-icon svg{width:22px;height:22px;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;}
.desktop-server-copy{min-width:0;display:flex;flex-direction:column;gap:2px}.desktop-server-copy strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;font-weight:600}.desktop-server-copy small{display:flex;align-items:center;gap:5px;font-size:11px;color:#67758a}
.desktop-sidebar-empty{font-size:12px;color:#8b95a4;margin:10px 9px}
.desktop-sidebar-bottom{margin-top:auto;padding:12px 9px 0;border-top:1px solid #dfe4eb;}
.desktop-sidebar-link{display:flex;justify-content:space-between;font-size:12px;color:#5e6f86;text-decoration:none;padding:5px 0 12px}.desktop-sidebar-link:hover{color:#2459af}
.desktop-service{display:flex;align-items:center;gap:7px;color:#637186;font-size:11px;}
.desktop-dot{display:inline-block;width:7px;height:7px;border-radius:100%;background:#9ca6b5;flex:none}.desktop-dot.good{background:#25945b}.desktop-dot.bad{background:#c24b44}
.desktop-main{width:100%;max-width:1110px;padding:32px 38px 20px;margin:auto;align-self:start;min-height:100vh;display:flex;flex-direction:column;}
.desktop-topbar{display:flex;align-items:center;justify-content:space-between;gap:20px;margin-bottom:26px;}
.desktop-topbar h1{font-size:26px;letter-spacing:-.4px;font-weight:650;margin:0 0 4px}.desktop-topbar p{font-size:13px;color:#697587;margin:0;}
.desktop-header-actions{display:flex;gap:8px;}
.desktop-primary,.desktop-secondary{display:inline-block;border-radius:8px;padding:10px 15px;border:1px solid transparent;font-size:13px;font-weight:600;line-height:1.3;white-space:nowrap;text-decoration:none;}
.desktop-primary{background:#2b5fba;color:#fff}.desktop-primary:not(:disabled):hover{background:#214c9b}
.desktop-secondary{background:#fff;border-color:#dce1e8;color:#344054}.desktop-secondary:not(:disabled):hover{background:#f2f5f9}
.desktop-empty,.desktop-loading{min-height:390px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;background:#fff;border:1px solid #e0e5ec;border-radius:14px;padding:40px;}
.desktop-empty-symbol{display:grid;place-items:center;background:#eef3fc;border:1px solid #e2eaf8;border-radius:16px;width:82px;height:82px;margin-bottom:20px;color:#4873bd}.desktop-empty-symbol svg{width:47px;height:47px;stroke:currentColor;stroke-width:2.1;stroke-linecap:round;}
.desktop-empty h2{font-size:22px;line-height:1.3;margin:0 0 10px;font-weight:650}
.desktop-empty p{max-width:420px;font-size:14px;color:#687487;line-height:1.8;margin:0 0 24px}.desktop-empty small{font-size:11px;color:#8a95a5;margin-top:13px}
.desktop-loading{min-height:300px;color:#8090a2}
.desktop-connection{border:1px solid #dfe4eb;background:white;border-radius:14px;padding:25px 26px}
.desktop-connection-header{display:flex;align-items:center;justify-content:space-between;gap:12px;}
.desktop-caption{color:#7c8797;font-size:12px;margin:0 0 4px;font-weight:550}.desktop-connection-header h2{font-size:22px;line-height:1.3;margin:0 0 5px;font-weight:650;overflow-wrap:anywhere}.desktop-connection-header p:not(.desktop-caption){font-size:13px;color:#748194;margin:0;overflow-wrap:anywhere}
.desktop-status-pill{display:flex;align-items:center;gap:7px;font-size:12px;background:#f2f4f7;color:#667487;white-space:nowrap;padding:5px 10px;border-radius:20px}.desktop-status-pill.is-good{background:#e9f6ef;color:#267c4d}.desktop-status-pill.is-bad{background:#fff0ed;color:#b64b43}
.desktop-state-main{display:grid;grid-template-columns:64px minmax(0,1fr) auto;align-items:center;gap:14px;padding:24px 0;}
.desktop-state-symbol{display:grid;place-items:center;width:64px;height:64px;border-radius:16px;background:#f0f3f7;color:#8a9aae}.desktop-state-symbol.is-good{background:#e8f6ee;color:#26834f}.desktop-state-symbol svg{width:37px;height:37px;}
.desktop-state-main h3{font-size:23px;font-weight:650;margin:0 0 5px}.desktop-state-main p{font-size:13px;color:#6e7b8e;line-height:1.65;margin:0;}
.desktop-main-action{min-width:118px;padding:12px 20px}.desktop-main-action.is-disconnect{background:#fff;color:#36465c;border-color:#d7dfeb}.desktop-main-action.is-disconnect:not(:disabled):hover{background:#f1f4f8}
.desktop-connection-path{display:flex;align-items:center;gap:16px;border:1px solid #e7ebf1;background:#f8fafc;border-radius:10px;padding:15px 17px}
.desktop-connection-path > div{flex:1;min-width:0}.desktop-connection-path span:not(.desktop-path-arrow){display:block;font-size:12px;color:#718093;white-space:nowrap}.desktop-connection-path strong{display:block;font-weight:600;font-size:14px;overflow-wrap:anywhere;margin-top:3px;color:#34465e;font-variant-numeric:tabular-nums;}
.desktop-path-arrow{color:#93a1b4;font-size:19px}
.desktop-connection-footer{display:flex;justify-content:space-between;align-items:center;gap:12px;padding-top:18px;color:#738094;font-size:12px}
.desktop-details{margin-top:13px;border:1px solid #e0e5eb;background:white;border-radius:10px;padding:14px 16px;color:#475569;font-size:13px}
.desktop-details summary{font-weight:600;cursor:pointer;color:#344054}.desktop-details summary span{float:right;font-weight:400;color:#8b97a8}.desktop-details[open] summary{margin-bottom:14px}
.desktop-dl{display:grid;grid-template-columns:1fr 1fr;gap:10px 16px;margin:0 0 16px;overflow-wrap:anywhere}.desktop-dl dt{font-size:12px;color:#8390a2}.desktop-dl dd{font-size:13px;color:#344054;margin:4px 0}
.desktop-link{margin:0 7px 5px 0}.desktop-alert{background:#fff3e9;border:1px solid #f4d7bf;color:#9a4f1c;border-radius:8px;padding:10px 12px;overflow-wrap:anywhere;margin:0 0 12px}.desktop-alert p{margin:3px 0 0;font-size:13px}
.desktop-footer{margin-top:auto;text-align:center;padding-top:23px;font-size:11px;color:#8e98a7;}

/* The legacy Doctor component remains unchanged; only its desktop instance is themed. */
.desktop-shell :deep(.doctor-backdrop){background:rgba(17,24,39,.35);overflow:hidden;}
.desktop-shell :deep(.doctor-panel){display:flex;flex-direction:column;width:min(610px,94vw);height:calc(100dvh - 24px);max-height:calc(100dvh - 24px);margin:12px;background:#fff;color:#253042;border:1px solid #dfe3ea;border-radius:14px;box-shadow:0 18px 55px #11182726;overflow:hidden;}
.desktop-shell :deep(.doctor-header),.desktop-shell :deep(.doctor-actions){flex:0 0 auto;background:#fff;border-color:#e0e5ec;}
.desktop-shell :deep(.doctor-header){padding:20px 24px 16px;}
.desktop-shell :deep(.doctor-title-copy h2){color:#202938;font-size:23px;}
.desktop-shell :deep(.doctor-title-copy > p){color:#526175;font-size:12px;}
.desktop-shell :deep(.doctor-summary){flex:0 0 auto;background:#e9f6ef;border:1px solid #cde7d8;margin:14px 20px 0;}
.desktop-shell :deep(.doctor-summary.has-failure){background:#fff0ed;border-color:#f5d3cd;}
.desktop-shell :deep(.doctor-summary.has-unverified){background:#F3F4F6;border-color:#E5E7EB;}
.desktop-shell :deep(.doctor-summary.has-unverified .doctor-summary-mark){border-color:#64748B;box-shadow:none;}
.desktop-shell :deep(.doctor-summary.has-unverified .doctor-summary-status strong){color:#475569;}
.desktop-shell :deep(.doctor-human-explanation){padding:12px;background:#F5F7FA;border-radius:8px;color:#374151;font-size:14px;line-height:1.65;margin:0 0 8px;}
.desktop-shell :deep(.doctor-summary-status span),.desktop-shell :deep(.doctor-summary-counts span){color:#526175;font-size:11px;}
.desktop-shell :deep(.doctor-summary-status strong){color:#276d49;font-size:14px;}
.desktop-shell :deep(.doctor-summary.has-failure .doctor-summary-status strong){color:#9c342e;}
.desktop-shell :deep(.doctor-summary-counts strong){color:#253042;font-size:18px;}
.desktop-shell :deep(.doctor-summary-mark){border-color:#25945b;}
.desktop-shell :deep(.doctor-summary.has-failure .doctor-summary-mark){border-color:#be433c;}
.desktop-shell :deep(.doctor-body){flex:1 1 auto;min-height:0;max-height:none;overflow-y:auto;padding:16px 20px 8px;scrollbar-color:#aeb8c5 #f4f6f9;}
.desktop-shell :deep(.doctor-check){border-color:#e5e9ef;background:transparent;padding:14px 2px;}
.desktop-shell :deep(.doctor-check-index){color:#64748b;font-size:11px;font-weight:650;}
.desktop-shell :deep(.doctor-check-heading strong){color:#253042;font-size:14px;}
.desktop-shell :deep(.doctor-check-heading > div > span),.desktop-shell :deep(.doctor-check > .doctor-check-main > p){color:#526175;font-size:12px;}
.desktop-shell :deep(.doctor-detail-label){color:#475569;font-weight:600;font-size:12px;margin-top:12px;}
.desktop-shell :deep(.doctor-check dl div){align-items:baseline;}
.desktop-shell :deep(.doctor-check dt),.desktop-shell :deep(.doctor-check dd){font-size:12px;color:#475569;overflow-wrap:anywhere;}
.desktop-shell :deep(.doctor-check dd){color:#263449;font-weight:600;}
.desktop-shell :deep(.check-status){font-size:12px;align-self:start;}
.desktop-shell :deep(.check-pass){background:#e7f6ed;color:#276d49;}
.desktop-shell :deep(.check-fail){background:#fff0ed;color:#a93c34;}
.desktop-shell :deep(.check-skip),.desktop-shell :deep(.check-unknown){background:#edf1f5;color:#526175;}
.desktop-shell :deep(.doctor-loading-state strong){color:#253042;font-size:14px;}
.desktop-shell :deep(.doctor-loading-state p){color:#526175;font-size:12px;}
.desktop-shell :deep(.doctor-error){background:#fff0ed;color:#9c342e;border-color:#f5d3cd;}
.desktop-shell :deep(.doctor-error-mark){background:#b7463d;}
.desktop-shell :deep(.doctor-actions){padding:12px 20px 16px;min-height:60px;}
.desktop-shell :deep(.doctor-actions button){height:36px;font-size:13px;border-radius:8px;line-height:1.3;padding:8px 14px;}
.desktop-shell :deep(.doctor-actions .primary-button){background:#2b5fba;color:#fff;border-color:#2b5fba;}
.desktop-shell :deep(.doctor-actions .secondary-button),.desktop-shell :deep(.doctor-header .close-button){background:#fff!important;color:#344054!important;border-color:#dce1e8!important;}
.desktop-shell :deep(.doctor-actions .secondary-button:hover),.desktop-shell :deep(.doctor-header .close-button:hover){background:#f2f5f9!important;}
@media(max-width:850px){.desktop-main{padding:24px}.desktop-state-main{grid-template-columns:56px 1fr}.desktop-main-action{grid-column:2;justify-self:start}.desktop-state-symbol{width:56px;height:56px}.desktop-server-copy strong{font-size:12px}.desktop-connection{padding:20px}.desktop-topbar h1{font-size:22px}}

/* R5 reference layout: 240px navigation, flexible work area, 360px opt-in assistant. */
.desktop-shell{--desktop-nav-width:240px;--desktop-ai-width:0px;width:100%;min-width:0;max-width:none;margin:0;grid-template-columns:240px minmax(0,1fr) var(--desktop-ai-width);grid-template-rows:minmax(100vh,auto);justify-items:stretch;justify-content:start;align-items:start;background:#F5F7FA;color:#1F2937;font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",Roboto,sans-serif;}
.desktop-shell.ai-open{--desktop-ai-width:360px}
.desktop-sidebar{grid-column:1;grid-row:1;left:0;width:240px;min-width:0;margin:0;padding:20px 14px 16px;background:#F3F5F8;border-color:#E5E7EB}
.desktop-logo{background:#2563EB;border-radius:8px}
.desktop-brand{padding-bottom:28px}
.desktop-brand strong{color:#1F2937}
.desktop-brand span,.desktop-sidebar-heading,.desktop-sidebar-empty,.desktop-service{color:#6B7280}
.desktop-server{position:relative;padding:10px 12px}
.desktop-server.selected{background:#E7EEFD;border-color:transparent;color:#2563EB}
.desktop-server.selected::before{content:"";position:absolute;left:0;top:8px;bottom:8px;width:3px;background:#2563EB;border-radius:0 4px 4px 0}
.desktop-server-icon{background:#fff;border-color:#E5E7EB}
.desktop-server-copy .desktop-server-address{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#6B7280}
.desktop-dot.good{background:#10B981}.desktop-dot.bad{background:#EF4444}
.desktop-sidebar-bottom{border-color:#E5E7EB}
.desktop-main{grid-column:2;grid-row:1;min-width:0;width:100%;max-width:none;padding:24px 24px 18px;margin:0}
.desktop-topbar{margin-bottom:20px;gap:12px}
.desktop-topbar h1{font-size:24px;font-weight:600;color:#1F2937;letter-spacing:0}
.desktop-topbar p{color:#6B7280;font-size:12px}
.desktop-header-actions{gap:8px;flex-shrink:0}
.desktop-primary,.desktop-secondary{height:40px;padding:10px 16px;display:inline-flex;align-items:center;justify-content:center;border-radius:8px;font-size:13px}
.desktop-primary{background:#2563EB;border-color:#2563EB;color:#fff}.desktop-primary:not(:disabled):hover{background:#1D4ED8}
.desktop-secondary,.desktop-main-action.is-disconnect{background:#fff;border-color:#E5E7EB;color:#374151}
.desktop-empty,.desktop-loading{background:#fff;border:1px solid #E5E7EB;border-radius:12px;min-height:420px;padding:36px 24px}
.desktop-empty-symbol{width:78px;height:78px;background:#EDF3FF;color:#2563EB;border:none;border-radius:14px}
.desktop-empty h2{font-size:22px;font-weight:600;color:#1F2937}
.desktop-empty p{font-size:14px;color:#6B7280;max-width:460px;margin-bottom:21px}
.desktop-empty small{font-size:12px;color:#6B7280;margin-top:24px}
.desktop-connection,.desktop-tunnel-card,.desktop-record-card{padding:24px;background:#fff;border:1px solid #E5E7EB;border-radius:12px}
.desktop-connection-header .desktop-caption{font-size:12px;color:#6B7280}
.desktop-connection-header h2{font-size:21px;font-weight:600;color:#1F2937}
.desktop-connection-header p:not(.desktop-caption){color:#6B7280}
.desktop-status-pill{padding:4px 12px;background:#F3F4F6;color:#4B5563}.desktop-status-pill.is-good{background:#ECFDF5;color:#047857}.desktop-status-pill.is-bad{background:#FEF2F2;color:#B91C1C}
.desktop-state-main{grid-template-columns:48px minmax(0,1fr);gap:14px;padding:22px 0 16px}
.desktop-state-symbol{background:#F3F4F6;color:#64748B;width:48px;height:48px;border-radius:12px}
.desktop-state-symbol.is-good{background:#ECFDF5;color:#047857}.desktop-state-symbol svg{width:30px;height:30px}
.desktop-state-main h3{font-size:19px;font-weight:600;color:#1F2937}
.desktop-state-main p{font-size:12px;color:#6B7280}
.desktop-metrics{display:grid;grid-template-columns:1fr .6fr 1.1fr;gap:15px;padding:14px 0;border-top:1px solid #E5E7EB;border-bottom:1px solid #E5E7EB}
.desktop-metrics div{min-width:0}.desktop-metrics span{display:block;font-size:12px;color:#6B7280}.desktop-metrics strong{display:block;font-size:16px;color:#1F2937;overflow-wrap:anywhere;margin-top:4px;font-variant-numeric:tabular-nums;font-weight:600}.desktop-metrics strong.desktop-metric-time{font-size:13px}
.desktop-connection-footer{padding-top:16px;color:#6B7280;gap:10px}
.desktop-connection-actions{display:flex;gap:8px;flex-shrink:0;flex-wrap:wrap}
.desktop-main-action{min-width:0;white-space:nowrap;padding:10px 16px}
.desktop-tunnel-card,.desktop-record-card{margin-top:20px}
.desktop-tunnel-card h3,.desktop-record-card h3{font-size:16px;font-weight:600;color:#1F2937;margin:0 0 4px}
.desktop-tunnel-card p,.desktop-record-card p{font-size:12px;color:#6B7280;margin:0 0 10px}
.desktop-connection-path{background:#F5F7FA;border-color:#E5E7EB;padding:14px 16px}
.desktop-connection-path div span:not(.desktop-path-arrow){white-space:normal;color:#6B7280;font-size:12px}
.desktop-connection-path strong{color:#1F2937;font-size:16px;font-weight:600}
.desktop-path-arrow{color:#2563EB}
.desktop-details{margin-top:12px;border-color:#E5E7EB;border-radius:8px;padding:13px 15px}
.desktop-details summary{color:#374151;font-weight:600}
.desktop-ai-entry{display:flex;align-items:center;justify-content:space-between;width:100%;text-align:left;color:#374151;font-weight:600}
.desktop-ai-entry:hover{background:#F3F6FD}
.desktop-chevron{color:#6B7280;font-size:17px;margin-right:6px}
.desktop-assistant-tag{color:#6B7280;font-size:12px;font-weight:400}
.desktop-record-card{padding:13px 15px}
.desktop-record-card p{margin:3px 0 0}
.desktop-record-line{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 16px;margin-top:12px;font-size:12px}
.desktop-record-line span{color:#6B7280}.desktop-record-line strong{font-size:13px;color:#374151;font-weight:500}
.desktop-ai-slot{grid-column:3;grid-row:1;min-width:0;position:sticky;top:0;height:100vh;height:100dvh;align-self:start;overflow:hidden;background:#fff;visibility:hidden;z-index:110}
.desktop-shell.ai-open .desktop-ai-slot{visibility:visible;border-left:1px solid #E5E7EB}
.desktop-float-ai{position:fixed;right:calc(var(--desktop-ai-width) + 20px);bottom:31px;width:46px;height:46px;display:grid;place-items:center;border:1px solid #2563EB;border-radius:50%;color:white;background:#2563EB;box-shadow:0 4px 14px #2563EB35;z-index:120;transition:right 200ms ease-out,transform 150ms ease-out;}
.desktop-float-ai:hover{transform:scale(1.06);background:#1D4ED8}
.desktop-float-ai svg{width:28px;height:28px}
.desktop-float-ai span{position:absolute;top:49px;white-space:nowrap;color:#374151;background:#F5F7FA;font-size:11px;line-height:16px;font-weight:600;padding:0 2px;border-radius:4px;}
.desktop-shell :deep(.doctor-backdrop){z-index:130}
@media(max-width:1120px){
  .desktop-shell.ai-open .desktop-main{padding:20px 16px}
  .desktop-shell.ai-open .desktop-topbar{flex-wrap:wrap}
  .desktop-shell.ai-open .desktop-connection,.desktop-shell.ai-open .desktop-tunnel-card,.desktop-shell.ai-open .desktop-record-card{padding:17px}
  .desktop-shell.ai-open .desktop-connection-footer{flex-wrap:wrap}
  .desktop-shell.ai-open .desktop-metrics{grid-template-columns:1fr 1fr}
  .desktop-shell.ai-open .desktop-metrics div:last-child{grid-column:1/-1}
  .desktop-shell.ai-open .desktop-connection-path{flex-wrap:wrap}
}
@media(prefers-reduced-motion:reduce){.desktop-shell,.desktop-float-ai{transition:none}}

/* Desktop only: native Windows typography, no downloaded fonts or simulated scaling. */
.desktop-shell{font-family:"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-size:14px;line-height:1.55;font-synthesis:none;}
.desktop-brand strong{font-size:14px;font-weight:600}
.desktop-brand span,.desktop-server-copy small,.desktop-service,.desktop-sidebar-empty,.desktop-topbar p,.desktop-caption,.desktop-metrics span,.desktop-connection-path div span:not(.desktop-path-arrow){font-size:12px;color:#4B5563;line-height:1.5}
.desktop-server-copy strong,.desktop-secondary,.desktop-primary,.desktop-details,.desktop-state-main p{font-size:14px;line-height:1.5}
.desktop-topbar h1{font-size:24px;font-weight:600}
.desktop-connection-header h2,.desktop-empty h2{font-size:22px;font-weight:600;line-height:1.4}
.desktop-connection-footer{flex-wrap:wrap;font-size:13px;line-height:1.55;color:#4B5563}
.desktop-connection-actions{flex-shrink:1;justify-content:flex-end}
.desktop-float-ai{transition:right 150ms ease-out}
.desktop-float-ai:hover{transform:none}
.desktop-float-ai span{font-size:12px}
.desktop-footer,.desktop-empty small,.desktop-record-card p,.desktop-record-line,.desktop-assistant-tag{font-size:12px;color:#4B5563}
.desktop-shell :deep(.doctor-actions){flex-wrap:wrap}
.desktop-shell :deep(.doctor-check-heading strong){font-size:14px}
.desktop-shell :deep(.doctor-check-heading > div > span),.desktop-shell :deep(.doctor-check > .doctor-check-main > p){font-size:13px;line-height:1.6}

/* Desktop-only finish: native light scrollbar and a single accessible AI affordance. */
:global(html:has(.desktop-shell)){color-scheme:light;scrollbar-color:#CBD5E1 #F5F7FA;scrollbar-width:thin}
:global(body:has(.desktop-shell)){color-scheme:light;scrollbar-color:#CBD5E1 #F5F7FA;scrollbar-width:thin}
.desktop-shell{color-scheme:light;scrollbar-color:#CBD5E1 #F5F7FA}
.desktop-shell :deep(.desktop-ai-body),.desktop-shell :deep(.doctor-body),.desktop-shell :deep(.desk-modal),.desktop-shell :deep(.profile-settings-body),.desktop-shell :deep(.model-settings-dialog),.desktop-shell :deep(.repair-body),.desktop-shell :deep(.desktop-server-list){scrollbar-color:#CBD5E1 #F5F7FA;scrollbar-width:thin}
.desktop-main,.desktop-shell.ai-open .desktop-main{padding-bottom:96px}
.desktop-details summary,.desktop-ai-entry{padding-right:65px}
.desktop-float-ai{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;width:66px;height:72px;right:calc(var(--desktop-ai-width) + 12px);bottom:16px;padding:0;background:transparent;border:0;border-radius:12px;box-shadow:none;color:#fff}
.desktop-float-ai:hover{background:transparent;transform:none}
.desktop-float-ai svg{display:block;width:46px;height:46px;padding:9px;background:#2563EB;border-radius:50%;color:#fff;box-shadow:0 4px 14px #2563EB35;flex:none}
.desktop-float-ai:hover svg{background:#1D4ED8}
.desktop-float-ai span{position:static;display:block;padding:0;background:transparent;color:#374151;line-height:18px;font-size:12px;font-weight:600;white-space:nowrap}

.desktop-server-row{position:relative;display:flex;align-items:center;gap:2px;border-radius:9px;min-width:0}
.desktop-server-row.selected{background:#E7EEFD}
.desktop-server-row>.desktop-server{flex:1;min-width:0;text-align:left}
.desktop-server-row>.desktop-server.selected{background:transparent}
.desktop-server-more{width:27px;height:30px;flex:0 0 27px;margin-right:5px;display:grid;place-items:center;padding:0;color:#475569;border:1px solid transparent;border-radius:6px;background:transparent;font-size:20px;line-height:1}
.desktop-server-more:hover,.desktop-server-more:focus-visible{background:#fff;border-color:#CBD5E1;color:#1F2937}
.desktop-profile-context-menu{position:fixed;z-index:140;min-width:176px;padding:5px;background:#fff;border:1px solid #E5E7EB;box-shadow:0 5px 18px #11182722;border-radius:8px}
.desktop-context-delete{width:100%;border:0;background:transparent;border-radius:5px;text-align:left;padding:9px 12px;font-size:14px;color:#B91C1C;font-weight:500}
.desktop-context-delete:hover,.desktop-context-delete:focus-visible{background:#FEF2F2;color:#991B1B}
.desktop-shell :deep(.delete-dialog){scrollbar-color:#CBD5E1 #F5F7FA;scrollbar-width:thin}
</style>
