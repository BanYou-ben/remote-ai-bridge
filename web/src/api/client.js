import axios from 'axios'

// Classify transport failure using only the request method/path, never its payload.
// POST endpoints performing read-only probes are not mutations.
function hasUncertainWrite(config) {
  const method = config?.method?.toLowerCase()
  if (!method || ['get', 'head', 'options'].includes(method)) return false
  const path = config.url || ''
  const probe = method === 'post' && (
    path.startsWith('/doctor/') ||
    path === '/setup/host/prepare' ||
    path === '/setup/local-proxy/discover' ||
    /^\/assistant\/connect\/[^/]+\/verify$/.test(path)
  )
  return !probe
}

export function normalizeBackendError(error) {
  const body = error?.response?.data?.error
  if (body && typeof body === 'object') {
    return {
      code: typeof body.code === 'string' ? body.code : 'BACKEND_ERROR',
      message: typeof body.message === 'string' ? body.message : 'Backend request failed.',
      retryable: body.retryable === true,
      details: body.details && typeof body.details === 'object' ? body.details : {},
    }
  }
  const timedOut = ['ECONNABORTED', 'ETIMEDOUT'].includes(error?.code)
  const outcomeUnknown = hasUncertainWrite(error?.config)
  if (outcomeUnknown) {
    return {
      code: timedOut ? 'WRITE_TIMEOUT_UNKNOWN' : 'WRITE_CONNECTION_UNKNOWN',
      message: timedOut
        ? '\u8bf7\u6c42\u8d85\u65f6\uff0c\u540e\u53f0\u53ef\u80fd\u4ecd\u5728\u6267\u884c\u3002\u8bf7\u6838\u5b9e\u5b9e\u9645\u72b6\u6001\uff0c\u4e0d\u8981\u76f4\u63a5\u91cd\u8bd5\u3002'
        : '\u8fde\u63a5\u4e2d\u65ad\uff0c\u64cd\u4f5c\u7ed3\u679c\u672a\u77e5\u3002\u8bf7\u6838\u5b9e\u5b9e\u9645\u72b6\u6001\uff0c\u4e0d\u8981\u76f4\u63a5\u91cd\u8bd5\u3002',
      retryable: false,
      details: { outcome_unknown: true },
    }
  }
  if (timedOut) {
    return {
      code: 'REQUEST_TIMEOUT',
      message: '\u7b49\u5f85\u54cd\u5e94\u8d85\u65f6\uff0c\u8bf7\u7a0d\u540e\u91cd\u65b0\u68c0\u6d4b\u3002',
      retryable: true,
      details: {},
    }
  }
  return {
    code: 'BACKEND_UNAVAILABLE',
    message: 'Backend unavailable.',
    retryable: true,
    details: {},
  }
}

const client = axios.create({
  baseURL: '/api',
  timeout: 10000,
})

client.interceptors.response.use(
  (response) => response,
  (error) => Promise.reject(normalizeBackendError(error)),
)

export default client
