import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import DashboardView from '../src/views/DashboardView.vue'
import { getHealth,listProfiles,listRuntime,runDoctor } from '../src/api/rab.js'
vi.mock('../src/api/rab.js',()=>({
 getHealth:vi.fn(),listProfiles:vi.fn(),listRuntime:vi.fn(),getRuntime:vi.fn(),connectRuntime:vi.fn(),disconnectRuntime:vi.fn(),runDoctor:vi.fn()
}))
const deferred=()=>{let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j});return {promise,resolve,reject}}
const profile=name=>({name,ssh_target:name+'@example.test',local_proxy_host:'127.0.0.1',local_proxy_port:7897,remote_bind_host:'127.0.0.1',remote_port:17890,auto_reconnect:true,profile_type:'managed'})
const report=name=>{const check=n=>({name:n,status:'PASS',detail:name+'-proof',error_code:null,http_status:null});return{local:{tcp:check('TCP'),handshake:check('Handshake'),endpoint:check('Endpoint')},ssh:check('SSH'),tunnel:check('Tunnel'),remote_listener:check('Listener'),remote_endpoint:check('Endpoint')}}
it('doctor modal for beta never displays alpha evidence when alpha finishes later',async()=>{
 getHealth.mockResolvedValue({status:'ok',service:'remote-ai-bridge'});listProfiles.mockResolvedValue([profile('alpha'),profile('beta')]);listRuntime.mockResolvedValue([]);
 const a=deferred(),b=deferred();runDoctor.mockImplementation(name=>name==='alpha'?a.promise:b.promise);
 const w=mount(DashboardView);await flushPromises();await w.get('[data-test="doctor-alpha"]').trigger('click');await flushPromises();
 await w.get('[data-test="doctor-panel"] .close-button').trigger('click');await w.get('[data-test="doctor-beta"]').trigger('click');await flushPromises();
 b.resolve(report('beta'));await flushPromises();
 expect(w.get('[data-test="doctor-panel"]').text()).toContain('beta-proof');
 a.resolve(report('alpha'));await flushPromises();
 const panel=w.get('[data-test="doctor-panel"]').text();console.log('ACTUAL modal identifies beta?',panel.includes('beta'),'shows alpha-proof?',panel.includes('alpha-proof'),'shows beta-proof?',panel.includes('beta-proof'));
 expect(panel).toContain('beta-proof');expect(panel).not.toContain('alpha-proof');
 w.unmount()
})


it('a rejected old doctor request cannot clear the newer loading state or show its error',async()=>{
 vi.clearAllMocks()
 getHealth.mockResolvedValue({status:'ok'});listProfiles.mockResolvedValue([profile('alpha'),profile('beta')]);listRuntime.mockResolvedValue([]);
 const a=deferred(),b=deferred();runDoctor.mockImplementation(name=>name==='alpha'?a.promise:b.promise);
 const w=mount(DashboardView);await flushPromises()
 await w.get('[data-test="doctor-alpha"]').trigger('click')
 await w.get('[data-test="doctor-panel"] .close-button').trigger('click')
 await w.get('[data-test="doctor-beta"]').trigger('click')
 a.reject({code:'OLD_FAILURE',message:'alpha-error'});await flushPromises()
 const panel=w.get('[data-test="doctor-panel"]')
 expect(panel.find('.doctor-loading-state').exists()).toBe(true)
 expect(panel.text()).not.toContain('alpha-error')
 b.resolve(report('beta'));await flushPromises()
 expect(panel.text()).toContain('beta-proof')
 w.unmount()
})

it('closing a pending doctor clears the panel and late results never reopen it',async()=>{
 vi.clearAllMocks()
 getHealth.mockResolvedValue({status:'ok'});listProfiles.mockResolvedValue([profile('alpha')]);listRuntime.mockResolvedValue([]);
 const a=deferred();runDoctor.mockReturnValueOnce(a.promise).mockResolvedValueOnce(report('new'))
 const w=mount(DashboardView);await flushPromises()
 await w.get('[data-test="doctor-alpha"]').trigger('click')
 await w.get('[data-test="doctor-panel"] .close-button').trigger('click')
 a.resolve(report('old'));await flushPromises()
 expect(w.find('[data-test="doctor-panel"]').exists()).toBe(false)
 await w.get('[data-test="doctor-alpha"]').trigger('click');await flushPromises()
 expect(w.get('[data-test="doctor-panel"]').text()).toContain('new-proof')
 expect(w.get('[data-test="doctor-panel"]').text()).not.toContain('old-proof')
 w.unmount()
})
