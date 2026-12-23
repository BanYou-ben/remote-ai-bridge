import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AIDiagnosisPanel from '../src/components/AIDiagnosisPanel.vue'
import { runAIDiagnosis, cancelAIDiagnosis, getAISettings, prepareNaturalConnect, confirmNaturalConnect, verifyNaturalConnect } from '../src/api/rab.js'

vi.mock('../src/api/rab.js', () => ({ runAIDiagnosis: vi.fn(), cancelAIDiagnosis: vi.fn(), getAISettings: vi.fn(), prepareNaturalConnect: vi.fn(), confirmNaturalConnect: vi.fn(), verifyNaturalConnect: vi.fn() }))

beforeEach(()=>{vi.clearAllMocks();getAISettings.mockResolvedValue({configured:true})})

describe('AI diagnosis', () => {
  it('uses configured credentials directly, prevents duplicate submission and renders evidence', async () => {
    let resolveRequest
    runAIDiagnosis.mockReturnValue(new Promise((resolve) => { resolveRequest = resolve }))
    const wrapper = mount(AIDiagnosisPanel, { props: { profiles: [{ name: 'server' }] } })
    await wrapper.get('[data-test="ai-profile"]').setValue('server')
    await flushPromises()
    expect(wrapper.find('[data-test="ai-key"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ai-consent"]').exists()).toBe(false)
    await wrapper.get('form').trigger('submit')
    await wrapper.get('form').trigger('submit')
    expect(runAIDiagnosis).toHaveBeenCalledTimes(1)
    expect(Object.keys(runAIDiagnosis.mock.calls[0][1]).sort()).toEqual(['question','request_id'])
    expect(runAIDiagnosis.mock.calls[0][1].request_id).toMatch(/^[0-9a-f-]{36}$/)
    expect(wrapper.text()).toContain('诊断中')
    resolveRequest({ status: 'completed', error_code: null, tools: [{ name: 'run_doctor', ok: true }], evidence: [{ id: 'connection.ssh.config', status: 'PASS' }], diagnosis: { stage: 'connection.ssh', summary: '检查完成', evidence_ids: ['connection.ssh.config'] } })
    await flushPromises()
    expect(wrapper.text()).toContain('检查完成')
    expect(wrapper.text()).toContain('connection.ssh.config')
    expect(wrapper.text()).not.toContain('fixture-secret')
  })

  it('shows fallback when AI is unavailable', async () => {
    runAIDiagnosis.mockReset().mockRejectedValue({ code: 'BACKEND_UNAVAILABLE' })
    const wrapper = mount(AIDiagnosisPanel, { props: { profiles: [{ name: 'server' }] } })
    await wrapper.get('[data-test="ai-profile"]').setValue('server')
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('仍可使用原有“运行诊断”')
    expect(wrapper.text()).not.toContain('fixture-secret')
  })

  it('requires explicit confirmation and only reports success after verification', async () => {
    prepareNaturalConnect.mockResolvedValue({ profile_name: 'server', confirmation_token: 'one-use' })
    confirmNaturalConnect.mockResolvedValue({ profile_name: 'server', status: 'initiated', runtime_state: 'STARTING' })
    verifyNaturalConnect.mockResolvedValueOnce({ status: 'not_confirmed', runtime_state: 'CONNECTING' })
      .mockResolvedValueOnce({ status: 'connected', runtime_state: 'READY' })
    const wrapper = mount(AIDiagnosisPanel, { props: { profiles: [{ name: 'server' }] } })
    await wrapper.get('[data-test="connect-intent"]').setValue('连接 server')
    await wrapper.get('[data-test="connect-prepare"]').trigger('click')
    await flushPromises()
    expect(confirmNaturalConnect).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('确认连接 server')
    await wrapper.get('[data-test="connect-confirm"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('尚未确认连接成功')
    expect(wrapper.text()).not.toContain('连接成功：')
    await wrapper.get('[data-test="connect-verify"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('连接成功：')
    await wrapper.get('[data-test="connect-verify"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('连接成功：状态及连通性检查已通过')
  })

  it('displays structured causes, recommendations, confidence and cited evidence', async () => {
    runAIDiagnosis.mockReset().mockResolvedValue({ status: 'completed', tools: [], evidence: [], diagnosis: {
      stage: 'connection.ssh', summary: '检查完成', confidence: 'medium', possible_causes: ['网络不可达'],
      recommended_actions: ['检查网络'], evidence_ids: ['connection.ssh.config'],
    } })
    const wrapper = mount(AIDiagnosisPanel, { props: { profiles: [{ name: 'server' }] } })
    await wrapper.get('[data-test="ai-profile"]').setValue('server')
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    for (const text of ['网络不可达', '检查网络', '置信度：中', 'connection.ssh.config']) expect(wrapper.text()).toContain(text)
  })
})


it('consumes a confirmed natural-connect token on uncertain completion and verifies read-only', async()=>{
  vi.clearAllMocks()
  prepareNaturalConnect.mockResolvedValueOnce({profile_name:'server',confirmation_token:'one-use'})
  confirmNaturalConnect.mockRejectedValueOnce({code:'WRITE_TIMEOUT_UNKNOWN', message:'verify before retry', details:{outcome_unknown:true}})
  verifyNaturalConnect.mockResolvedValueOnce({status:'not_confirmed',runtime_state:'CONNECTING'})
  const wrapper=mount(AIDiagnosisPanel,{props:{profiles:[{name:'server'}]}})
  await wrapper.get('[data-test="connect-intent"]').setValue('connect server')
  await wrapper.get('[data-test="connect-prepare"]').trigger('click')
  await flushPromises()
  await wrapper.get('[data-test="connect-confirm"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('verify before retry')
  expect(wrapper.find('[data-test="connect-confirm"]').exists()).toBe(false)
  await wrapper.get('[data-test="connect-verify"]').trigger('click')
  await flushPromises()
  expect(verifyNaturalConnect).toHaveBeenCalledWith('server')
  expect(confirmNaturalConnect).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})


it.each(['partial','completed','failed'])('legacy panel distinguishes %s after direct model request',async status=>{
  vi.clearAllMocks()
  const partial={status:'partial',error_code:'AGENT_DIAGNOSIS_INVALID',diagnosis:{summary:'\u57fa\u7840\u8bca\u65ad\uff08\u57fa\u4e8e\u5df2\u5b8c\u6210\u68c0\u6d4b\uff0cAI\u62a5\u544a\u672a\u5b8c\u6210\uff09',stage:'connection.ssh',verdict:'fault',confidence:'low',evidence_ids:['connection.ssh.config'],possible_causes:['fixture-rule'],recommended_actions:['fixture-action']},tools:[{name:'run_doctor',ok:true}],evidence:[{id:'connection.ssh.config',status:'FAIL'},{id:'connection.proxy.tcp',status:'PASS'},{id:'connection.remote.endpoint',status:'SKIP'},{id:'network.ssh.tcp',status:'PASS',observed_statuses:['FAIL','PASS']}]}
  const completed={status:'completed',error_code:null,diagnosis:{...partial.diagnosis,summary:'fixture-success',confidence:'medium'},tools:partial.tools,evidence:partial.evidence}
  const failed={status:'failed',error_code:'AGENT_DIAGNOSIS_INVALID',diagnosis:null,tools:[],evidence:[]}
  runAIDiagnosis.mockReset().mockResolvedValueOnce(status==='partial'?partial:status==='completed'?completed:failed)
  const w=mount(AIDiagnosisPanel,{props:{profiles:[{name:'server'}]}})
  await w.get('[data-test="ai-profile"]').setValue('server')
  await flushPromises()
  expect(w.find('[data-test="ai-key"]').exists()).toBe(false)
  expect(w.find('[data-test="ai-consent"]').exists()).toBe(false)
  expect(runAIDiagnosis).not.toHaveBeenCalled()
  await w.get('form').trigger('submit')
  await flushPromises()
  const output=w.get('[data-test="ai-result"]')
  expect(runAIDiagnosis).toHaveBeenCalledTimes(1)
  expect(confirmNaturalConnect).not.toHaveBeenCalled()
  if(status==='partial'){
    for(const t of ['\u57fa\u7840\u8bca\u65ad \xb7 AI\u62a5\u544a\u672a\u5b8c\u6210','AGENT_DIAGNOSIS_INVALID','connection.ssh.config','connection.proxy.tcp','connection.remote.endpoint','FAIL','PASS','SKIP','fixture-rule','fixture-action'])expect(output.text()).toContain(t)
    expect(output.text()).not.toContain('\u6a21\u578b\u5206\u6790\u5efa\u8bae')
    expect(output.text()).not.toContain('\u7f6e\u4fe1\u5ea6')
    expect(output.find('[data-test="ai-partial"]').exists()).toBe(true)
    expect(output.get('[data-test="ai-evidence-conflict"]').text()).toContain('\u8bc1\u636e\u51b2\u7a81 / \u9700\u590d\u6838')
    expect(output.get('[data-test="ai-evidence-conflict"]').text()).toContain('FAIL / PASS')

  }else if(status==='completed'){
    expect(output.text()).toContain('fixture-success')
    expect(output.text()).toContain('\u6a21\u578b\u5206\u6790\u5efa\u8bae')
    expect(output.text()).toContain('\u7f6e\u4fe1\u5ea6')
    expect(output.find('[data-test="ai-partial"]').exists()).toBe(false)
  }else{
    expect(output.text()).toContain('AGENT_DIAGNOSIS_INVALID')
    expect(output.text()).not.toContain('\u57fa\u7840\u8bca\u65ad')
    expect(output.text()).not.toContain('\u6a21\u578b\u5206\u6790\u5efa\u8bae')
    expect(output.find('[data-test="ai-partial"]').exists()).toBe(false)
  }
  w.unmount()
})


it('legacy panel blocks unconfigured model calls and opens shared model settings',async()=>{
  getAISettings.mockResolvedValue({configured:false})
  const w=mount(AIDiagnosisPanel,{props:{profiles:[{name:'server'}]}})
  await w.get('[data-test="ai-profile"]').setValue('server')
  await flushPromises()
  expect(w.get('[data-test="ai-submit"]').attributes('disabled')).toBeDefined()
  await w.get('form').trigger('submit')
  expect(runAIDiagnosis).not.toHaveBeenCalled()
  await w.get('[data-test="ai-model-settings"]').trigger('click');await flushPromises()
  expect(w.find('[data-test="model-settings-dialog"]').exists()).toBe(true)
  w.unmount()
})
it('legacy stop matches the actual request UUID, suppresses late output, and retains inflight guard',async()=>{
  let resolve
  runAIDiagnosis.mockReset().mockReturnValueOnce(new Promise(r=>resolve=r))
  cancelAIDiagnosis.mockResolvedValueOnce({cancelled:true})
  const w=mount(AIDiagnosisPanel,{props:{profiles:[{name:'server'}]}})
  await w.get('[data-test="ai-profile"]').setValue('server');await flushPromises()
  await w.get('form').trigger('submit');await flushPromises()
  const id=runAIDiagnosis.mock.calls[0][1].request_id
  await w.get('[data-test="ai-stop"]').trigger('click');await flushPromises()
  expect(cancelAIDiagnosis).toHaveBeenCalledExactlyOnceWith('server',{request_id:id})
  expect(w.get('[data-test="ai-stop-status"]').text()).toContain('\u5df2\u8bf7\u6c42\u505c\u6b62\u540e\u7eed\u8c03\u7528')
  expect(w.get('[data-test="ai-submit"]').attributes('disabled')).toBeDefined()
  resolve({status:'completed',diagnosis:{summary:'ignored late result'},tools:[],evidence:[]});await flushPromises()
  expect(w.text()).not.toContain('ignored late result')
  expect(runAIDiagnosis).toHaveBeenCalledTimes(1)
  w.unmount()
})
