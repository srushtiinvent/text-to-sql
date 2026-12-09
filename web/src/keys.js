// A visitor's own provider keys. They live only in this browser: for this tab by default,
// or on this device if the visitor ticks "remember". They are sent only with their own
// questions (as X-Provider-Key-* headers) and the server never stores them.

const KEY = 't2s-provider-keys'
const PROVIDERS = ['gemini', 'groq', 'openrouter']

function read(storage) {
  try { return JSON.parse(storage.getItem(KEY) || 'null') } catch { return null }
}

export function loadKeys() {
  const k = read(sessionStorage) || read(localStorage) || {}
  return Object.fromEntries(PROVIDERS.filter((p) => k[p]).map((p) => [p, k[p]]))
}

export function isRemembered() {
  return !!read(localStorage)
}

export function saveKeys(keys, remember) {
  const clean = Object.fromEntries(PROVIDERS.map((p) => [p, (keys[p] || '').trim()]).filter(([, v]) => v))
  try {
    sessionStorage.setItem(KEY, JSON.stringify(clean))
    if (remember) localStorage.setItem(KEY, JSON.stringify(clean))
    else localStorage.removeItem(KEY)
  } catch { /* storage blocked: keys last until the page closes */ }
  return clean
}

export function clearKeys() {
  try { sessionStorage.removeItem(KEY); localStorage.removeItem(KEY) } catch { /* ignore */ }
}

export function keyHeaders(keys) {
  const h = {}
  for (const p of PROVIDERS) if (keys?.[p]) h[`X-Provider-Key-${p[0].toUpperCase()}${p.slice(1)}`] = keys[p]
  return h
}
