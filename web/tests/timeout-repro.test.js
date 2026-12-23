import { expect, it, vi } from 'vitest'
import { AxiosError } from 'axios'
import client,{normalizeBackendError} from '../src/api/client.js'
import { runDoctor,setupManagedProfile } from '../src/api/rab.js'
it('does not report mutating timeout as backend-unavailable and retriable',async()=>{
 const original=client.defaults.adapter;const calls=[];client.defaults.adapter=vi.fn(async config=>{
  calls.push({method:config.method,url:config.url,timeout:config.timeout})
  throw new AxiosError('timeout of 10000ms exceeded','ECONNABORTED',config)
 });
 try{
  const doctor=await runDoctor('fixture').catch(e=>e);
  const setup=await setupManagedProfile({marker:'synthetic'}).catch(e=>e);
  const network=normalizeBackendError(new AxiosError('Network Error','ERR_NETWORK'));
  console.log('ACTUAL timeout doctor',JSON.stringify(doctor),'setup',JSON.stringify(setup),'network',JSON.stringify(network),'calls',JSON.stringify(calls));
  expect(calls).toHaveLength(2);
  expect(doctor.code).toBe('REQUEST_TIMEOUT');
  expect(network.code).toBe('BACKEND_UNAVAILABLE');
  expect(setup.code).toBe('WRITE_TIMEOUT_UNKNOWN');
  expect(setup.retryable).toBe(false);
  expect(setup.details.outcome_unknown).toBe(true);
  expect(calls[0].timeout).toBe(120000);
  expect(calls[1].timeout).toBe(600000);
  const interrupted=normalizeBackendError(new AxiosError('Network Error','ERR_NETWORK',{method:'post',url:'/assistant/connect/confirm'}));
  expect(interrupted.code).toBe('WRITE_CONNECTION_UNKNOWN');
  expect(interrupted.retryable).toBe(false);
 }finally{client.defaults.adapter=original}
});
