<script setup>
import { computed, nextTick, onMounted, onBeforeUnmount, ref } from 'vue'
import { getProfile, getRuntime, deleteLocalProfile } from '../api/rab.js'
const props=defineProps({name:{type:String,required:true}})
const emit=defineEmits(['close','changed','deleted'])
const target=props.name
const dialog=ref(null)
const profile=ref(null),runtime=ref(null),busy=ref(false),error=ref(null),notice=ref(''),uncertain=ref(false)
let disposed=false
function current(){return !disposed&&props.name===target}
function safeRuntime(value){
 return value?.profile_name===target && ['STOPPED','UNSUPERVISED'].includes(value.state)
  && value.runtime_present===false && [null,false].includes(value.process_alive)
  && (value.state!=='UNSUPERVISED'||value.supervised!==true)
}
const allowed=computed(()=>profile.value?.name===target&&safeRuntime(runtime.value)&&!uncertain.value&&!busy.value)
function identity(p){
 if(!p||p.name!==target)return null
 // Compare all public configuration fields used by this profile, including managed identity.
 return JSON.stringify(['schema_version','name','profile_type','ssh_target','host','username','ssh_port','local_proxy_host','local_proxy_port','remote_bind_host','remote_port','endpoint_probe_url','auto_reconnect','key_id','host_key_type','host_key_fingerprint'].map(k=>p[k]??null))
}
function message(code,text){error.value={code,message:text}}
async function load(){
 if(busy.value||uncertain.value)return
 busy.value=true;error.value=null;notice.value=''
 try{
  const [p,r]=await Promise.allSettled([getProfile(target),getRuntime(target)])
  if(!current())return
  profile.value=p.status==='fulfilled'&&p.value?.name===target?p.value:null
  runtime.value=r.status==='fulfilled'&&r.value?.profile_name===target?r.value:null
  if(!profile.value)message(p.reason?.code||'PROFILE_LOAD_FAILED','无法确认此配置，请刷新。')
  else if(!runtime.value)message(r.reason?.code||'RUNTIME_STATUS_UNKNOWN','运行状态未知，不能删除。')
 }finally{busy.value=false}
}
async function readBack(confirmed){
 try{
  await getProfile(target)
  if(current())notice.value='当前仍可读取该名称的配置，删除结果未确认。请刷新列表，不要重复删除。'
 }catch(readError){
  if(!current())return
  if(readError?.code==='PROFILE_NOT_FOUND'){
   profile.value=null
   if(confirmed){emit('deleted',target);return}
   notice.value='当前已查不到该配置。原删除结果仍未知，未自动重试。'
  }else notice.value='无法独立核实配置是否已删除。请刷新列表，不要重复删除。'
 }
 if(current())emit('changed',target)
}
async function confirm(){
 if(!allowed.value||!current())return
 const expected=identity(profile.value)
 busy.value=true;error.value=null;notice.value=''
 try{
  // Re-read actual target immediately before the single write; preserve exact target on selection changes.
  const [p,r]=await Promise.all([getProfile(target),getRuntime(target)])
  if(!current())return
  if(identity(p)!==expected){uncertain.value=true;message('PROFILE_CHANGED','配置内容已变化，未执行删除。请关闭此窗口后重新确认。');return}
  runtime.value=r
  if(!safeRuntime(r)){message('PROFILE_DELETE_RUNTIME_REMAINS','连接仍在运行或状态未确认，未执行删除。');return}
  const result=await deleteLocalProfile(target)
  if(!current())return
  // Even a successful HTTP response is checked against actual store state.
  const confirmed=result?.name===target&&result.local_only===true&&result.credentials_retained===true
  uncertain.value=true
  if(!confirmed)message('PROFILE_DELETE_RESULT_UNKNOWN','返回结果不完整，未确认本地配置删除。')
  await readBack(confirmed)
 }catch(caught){
  if(!current())return
  if(['PROFILE_BUSY','PROFILE_DELETE_RUNTIME_REMAINS'].includes(caught?.code)){
   runtime.value=null;message(caught.code,'连接仍在运行或运行记录尚未清理，请先安全断开连接并刷新。')
  }else {
   message(caught?.code||'PROFILE_DELETE_FAILED',caught?.details?.outcome_unknown?'删除结果未知，后台可能仍在处理。请核实配置，不要重复删除。':'未确认删除成功。请刷新核实实际配置。')
   if(caught?.details?.outcome_unknown||caught?.code==='PROFILE_NOT_FOUND'){uncertain.value=true;await readBack(false)}
  }
 }finally{busy.value=false}
}
function close(){if(!busy.value&&current())emit('close')}
function keydown(event){if(event.key==='Escape'){event.preventDefault();close()}}
onMounted(()=>{load();nextTick(()=>dialog.value?.focus())})
onBeforeUnmount(()=>{disposed=true})
</script>
<template>
 <div class="delete-overlay" @click.self="close" @keydown.esc="keydown">
  <section ref="dialog" tabindex="-1" class="delete-dialog" role="dialog" aria-modal="true" aria-labelledby="delete-title" data-test="desktop-delete-dialog">
   <header><div><p>本地配置管理</p><h2 id="delete-title">删除配置</h2></div><button type="button" aria-label="关闭删除确认" data-test="desktop-delete-close" :disabled="busy" @click="close">×</button></header>
   <div class="delete-body">
    <p>确认从 Remote AI Bridge 中移除 <strong data-test="desktop-delete-target">{{ target }}</strong> 的本地连接配置？</p>
    <div class="delete-scope">仅删除此应用的本地配置记录。不会删除服务器、远程文件、SSH 凭据或任何外部配置，也不会自动断开当前连接。</div>
    <p v-if="busy" role="status">正在核对配置或处理删除，请稍候…</p>
    <p v-if="!safeRuntime(runtime) && !busy && !uncertain" class="delete-warning" data-test="desktop-delete-locked">连接仍在运行或状态未知。请先安全断开连接，并刷新核实；当前不能删除。</p>
    <div v-if="error" class="delete-warning" role="alert" data-test="desktop-delete-error"><strong>{{ error.code }}</strong><p>{{ error.message }}</p></div>
    <p v-if="notice" role="status" data-test="desktop-delete-notice">{{ notice }}</p>
   </div>
   <footer>
    <button type="button" class="delete-secondary" data-test="desktop-delete-refresh" :disabled="busy||uncertain" @click="load">刷新核实</button>
    <div><button type="button" class="delete-secondary" data-test="desktop-delete-cancel" :disabled="busy" @click="close">取消</button><button type="button" class="delete-primary" data-test="desktop-delete-confirm" :disabled="!allowed" @click="confirm">确认删除配置</button></div>
   </footer>
  </section>
 </div>
</template>
<style scoped>
.delete-overlay{position:fixed;inset:0;display:grid;place-items:center;background:#11182759;z-index:148;padding:24px}
.delete-dialog{width:min(510px,100%);max-height:calc(100dvh - 48px);overflow:auto;background:#fff;color:#1F2937;border:1px solid #E5E7EB;border-radius:12px;box-shadow:0 16px 50px #11182726;font-family:"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei",sans-serif;font-size:14px;line-height:1.6}
.delete-dialog header{display:flex;justify-content:space-between;align-items:flex-start;padding:20px 24px 15px;border-bottom:1px solid #E5E7EB}
.delete-dialog header p{font-size:12px;color:#6B7280;margin:0 0 4px}.delete-dialog h2{font-size:22px;color:#1F2937;font-weight:600;margin:0}
.delete-dialog header button{border:1px solid #E5E7EB;background:#fff;color:#374151;border-radius:7px;padding:4px 9px;font-size:19px}
.delete-body{padding:20px 24px;color:#475569}.delete-body p{margin:0 0 10px;overflow-wrap:anywhere}
.delete-scope{background:#F5F7FA;border:1px solid #E5E7EB;padding:12px;border-radius:8px;margin:0 0 14px}
.delete-warning{background:#FFF4E5;border:1px solid #F5D8AF;color:#8B4D13!important;padding:10px 12px;border-radius:8px;overflow-wrap:anywhere}
.delete-warning p{margin:4px 0 0;color:inherit}
.delete-dialog footer{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;border-top:1px solid #E5E7EB;padding:12px 24px 16px}
.delete-dialog footer>div{display:flex;gap:8px}
.delete-secondary,.delete-primary{border:1px solid #E5E7EB;border-radius:8px;padding:9px 14px;font-size:14px;font-weight:600;line-height:1.5}
.delete-primary{background:#DC2626;color:#fff;border-color:#DC2626}
.delete-secondary{background:#fff;color:#374151}
</style>
