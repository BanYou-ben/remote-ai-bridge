import {flushPromises,mount} from '@vue/test-utils'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import DesktopProfileDelete from '../src/components/DesktopProfileDelete.vue'
import {getProfile,getRuntime,deleteLocalProfile} from '../src/api/rab.js'
vi.mock('../src/api/rab.js',()=>({getProfile:vi.fn(),getRuntime:vi.fn(),deleteLocalProfile:vi.fn()}))
const profile={name:'target',schema_version:2,profile_type:'managed',ssh_target:'user@example.test',key_id:'fixture-key-id',local_proxy_port:7897,remote_port:17890}
const stopped={profile_name:'target',state:'STOPPED',runtime_present:false,process_alive:null}
const deleted={name:'target',local_only:true,credentials_retained:true,stopped_owned_process:false,removed_stale_runtime:false}
const d=x=>'[data-test="desktop-delete-'+x+'"]'
let w
async function open(name='target'){w=mount(DesktopProfileDelete,{props:{name}});await flushPromises();return w}
beforeEach(()=>{vi.resetAllMocks();getProfile.mockResolvedValue(profile);getRuntime.mockResolvedValue(stopped);deleteLocalProfile.mockResolvedValue(deleted)})
afterEach(()=>{w?.unmount()})
describe('local-only target-bound deletion',()=>{
 it.each(['legacy','managed'])('deletes only confirmed stopped %s and independently reads absence',async type=>{
   const p={...profile,profile_type:type,schema_version:type==='managed'?2:1}
   getProfile.mockReset().mockResolvedValueOnce(p).mockResolvedValueOnce(p).mockRejectedValueOnce({code:'PROFILE_NOT_FOUND'})
   await open()
   expect(w.get(d('target')).text()).toBe('target')
   expect(w.text()).toContain('仅删除此应用的本地配置记录')
   expect(w.text()).toContain('不会删除服务器、远程文件、SSH 凭据')
   expect(w.text()).not.toContain('fixture-key-id')
   expect(deleteLocalProfile).not.toHaveBeenCalled()
   await w.get(d('confirm')).trigger('click');await flushPromises()
   expect(deleteLocalProfile).toHaveBeenCalledExactlyOnceWith('target')
   expect(getProfile).toHaveBeenCalledTimes(3)
   expect(w.emitted('deleted')).toEqual([['target']])
 })
 it.each(['READY','UNKNOWN','FAILED','UNSUPERVISED'])('blocks active/unknown/persisted %s',async state=>{
   getRuntime.mockResolvedValue({profile_name:'target',state,runtime_present:state==='UNSUPERVISED',process_alive:state==='READY'?true:null})
   await open()
   expect(w.get(d('locked')).exists()).toBe(true)
   expect(w.get(d('confirm')).attributes('disabled')).toBeDefined()
   await w.get(d('confirm')).trigger('click')
   expect(deleteLocalProfile).not.toHaveBeenCalled()
 })
 it('cancel closes without any deletion',async()=>{
   await open()
   await w.get(d('cancel')).trigger('click')
   expect(w.emitted('close')).toHaveLength(1)
   expect(deleteLocalProfile).not.toHaveBeenCalled()
 })
 it('preflight staleness prevents deleting a replaced same-name configuration',async()=>{
   getProfile.mockReset().mockResolvedValueOnce(profile).mockResolvedValueOnce({...profile,key_id:'replacement'})
   await open()
   await w.get(d('confirm')).trigger('click');await flushPromises()
   expect(w.get(d('error')).text()).toContain('PROFILE_CHANGED')
   expect(deleteLocalProfile).not.toHaveBeenCalled()
 })
 it('fresh ownership check blocks a connection that became active',async()=>{
   getRuntime.mockReset().mockResolvedValueOnce(stopped).mockResolvedValueOnce({...stopped,state:'READY',runtime_present:true,process_alive:true})
   await open()
   await w.get(d('confirm')).trigger('click');await flushPromises()
   expect(w.get(d('error')).text()).toContain('PROFILE_DELETE_RUNTIME_REMAINS')
   expect(deleteLocalProfile).not.toHaveBeenCalled()
 })
 it('prevents double-click while deleting and requires verified absence; timeout never replays',async()=>{
   let reject
   deleteLocalProfile.mockReturnValueOnce(new Promise((_,r)=>reject=r))
   await open()
   const confirm=w.get(d('confirm'))
   await confirm.trigger('click');await flushPromises()
   await confirm.trigger('click')
   expect(deleteLocalProfile).toHaveBeenCalledTimes(1)
   reject({code:'WRITE_TIMEOUT_UNKNOWN',details:{outcome_unknown:true}})
   await flushPromises()
   expect(w.get(d('error')).text()).toContain('删除结果未知')
   expect(confirm.attributes('disabled')).toBeDefined()
   await confirm.trigger('click')
   expect(deleteLocalProfile).toHaveBeenCalledTimes(1)
   expect(w.emitted('deleted')).toBeUndefined()
 })
 it('does not claim deletion when successful response has no absent store readback',async()=>{
   await open()
   await w.get(d('confirm')).trigger('click');await flushPromises()
   expect(w.get(d('notice')).text()).toContain('删除结果未确认')
   expect(w.emitted('deleted')).toBeUndefined()
   expect(w.emitted('changed')).toEqual([['target']])
 })
})
