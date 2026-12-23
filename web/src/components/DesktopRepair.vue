<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { getProfile, getRuntime, runDoctor, prepareRepair, confirmRepair, verifyRepair } from '../api/rab.js'
const props=defineProps({name:{type:String,required:true},initialReport:{type:Object,default:null}})
const emit=defineEmits(['close','changed'])
const profile=ref(null),runtime=ref(null),report=ref(props.initialReport),action=ref('retry_connection'),port=ref(null)
const busy=ref(false),error=ref(null),notice=ref(''),plan=ref(null),remaining=ref(0),execution=ref(null),verification=ref(null),verificationExpiry=ref(0),uncertain=ref(false)
let countdown=null,disposed=false
const actionName={retry_connection:'重试当前连接',replace_local_proxy_port:'更换本地代理端口并重试'}
const names={'connection.proxy.tcp':'本地代理端口','connection.proxy.handshake':'代理握手','connection.proxy.endpoint':'代理外部端点','connection.ssh.config':'SSH 配置','connection.tunnel.process':'SSH 隧道进程','connection.remote.listener':'远程监听端口','connection.remote.endpoint':'远程代理端点'}
const statuses={PASS:'通过',FAIL:'失败',SKIP:'未检查'}
const runtimeLabels={READY:'\u5df2\u8fde\u63a5',STARTING:'\u542f\u52a8\u4e2d',CONNECTING:'\u8fde\u63a5\u4e2d',STOPPING:'\u505c\u6b62\u4e2d',STOPPED:'\u5df2\u505c\u6b62',DEGRADED:'\u72b6\u6001\u5f02\u5e38',FAILED:'\u8fde\u63a5\u5931\u8d25',UNSUPERVISED:'\u672a\u76d1\u7763'}
const executionState=computed(()=>{
  const state=verification.value?.runtime_state || (verification.value?.status==='verified' ? null : execution.value?.runtime_state)
  return state ? runtimeLabels[state]||'\u72b6\u6001\u672a\u77e5' : null
})
const safeRuntime=computed(()=>runtime.value?.profile_name===props.name && (['STOPPED','UNSUPERVISED'].includes(runtime.value.state) ? runtime.value.supervised!==true : runtime.value.state==='FAILED' && runtime.value.supervised===false) && runtime.value.runtime_present===false && [null,false].includes(runtime.value.process_alive))
const localHealthy=computed(()=>['tcp','handshake','endpoint'].every(k=>report.value?.local?.[k]?.status==='PASS'))
const localFailed=computed(()=>['tcp','handshake','endpoint'].some(k=>report.value?.local?.[k]?.status==='FAIL'))
const suggestion=computed(()=>{
 if(!report.value)return '先运行检测，了解故障位置。'
 if(report.value.local?.tcp?.status==='FAIL')return '本地代理端口无法连接。请确认 Windows 代理软件已经启动；如代理端口已变化，可选择经过验证的新端口。'
 if(report.value.local?.handshake?.status==='FAIL')return '端口可达但 HTTP 代理握手失败，请核对代理类型和端口。'
 if(report.value.local?.endpoint?.status==='FAIL')return '本地代理无法访问检测端点，请检查代理网络。'
 if(localHealthy.value)return '本地代理检测通过。连接未正常建立时，可准备一次有界重试。'
 return '检测证据不足，暂不建议修改配置；请进一步排查。'
})
const canPrepare=computed(()=>!!profile.value&&safeRuntime.value&&!busy.value&&!plan.value&&!execution.value&&!uncertain.value&&
 (action.value==='retry_connection'?localHealthy.value:localFailed.value&&Number.isInteger(port.value)&&port.value>=1&&port.value<=65535&&port.value!==profile.value.local_proxy_port))
function clearTimer(){if(countdown!==null)clearInterval(countdown);countdown=null;remaining.value=0}
function dropPlan(){const value=plan.value;plan.value=null;clearTimer();return value}
async function revoke(value){if(value?.confirmation_token)try{await confirmRepair(props.name,{confirmation_token:value.confirmation_token,accepted:false})}catch{/* Rejection/expiry cannot execute repair. */}}
async function refresh(){
 if(busy.value)return
 busy.value=true;error.value=null
 try{const [p,r]=await Promise.all([getProfile(props.name),getRuntime(props.name)]);if(!disposed){profile.value=p?.name===props.name?p:null;runtime.value=r?.profile_name===props.name?r:null}}
 catch(caught){if(!disposed){runtime.value=null;error.value=caught}}
 finally{busy.value=false}
}
async function detect(){
 if(busy.value||plan.value||execution.value||uncertain.value)return
 busy.value=true;error.value=null
 try{const result=await runDoctor(props.name);if(!disposed){report.value=result;if(localFailed.value)action.value='replace_local_proxy_port';else action.value='retry_connection'}}
 catch(caught){if(!disposed){report.value=null;error.value=caught}}
 finally{busy.value=false}
}
async function prepare(){
 if(!canPrepare.value)return
 const request={action:action.value}
 if(action.value==='replace_local_proxy_port')request.local_proxy_port=port.value
 busy.value=true;error.value=null;notice.value=''
 try{
  const p=await prepareRepair(props.name,request)
  if(disposed){await revoke(p);return}
  if(p?.profile_name!==props.name||p.action!==request.action||p.old_local_proxy_port!==profile.value.local_proxy_port||p.remote_port!==profile.value.remote_port||
    p.new_local_proxy_port!==(request.action==='replace_local_proxy_port'?request.local_proxy_port:profile.value.local_proxy_port)||!p.confirmation_token||
    (request.action==='replace_local_proxy_port' && !(p.candidate_evidence?.length===3 && p.candidate_evidence.every(item=>item.status==='PASS')))){
    await revoke(p);notice.value='返回方案与当前配置不一致，未执行。请先刷新核实。';return
  }
  const seconds=Math.min(60,Number(p.expires_in_seconds))
  if(!Number.isFinite(seconds)||seconds<=0){await revoke(p);notice.value='确认已失效，未执行。';return}
  plan.value={...p,expiresAt:Date.now()+seconds*1000};remaining.value=seconds
  countdown=setInterval(()=>{
    if(!plan.value){clearTimer();return}
    remaining.value=Math.max(0,Math.ceil((plan.value.expiresAt-Date.now())/1000))
    if(!remaining.value){const expired=dropPlan();void revoke(expired);notice.value='确认已过期，未执行。'}
  },250)
 }catch(caught){if(!disposed){error.value=caught;notice.value='未执行修复。请检查当前证据及运行状态。'}}
 finally{busy.value=false}
}
async function cancel(){if(busy.value||!plan.value)return;const value=dropPlan();busy.value=true;await revoke(value);busy.value=false;notice.value='已取消修复确认，未授权执行。'}
async function confirm(){
 if(busy.value||!plan.value||remaining.value<=0)return
 if(Date.now()>=plan.value.expiresAt){await cancel();notice.value='确认已过期，未执行。';return}
 const value=dropPlan();busy.value=true;error.value=null;notice.value=''
 try{
  const result=await confirmRepair(props.name,{confirmation_token:value.confirmation_token,accepted:true})
  if(disposed)return
  if(result?.profile_name!==props.name){uncertain.value=true;notice.value='返回结果与当前服务器不一致，结果未知。';return}
  execution.value=result
  if(result.verification_token)verificationExpiry.value=Date.now()+Math.min(600,Number(result.verification_expires_in_seconds)||600)*1000
  if(result.status==='initiated')notice.value='已发起连接，启动中 / 待核验。'
  else if(result.status==='unknown')notice.value='执行结果未知，请刷新状态或核验，不要重复执行。'
  else if(result.status==='failed')notice.value='执行失败，未确认修复成功。'
  else notice.value='未确认修复成功，请核验实际状态。'
  emit('changed')
 }catch(caught){if(!disposed){error.value=caught;if(caught?.details?.outcome_unknown){uncertain.value=true;notice.value='执行结果未知，请刷新实际状态，不要重复执行。'}else {execution.value={status:'failed'};notice.value='执行未确认成功，请重新检查实际状态。'}emit('changed')}}
 finally{busy.value=false}
}
async function verify(){
 if(busy.value||!execution.value?.verification_token||(verification.value && verification.value.status!=='pending'))return
 if(Date.now()>=verificationExpiry.value){notice.value='核验凭证已过期，请使用运行诊断读取实际状态。';return}
 busy.value=true;error.value=null
 try{
  const value=await verifyRepair(props.name,{verification_token:execution.value.verification_token})
  if(disposed)return
  if(value?.profile_name!==props.name){notice.value='核验返回目标不一致，结果未知。';return}
  verification.value=value
  notice.value=value.status==='verified'?'独立核验通过，修复成功。':value.status==='pending'?'连接尚在启动或等待检测，未确认修复成功。':value.status==='failed'?'独立核验未通过，修复未确认成功。':'核验结果未知，未确认修复成功。'
  emit('changed')
 }catch(caught){if(!disposed){error.value=caught;notice.value='未能确认修复成功，请查看实际状态。'}}
 finally{busy.value=false}
}
async function close(){if(busy.value)return;const value=dropPlan();if(value){busy.value=true;await revoke(value);busy.value=false}emit('close')}
onMounted(()=>{if(localFailed.value)action.value='replace_local_proxy_port';refresh()})
onBeforeUnmount(()=>{disposed=true;const value=dropPlan();if(value)void revoke(value)})
</script>
<template>
 <div class="repair-overlay" @click.self="close">
  <section class="repair-dialog" role="dialog" aria-modal="true" aria-labelledby="repair-title" data-test="desktop-repair-dialog">
   <header class="repair-header"><div><p>连接故障处理</p><h2 id="repair-title">修复建议</h2><span>{{ name }}</span></div><button type="button" :disabled="busy" data-test="repair-close" aria-label="关闭修复建议" @click="close">×</button></header>
   <div class="repair-body">
    <p v-if="busy" role="status">正在处理，请稍候…</p>
    <div v-if="error" class="repair-warning" role="alert" data-test="repair-error"><strong>{{ error.code }}</strong><p>{{ error.message }}</p></div>
    <p v-if="notice" role="status" data-test="repair-status">{{ notice }}</p>
    <template v-if="!plan&&!execution&&!uncertain">
      <p class="repair-explanation" data-test="repair-explanation">{{ suggestion }}</p>
      <button type="button" class="repair-secondary" data-test="repair-detect" :disabled="busy" @click="detect">{{report?'重新检测故障':'检测故障'}}</button>
      <p v-if="!safeRuntime" class="repair-warning" data-test="repair-locked">存在运行记录或状态未确认。先安全断开连接、确认无所有权记录后再准备修复。</p>
      <p v-if="profile">当前 Windows 代理：{{ profile.local_proxy_host }}:{{ profile.local_proxy_port }}</p>
      <label>修复方式<select v-model="action" data-test="repair-action" :disabled="busy||!safeRuntime||!report">
        <option value="retry_connection" :disabled="!localHealthy">重试当前连接（代理检测通过）</option>
        <option value="replace_local_proxy_port" :disabled="!localFailed">更换本地代理端口并重试（端口必须验证）</option>
      </select></label>
      <label v-if="action==='replace_local_proxy_port'">新的本地代理端口<input v-model.number="port" type="number" min="1" max="65535" data-test="repair-port" :disabled="busy||!safeRuntime" placeholder="实际代理软件端口"></label>
      <p>修复前仅检查方案与证据，不更改配置、不启动连接。需要明确确认才会执行。</p>
      <button class="repair-primary" type="button" data-test="repair-prepare" :disabled="!canPrepare" @click="prepare">准备修复方案</button>
    </template>
    <template v-if="plan">
      <h3>确认执行：{{ actionName[plan.action] }}</h3>
      <dl class="repair-summary"><div><dt>服务器</dt><dd>{{ plan.profile_name }}</dd></div><div><dt>原本地端口</dt><dd>{{plan.old_local_proxy_port}}</dd></div><div><dt>新本地端口</dt><dd>{{plan.new_local_proxy_port}}</dd></div><div><dt>远程端口</dt><dd>{{plan.remote_port}}</dd></div></dl>
      <h3>原检测证据</h3><ul class="repair-evidence"><li v-for="item in plan.evidence" :key="item.id">{{names[item.id]||item.id}} · {{statuses[item.status]||'未知'}} <small>{{item.error_code||''}}</small></li></ul>
      <template v-if="plan.candidate_evidence?.length"><h3>候选端口证据</h3><ul class="repair-evidence"><li v-for="item in plan.candidate_evidence" :key="item.id">{{names[item.id]||item.id}} · {{statuses[item.status]||'未知'}} <small>{{item.error_code||''}}</small></li></ul></template>
      <p>此方案仅执行一次。确认后才可能修改本地代理端口并启动连接；启动不代表成功，须独立核验。</p>
      <p>确认有效期：{{ remaining }} 秒</p>

    </template>
    <template v-if="execution">
      <h3>执行结果</h3><p v-if="executionState" data-test="repair-runtime-state">运行状态：{{ executionState }}</p>
      <p>仅在独立核验通过时才确认修复成功。</p>
      <button v-if="execution.verification_token && (!verification || verification.status==='pending')" type="button" class="repair-primary" data-test="repair-verify" :disabled="busy" @click="verify">核验修复结果</button>
      <template v-if="verification?.evidence?.length"><h3>独立核验证据</h3><ul class="repair-evidence"><li v-for="item in verification.evidence" :key="item.id">{{names[item.id]||item.id}} · {{statuses[item.status]||'未知'}} <small>{{item.error_code||''}}</small></li></ul></template>
    </template>
   </div>
   <footer class="repair-footer">
     <template v-if="plan"><button type="button" class="repair-secondary" data-test="repair-cancel" :disabled="busy" @click="cancel">取消，不执行</button><button type="button" class="repair-primary" data-test="repair-confirm" :disabled="busy||remaining<=0" @click="confirm">确认执行</button></template>
     <template v-else><button class="repair-secondary" type="button" data-test="repair-refresh" :disabled="busy" @click="refresh">刷新实际状态</button><button class="repair-secondary" type="button" :disabled="busy" @click="close">关闭</button></template>
   </footer>
  </section>
 </div>
</template>
<style scoped>
.repair-overlay{position:fixed;inset:0;display:grid;place-items:center;background:#11182759;z-index:146;padding:24px}
.repair-dialog{display:flex;flex-direction:column;width:min(560px,100%);max-height:calc(100dvh - 48px);overflow:hidden;background:#fff;color:#1F2937;border:1px solid #E5E7EB;border-radius:12px;box-shadow:0 16px 50px #11182726;font-size:14px}
.repair-header{display:flex;justify-content:space-between;align-items:flex-start;padding:19px 24px 15px;border-bottom:1px solid #E5E7EB}
.repair-header p{font-size:12px;color:#6B7280;margin:0 0 4px}.repair-header h2{font-size:22px;color:#1F2937;margin:0 0 4px;font-weight:600}.repair-header span{font-size:13px;color:#475569}
.repair-header button{background:#fff;color:#374151;border:1px solid #E5E7EB;border-radius:7px;padding:4px 10px;font-size:20px}
.repair-body{overflow:auto;min-height:0;padding:18px 24px;line-height:1.65;color:#475569}
.repair-body p{margin:0 0 12px;color:#475569}.repair-body h3{font-size:15px;font-weight:600;color:#1F2937;margin:12px 0 8px}
.repair-body label{display:block;font-weight:600;color:#374151;margin:12px 0}
.repair-body input,.repair-body select{display:block;width:100%;height:42px;border:1px solid #CBD5E1;background:#fff;color:#1F2937;border-radius:8px;padding:8px 10px;margin-top:5px}
.repair-body input:disabled,.repair-body select:disabled{background:#F3F4F6;color:#6B7280}
.repair-primary,.repair-secondary{border:1px solid #E5E7EB;border-radius:8px;padding:9px 14px;font-size:13px;font-weight:600;line-height:1.5}
.repair-primary{background:#2563EB;color:#fff;border-color:#2563EB}.repair-secondary{background:#fff;color:#374151}
.repair-warning{background:#FFF4E5;border:1px solid #F5D8AF;color:#8B4D13!important;border-radius:8px;padding:10px 12px;margin:10px 0;overflow-wrap:anywhere}
.repair-warning p{color:inherit;margin:4px 0 0}.repair-explanation{padding:12px;background:#F5F7FA;border-radius:8px}
.repair-summary{display:grid;grid-template-columns:1fr 1fr;gap:10px;background:#F5F7FA;padding:12px;border-radius:8px}
.repair-summary dt{font-size:12px;color:#6B7280}.repair-summary dd{font-size:14px;color:#1F2937;font-weight:600;margin:3px 0;overflow-wrap:anywhere}
.repair-evidence{padding-left:18px;font-size:13px;color:#374151}.repair-evidence small{color:#6B7280;overflow-wrap:anywhere}
.repair-actions,.repair-footer{display:flex;justify-content:space-between;gap:8px}
.repair-footer{flex-shrink:0;background:#fff;padding:12px 24px;border-top:1px solid #E5E7EB}
.repair-dialog{font-family:"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-size:14px;line-height:1.6;font-synthesis:none;}
.repair-dialog label{font-size:14px;color:#374151;}
</style>
