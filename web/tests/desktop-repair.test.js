import {flushPromises,mount} from '@vue/test-utils'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import DesktopRepair from '../src/components/DesktopRepair.vue'
import {getProfile,getRuntime,runDoctor,prepareRepair,confirmRepair,verifyRepair} from '../src/api/rab.js'
vi.mock('../src/api/rab.js',()=>({getProfile:vi.fn(),getRuntime:vi.fn(),runDoctor:vi.fn(),prepareRepair:vi.fn(),confirmRepair:vi.fn(),verifyRepair:vi.fn()}))
const p={name:'server',local_proxy_host:'127.0.0.1',local_proxy_port:7897,remote_port:17890}
const stopped={profile_name:'server',state:'STOPPED',runtime_present:false,process_alive:false}
const check=status=>({status,detail:'fixture'})
const report={local:{tcp:check('FAIL'),handshake:check('SKIP'),endpoint:check('SKIP')}}
const healthy={local:{tcp:check('PASS'),handshake:check('PASS'),endpoint:check('PASS')}}
const candidate=['connection.proxy.tcp','connection.proxy.handshake','connection.proxy.endpoint'].map(id=>({id,status:'PASS'}))
const plan={profile_name:'server',action:'replace_local_proxy_port',old_local_proxy_port:7897,new_local_proxy_port:7899,remote_port:17890,confirmation_token:'token',expires_in_seconds:60,evidence:[{id:'connection.proxy.tcp',status:'FAIL'}],candidate_evidence:candidate}
const sel=x=>'[data-test="repair-'+x+'"]'
let w
async function open(initialReport=null){w=mount(DesktopRepair,{props:{name:'server',initialReport}});await flushPromises();return w}
async function prepare(){await w.get(sel('port')).setValue(7899);await w.get(sel('prepare')).trigger('click');await flushPromises()}
beforeEach(()=>{vi.resetAllMocks();getProfile.mockResolvedValue(p);getRuntime.mockResolvedValue(stopped);runDoctor.mockResolvedValue(report);prepareRepair.mockResolvedValue(plan);confirmRepair.mockResolvedValue({profile_name:'server',status:'initiated',runtime_state:'STARTING',verification_token:'verify',verification_expires_in_seconds:600})})
afterEach(()=>{w?.unmount();vi.useRealTimers()})
describe('bounded desktop repair',()=>{
 it('detects failure, explicitly confirms verified replacement once, then independently verifies before success',async()=>{
  await open()
  expect(w.get(sel('prepare')).attributes('disabled')).toBeDefined()
  await w.get(sel('detect')).trigger('click');await flushPromises()
  expect(runDoctor).toHaveBeenCalledExactlyOnceWith('server')
  expect(w.get(sel('explanation')).text()).toContain('本地代理端口无法连接')
  await prepare()
  expect(prepareRepair).toHaveBeenCalledExactlyOnceWith('server',{action:'replace_local_proxy_port',local_proxy_port:7899})
  expect(w.text()).toContain('7897')
  expect(w.text()).toContain('7899')
  expect(confirmRepair).not.toHaveBeenCalled()
  expect(w.get('.repair-footer').find(sel('confirm')).exists()).toBe(true)
  expect(w.get('.repair-footer').find(sel('cancel')).exists()).toBe(true)
  expect(w.get('.repair-body').find(sel('confirm')).exists()).toBe(false)
  await w.get(sel('confirm')).trigger('click');await flushPromises()
  expect(confirmRepair).toHaveBeenCalledExactlyOnceWith('server',{confirmation_token:'token',accepted:true})
  expect(w.find(sel('confirm')).exists()).toBe(false)
  expect(w.get(sel('status')).text()).toContain('启动中 / 待核验')
  expect(w.text()).not.toContain('独立核验通过，修复成功')
  expect(w.get(sel('runtime-state')).text()).toContain('\u542f\u52a8\u4e2d')
  verifyRepair.mockResolvedValueOnce({profile_name:'server',status:'pending',runtime_state:'CONNECTING',evidence:[]}).mockResolvedValueOnce({profile_name:'server',status:'verified',runtime_state:'READY',evidence:candidate})
  await w.get(sel('verify')).trigger('click');await flushPromises()
  expect(w.get(sel('status')).text()).toContain('未确认修复成功')
  await w.get(sel('verify')).trigger('click');await flushPromises()
  expect(verifyRepair).toHaveBeenCalledTimes(2)
  expect(verifyRepair).toHaveBeenLastCalledWith('server',{verification_token:'verify'})
  expect(w.get(sel('status')).text()).toContain('独立核验通过，修复成功')
  expect(w.get(sel('runtime-state')).text()).toContain('\u5df2\u8fde\u63a5')
  expect(w.get(sel('runtime-state')).text()).not.toContain('\u542f\u52a8\u4e2d')
  expect(w.find(sel('verify')).exists()).toBe(false)
 })
 it('cancel consumes token without accepted repair',async()=>{
   await open(report);await prepare()
   await w.get(sel('cancel')).trigger('click');await flushPromises()
   expect(confirmRepair).toHaveBeenCalledExactlyOnceWith('server',{confirmation_token:'token',accepted:false})
   expect(w.find(sel('confirm')).exists()).toBe(false)
   expect(w.get(sel('status')).text()).toContain('未授权执行')
 })
 it('expiry consumes token only as false and never accepts',async()=>{
   vi.useFakeTimers({toFake:['Date','setInterval','clearInterval']})
   await open(report);await prepare()
   await vi.advanceTimersByTimeAsync(60001);await flushPromises()
   expect(confirmRepair).toHaveBeenCalledExactlyOnceWith('server',{confirmation_token:'token',accepted:false})
   expect(w.find(sel('confirm')).exists()).toBe(false)
 })
 it('runtime ownership or unknown forbids preparing a plan',async()=>{
   getRuntime.mockResolvedValue({...stopped,state:'DEGRADED',runtime_present:true,process_alive:true})
   await open(report)
   expect(w.get(sel('locked')).exists()).toBe(true)
   expect(w.get(sel('prepare')).attributes('disabled')).toBeDefined()
   await w.get(sel('prepare')).trigger('click')
   expect(prepareRepair).not.toHaveBeenCalled()
 })
 it('stale/mismatched plan rejects confirmation without mutation',async()=>{
   prepareRepair.mockResolvedValue({...plan,old_local_proxy_port:1234})
   await open(report);await prepare()
   expect(confirmRepair).toHaveBeenCalledExactlyOnceWith('server',{confirmation_token:'token',accepted:false})
   expect(w.find(sel('confirm')).exists()).toBe(false)
 })
 it('unknown commit result cannot confirm success or send again',async()=>{
   await open(report);await prepare()
   confirmRepair.mockRejectedValueOnce({code:'WRITE_TIMEOUT_UNKNOWN',message:'verify',details:{outcome_unknown:true}})
   await w.get(sel('confirm')).trigger('click');await flushPromises()
   expect(w.get(sel('status')).text()).toContain('执行结果未知')
   expect(w.find(sel('confirm')).exists()).toBe(false)
   expect(w.find(sel('prepare')).exists()).toBe(false)
   expect(confirmRepair).toHaveBeenCalledTimes(1)
   expect(verifyRepair).not.toHaveBeenCalled()
 })
 it('retry with healthy local proxy preserves original port and no automatic connect',async()=>{
   prepareRepair.mockResolvedValue({...plan,action:'retry_connection',new_local_proxy_port:7897,candidate_evidence:[]})
   await open(healthy)
   await w.get(sel('prepare')).trigger('click');await flushPromises()
   expect(prepareRepair).toHaveBeenCalledExactlyOnceWith('server',{action:'retry_connection'})
   expect(confirmRepair).not.toHaveBeenCalled()
 })
 it.each([['FAILED',false,true],['FAILED',true,false],['STOPPED',true,false]])('stable %s supervised=%s repair eligibility=%s',async (state,supervised,allowed)=>{
   getRuntime.mockResolvedValue({...stopped,state,supervised})
   await open(healthy)
   expect(w.get(sel('prepare')).attributes('disabled')===undefined).toBe(allowed)
 })

})
