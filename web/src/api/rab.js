import client from './client.js'

export async function getHealth() {
  return (await client.get('/health')).data
}

export async function listProfiles() {
  return (await client.get('/profiles')).data
}

export async function getProfile(name) {
  return (await client.get(`/profiles/${encodeURIComponent(name)}`)).data
}

export async function listRuntime() {
  return (await client.get('/runtime')).data
}

export async function getRuntime(name) {
  return (await client.get(`/runtime/${encodeURIComponent(name)}`)).data
}

export async function connectRuntime(name) {
  return (await client.post(`/runtime/${encodeURIComponent(name)}/connect`)).data
}

export async function disconnectRuntime(name) {
  return (await client.post(`/runtime/${encodeURIComponent(name)}/disconnect`)).data
}

export async function runDoctor(name) {
  return (await client.post(`/doctor/${encodeURIComponent(name)}`, undefined, { timeout: 120000 })).data
}

export async function runAIDiagnosis(name, payload) {
  return (await client.post(`/ai/diagnose/${encodeURIComponent(name)}`, payload, { timeout: 600000 })).data
}

export async function getAISettings() {
  return (await client.get('/ai/settings')).data
}

export async function saveAISettings(payload) {
  return (await client.put('/ai/settings', payload)).data
}

export async function clearAISettings() {
  return (await client.delete('/ai/settings')).data
}

export async function cancelAIDiagnosis(name, payload) {
  return (await client.post(`/ai/diagnose/${encodeURIComponent(name)}/cancel`, payload)).data
}

export async function prepareNaturalConnect(text) {
  return (await client.post('/assistant/connect/prepare', { text })).data
}

export async function confirmNaturalConnect(confirmation_token, accepted) {
  return (await client.post('/assistant/connect/confirm', { confirmation_token, accepted })).data
}

export async function verifyNaturalConnect(name) {
  return (await client.post(`/assistant/connect/${encodeURIComponent(name)}/verify`, {}, { timeout: 60000 })).data
}

export async function prepareHost(payload) {
  return (await client.post('/setup/host/prepare', payload, { timeout: 45000 })).data
}

export async function confirmHost(payload) {
  return (await client.post('/setup/host/confirm', payload, { timeout: 45000 })).data
}

export async function discoverLocalProxy(payload) {
  return (await client.post('/setup/local-proxy/discover', payload, { timeout: 180000 })).data
}

export async function setupManagedProfile(payload) {
  return (await client.post('/setup/managed', payload, { timeout: 600000 })).data
}

export async function updateProfile(name, changes) {
  return (await client.patch(`/profiles/${encodeURIComponent(name)}`, changes)).data
}

export async function deleteProfile(name) {
  return (await client.delete(`/profiles/${encodeURIComponent(name)}`)).data
}

export async function prepareRepair(name,payload) {
  return (await client.post(`/repair/${encodeURIComponent(name)}/prepare`,payload,{timeout:120000})).data
}
export async function confirmRepair(name,payload) {
  return (await client.post(`/repair/${encodeURIComponent(name)}/confirm`,payload,{timeout:120000})).data
}
export async function verifyRepair(name,payload) {
  return (await client.post(`/repair/${encodeURIComponent(name)}/verify`,payload,{timeout:120000})).data
}

export async function deleteLocalProfile(name) {
  return (await client.delete(`/profiles/${encodeURIComponent(name)}?local_only=true`)).data
}

export async function runAIChat(payload) {
  return (await client.post('/ai/chat',payload,{timeout:120000})).data
}
export async function cancelAIChat(payload) {
  return (await client.post('/ai/chat/cancel',payload)).data
}
