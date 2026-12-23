<script setup>
import { computed, onMounted, onBeforeUnmount, reactive, ref } from 'vue'
import { getProfile, getRuntime, updateProfile } from '../api/rab.js'
const props=defineProps({name:{type:String,required:true}})
const emit=defineEmits(['close','changed','delete'])
const profile=ref(null)
const runtime=ref(null)
const loading=ref(true),saving=ref(false)
const notice=ref(''),error=ref(null),uncertain=ref(false)
const form=reactive({local_proxy_port:0,remote_port:0,endpoint_probe_url:'',auto_reconnect:true})
let sequence=0,disposed=false
const busy=computed(()=>loading.value || saving.value)
const managed=computed(()=>profile.value?.profile_type==='managed'||profile.value?.schema_version===2)
function safeRuntime(value) {
  return value?.profile_name===props.name && ['STOPPED','UNSUPERVISED'].includes(value.state)
    && value.runtime_present===false && (value.process_alive===false || value.process_alive===null)
}
const editable=computed(()=>!!profile.value && safeRuntime(runtime.value) && !uncertain.value)
const dirty=computed(()=>!!profile.value && Object.keys(form).some(k=>form[k]!==profile.value[k]))
function sync(p){profile.value=p;for(const k of Object.keys(form))form[k]=p[k]}
function failure(code,message){error.value={code,message}}
async function load(){
  if(saving.value)return
  const stamp=++sequence
  loading.value=true;notice.value='';error.value=null
  // A read can reconcile visible data, not prove completion of an earlier timed-out write.
  const [p,s]=await Promise.allSettled([getProfile(props.name),getRuntime(props.name)])
  if(disposed||stamp!==sequence)return
  if(p.status==='fulfilled'&&p.value?.name===props.name){sync(p.value)}
  else{profile.value=null;failure(p.reason?.code||'PROFILE_LOAD_FAILED','无法读取配置，请刷新。')}
  runtime.value=s.status==='fulfilled'?s.value:null
  if(s.status==='rejected'&&p.status==='fulfilled')failure(s.reason?.code||'RUNTIME_STATUS_UNKNOWN','无法确认运行状态，暂不允许修改或删除。')
  if(uncertain.value)notice.value='已核对当前配置；原操作结果仍未确认，请勿重复提交。'
  loading.value=false
}
function valid(){
  const ports=[form.local_proxy_port,form.remote_port]
  if(ports.some(p=>!Number.isInteger(p)||p<1||p>65535)){failure('PROFILE_INVALID','端口必须为 1 至 65535 的整数。');return false}
  try{
    const u=new URL(form.endpoint_probe_url)
    if(u.protocol!=='https:'||!u.hostname||u.username||u.password||u.search||u.hash)throw Error()
  }catch{failure('PROFILE_INVALID','检测地址必须是 HTTPS URL，且不含凭据、查询参数或片段。');return false}
  return true
}
async function checkRuntime(){
  try{runtime.value=await getRuntime(props.name)}
  catch(caught){runtime.value=null;failure(caught?.code||'RUNTIME_STATUS_UNKNOWN','无法确认运行状态，未执行修改。');return false}
  if(!safeRuntime(runtime.value)){failure('PROFILE_RUNTIME_ACTIVE','存在运行或所有权记录，请先安全断开连接。');return false}
  return true
}
async function reconcile(){
  try{const updated=await getProfile(props.name);if(!disposed&&updated?.name===props.name)sync(updated)}
  catch(caught){if(!disposed&&caught?.code==='PROFILE_NOT_FOUND')profile.value=null}
  if(!disposed)emit('changed')
}
async function save(){
  if(busy.value||!editable.value||!dirty.value||!valid())return
  saving.value=true;notice.value='';error.value=null
  const changes={local_proxy_port:form.local_proxy_port,remote_port:form.remote_port,endpoint_probe_url:form.endpoint_probe_url,auto_reconnect:form.auto_reconnect}
  try{
    if(!await checkRuntime()||disposed)return
    const saved=await updateProfile(props.name,changes)
    if(disposed)return
    if(saved?.name!==props.name){failure('PROFILE_RESULT_UNKNOWN','返回配置与当前服务器不一致，请刷新核实。');uncertain.value=true;return}
    sync(saved);notice.value='连接配置已保存。';emit('changed')
  }catch(caught){
    if(disposed)return
    error.value=caught
    if(caught?.details?.outcome_unknown){uncertain.value=true;notice.value='保存结果未知，后台可能仍在执行。已尝试读取实际配置，不自动重试。';await reconcile()}
  }finally{saving.value=false}
}
function askDelete(){
  if(!busy.value&&editable.value)emit('delete',props.name)
}
function close(){if(!busy.value)emit('close')}
onMounted(load)
onBeforeUnmount(()=>{disposed=true;sequence++})
</script>
<template>
  <div class="profile-settings-overlay" @click.self="close">
    <section class="profile-settings-dialog" role="dialog" aria-modal="true" aria-labelledby="desktop-profile-title" data-test="desktop-profile-dialog">
      <header class="profile-settings-header"><div><p>服务器设置</p><h2 id="desktop-profile-title">配置详情</h2><span>{{ name }}</span></div><button type="button" aria-label="关闭配置详情" data-test="desktop-profile-close" :disabled="busy" @click="close">×</button></header>
      <div class="profile-settings-body">
        <p v-if="loading" role="status">正在读取配置与运行状态…</p>
        <p v-if="notice" role="status" data-test="desktop-profile-notice">{{ notice }}</p>
        <div v-if="error" class="profile-settings-error" role="alert" data-test="desktop-profile-error"><strong>{{ error.code }}</strong><p>{{ error.message }}</p></div>
        <template v-if="profile">
          <dl class="profile-settings-meta">
            <div><dt>SSH 目标</dt><dd>{{ profile.ssh_target }}</dd></div>
            <div><dt>连接类型</dt><dd>{{ managed?'托管连接':'手动连接' }}</dd></div>
            <div v-if="profile.host"><dt>服务器地址</dt><dd>{{ profile.host }}</dd></div>
            <div v-if="profile.username"><dt>SSH 用户名</dt><dd>{{ profile.username }}</dd></div>
            <div v-if="profile.ssh_port"><dt>SSH 端口</dt><dd>{{ profile.ssh_port }}</dd></div>
            <div v-if="profile.host_key_fingerprint" class="profile-settings-wide"><dt>已记录的 SSH 主机指纹（只读）</dt><dd><details><summary>查看完整记录</summary><code>{{ profile.host_key_fingerprint }}</code></details><small>此为本地存储记录，不代表今日已验证。</small></dd></div>
          </dl>
          <p>主机、用户名、SSH 身份和凭据为只读。仅能修改以下安全连接参数。</p>
          <p v-if="!editable" class="profile-settings-warn" data-test="desktop-profile-locked">{{ uncertain ? '操作结果未知，当前不允许重复写入。' : '运行状态未确认停止，或存在运行/所有权记录，请先安全断开并刷新。' }}</p>
          <form class="profile-settings-form" @submit.prevent="save" data-test="desktop-profile-form">
            <div class="profile-settings-grid">
              <label>本地代理端口<input v-model.number="form.local_proxy_port" type="number" min="1" max="65535" required data-test="desktop-profile-local-port" :disabled="busy || !editable"></label>
              <label>远端代理端口<input v-model.number="form.remote_port" type="number" min="1" max="65535" required data-test="desktop-profile-remote-port" :disabled="busy || !editable"></label>
            </div>
            <label>检测地址（HTTPS）<input v-model.trim="form.endpoint_probe_url" type="url" required data-test="desktop-profile-probe-url" :disabled="busy || !editable"></label>
            <label class="profile-settings-checkbox"><input v-model="form.auto_reconnect" type="checkbox" data-test="desktop-profile-auto-reconnect" :disabled="busy || !editable">自动重连</label>
            <button class="profile-settings-primary" type="submit" data-test="desktop-profile-save" :disabled="busy || !editable || !dirty">{{ saving?'正在保存…':'保存配置' }}</button>
          </form>
          <div class="profile-settings-delete">
            <strong>删除配置</strong>
            <p>仅移除本应用中的本地配置记录，服务器、文件、SSH 凭据及外部配置保留。</p>
            <button type="button" class="profile-settings-secondary" data-test="desktop-profile-delete" :disabled="busy || !editable" @click="askDelete">删除配置</button>
          </div>
        </template>
      </div>
      <footer class="profile-settings-footer"><button class="profile-settings-secondary" type="button" data-test="desktop-profile-refresh" :disabled="busy" @click="load">刷新核实</button><button class="profile-settings-secondary" type="button" data-test="desktop-profile-cancel" :disabled="busy" @click="close">关闭</button></footer>
    </section>
  </div>
</template>
<style scoped>
.profile-settings-overlay{position:fixed;inset:0;display:grid;place-items:center;background:#11182759;z-index:145;padding:24px}
.profile-settings-dialog{display:flex;flex-direction:column;width:min(540px,100%);max-height:calc(100dvh - 48px);overflow:hidden;color:#1F2937;background:#fff;border:1px solid #E5E7EB;border-radius:12px;box-shadow:0 16px 50px #11182726;font-size:14px}
.profile-settings-header{display:flex;align-items:flex-start;justify-content:space-between;padding:19px 24px 15px;border-bottom:1px solid #E5E7EB}
.profile-settings-header p{color:#6B7280;font-size:12px;margin:0 0 4px}.profile-settings-header h2{font-size:22px;color:#1F2937;font-weight:600;margin:0 0 4px}
.profile-settings-header span{color:#475569;font-size:13px}.profile-settings-header button{border:1px solid #E5E7EB;background:#fff;color:#374151;border-radius:7px;padding:4px 9px;font-size:19px}
.profile-settings-body{overflow:auto;min-height:0;padding:18px 24px;color:#475569;line-height:1.65}
.profile-settings-body p{margin:0 0 10px;color:#475569;font-size:13px}
.profile-settings-meta{display:grid;grid-template-columns:1fr 1fr;gap:9px 16px;padding:12px;background:#F5F7FA;border:1px solid #E5E7EB;border-radius:8px;margin:0 0 14px}
.profile-settings-meta dt{font-size:12px;color:#6B7280}.profile-settings-meta dd{margin:2px 0;font-weight:600;color:#1F2937;overflow-wrap:anywhere}
.profile-settings-wide{grid-column:1/-1}
.profile-settings-form{display:flex;flex-direction:column;gap:12px}
.profile-settings-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.profile-settings-form label{display:block;font-size:13px;font-weight:600;color:#374151}
.profile-settings-form input:not([type=checkbox]){display:block;width:100%;height:42px;border:1px solid #CBD5E1;background:#fff;color:#1F2937;border-radius:8px;padding:8px 10px;margin-top:5px}
.profile-settings-form input:disabled{background:#F3F4F6;color:#6B7280}
.profile-settings-checkbox{display:flex!important;align-items:center;gap:8px}
.profile-settings-primary,.profile-settings-secondary,.profile-settings-danger{border:1px solid #E5E7EB;border-radius:8px;padding:9px 14px;font-weight:600;font-size:13px;line-height:1.5}
.profile-settings-primary{background:#2563EB;color:#fff;border-color:#2563EB}.profile-settings-secondary{background:#fff;color:#374151}.profile-settings-danger{background:#DC2626;color:#fff;border-color:#DC2626}
.profile-settings-error,.profile-settings-warn{background:#FFF4E5;border:1px solid #F5D8AF;border-radius:8px;padding:10px 12px;margin:0 0 10px;color:#8B4D13!important;overflow-wrap:anywhere}.profile-settings-error p{color:inherit;margin:4px 0 0}
.profile-settings-delete{border-top:1px solid #E5E7EB;margin-top:18px;padding-top:14px}.profile-settings-delete strong{color:#374151}.profile-settings-delete p{margin:5px 0 8px}
.profile-settings-confirm button{margin-right:8px}
.profile-settings-footer{display:flex;justify-content:space-between;gap:8px;padding:12px 24px;border-top:1px solid #E5E7EB}
.profile-settings-dialog{font-family:"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-size:14px;line-height:1.6;font-synthesis:none;}
.profile-settings-dialog label{font-size:14px;color:#374151;}
</style>
