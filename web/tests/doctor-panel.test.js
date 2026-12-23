import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import DoctorPanel from '../src/components/DoctorPanel.vue'

function check(name, status, detail, extra = {}) {
  return { name, status, detail, error_code: null, http_status: null, ...extra }
}

const report = {
  local: {
    tcp: check('TCP reachable', 'PASS', 'connection accepted'),
    handshake: check('HTTP proxy handshake', 'FAIL', 'proxy rejected', { error_code: 'PROXY_FAILED' }),
    endpoint: check('Endpoint probe', 'SKIP', 'proxy unavailable'),
  },
  ssh: check('SSH configuration', 'PASS', 'target resolves'),
  tunnel: check('Tunnel process', 'PASS', 'owned process is running'),
  remote_listener: check('Remote listener', 'PASS', 'listener is available'),
  remote_endpoint: check('Remote endpoint', 'PASS', 'endpoint returned', { http_status: 401 }),
}

describe('DoctorPanel', () => {
  it('renders PASS, FAIL and SKIP checks with complete details', () => {
    const wrapper = mount(DoctorPanel, {
      props: { state: { open: true, profileName: 'lab-server', loading: false, report, error: null } },
    })
    expect(wrapper.text()).toContain('通过')
    expect(wrapper.text()).toContain('失败')
    expect(wrapper.text()).toContain('跳过')
    expect(wrapper.text()).toContain('proxy rejected')
    expect(wrapper.text()).toContain('PROXY_FAILED')
    expect(wrapper.text()).toContain('401')
  })

  it('renders API failures and can retry or close', async () => {
    const wrapper = mount(DoctorPanel, {
      props: {
        state: {
          open: true,
          profileName: 'lab-server',
          loading: false,
          report: null,
          error: { code: 'BACKEND_UNAVAILABLE', message: 'Backend unavailable.' },
        },
      },
    })
    expect(wrapper.text()).toContain('诊断失败')
    expect(wrapper.text()).toContain('BACKEND_UNAVAILABLE')
    await wrapper.get('.primary-button').trigger('click')
    await wrapper.get('[aria-label="关闭诊断"]').trigger('click')
    expect(wrapper.emitted('retry')[0]).toEqual(['lab-server'])
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})


it('desktop compact presentation omits only duplicate status strings and retains diagnostic evidence', () => {
  const desktopReport = {
    ...report,
    local: {
      tcp: check('pass', 'PASS', 'ok', {http_status:401}),
      handshake: check('fail','FAIL','failed',{error_code:'CHECK_FAILED'}),
      endpoint: check('skip','SKIP','skipped'),
    },
    ssh: check('SSH configuration','PASS','known host key verified'),
    remote_endpoint: check('Remote endpoint','PASS','endpoint returned status',{http_status:401}),
  }
  const w = mount(DoctorPanel, {props:{compact:true,state:{open:true,profileName:'lab',loading:false,report:desktopReport,error:null}}})
  expect(w.text()).not.toContain('DIAGNOSTICS')
  expect(w.text()).not.toContain('HEALTH')
  const rows = w.findAll('.doctor-check')
  for (const row of rows.slice(0,3)) {
    expect(row.find('.doctor-check-heading > div > span').exists()).toBe(false)
    expect(row.find('.doctor-check-main > p:not(.doctor-detail-label)').exists()).toBe(false)
  }
  expect(w.text()).toContain('401')
  expect(w.text()).toContain('CHECK_FAILED')
  expect(w.text()).toContain('\u8be6\u7ec6\u4fe1\u606f')
  expect(w.text()).toContain('SSH configuration')
  expect(w.text()).toContain('known host key verified')
  expect(w.text()).toContain('endpoint returned status')
  expect(w.findAll('.check-status')).toHaveLength(7)
})
