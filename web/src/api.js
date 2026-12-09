// Thin client for the FastAPI backend (see api/main.py).
import { keyHeaders } from './keys.js'

export async function getJSON(path) {
  const r = await fetch(path)
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`)
  return r.json()
}

/** The server's error detail is either text or {code, message}. */
function detailOf(body) {
  const d = body?.detail
  return d && typeof d === 'object' ? d : { code: '', message: d || '' }
}

/** Friendly text for the failures a visitor can actually hit. */
export function explainError(status, detail) {
  if (detail && typeof detail === 'object') {
    if (detail.message) return detail.message
    detail = ''
  }
  if (status === 429) return 'Too many questions in a minute. Wait a little and try again, or use the recorded examples.'
  if (status === 404) return 'That database is not configured on this server.'
  const d = String(detail || '')
  if (/429|quota|no_provider_available|Too Many Requests/i.test(d))
    return "Today's free model quota is used up. It resets at 5:30 AM IST. The recorded examples keep working."
  return d || 'Something went wrong while answering. The recorded examples keep working.'
}

/**
 * Ask a question and receive pipeline steps as they happen (Server-Sent Events over fetch).
 * onEvent(kind, data) is called for: retrieval, candidate, clusters, distinguishing, judge,
 * final, trace (the complete trace), error, need_key (the visitor should add their own key:
 * free questions used, the site's quota is out, or their key failed) and upload_expired.
 */
export async function askStream({ database, question, evidence, keys }, onEvent, signal) {
  const r = await fetch('/api/ask/stream', {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...keyHeaders(keys) },
    body: JSON.stringify({ database, question, evidence: evidence || '' }),
    signal,
  })
  if (!r.ok || !r.body) {
    let body = null
    try { body = await r.json() } catch { /* not JSON */ }
    const d = detailOf(body)
    if (d.code === 'free_questions_used') onEvent('need_key', { reason: 'free_used', message: d.message })
    else if (d.code === 'upload_expired') onEvent('upload_expired', { message: d.message })
    else onEvent('error', { message: explainError(r.status, d.code ? d : d.message) })
    return
  }
  const reader = r.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let cut
    while ((cut = buf.indexOf('\n\n')) !== -1) {
      const block = buf.slice(0, cut)
      buf = buf.slice(cut + 2)
      let kind = 'message'
      const data = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) kind = line.slice(6).trim()
        else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
      }
      if (!data.length) continue
      let payload
      try { payload = JSON.parse(data.join('\n')) } catch { continue }
      if (kind === 'error') payload = { message: explainError(0, payload.message) }
      if (kind === 'llm_failure') {
        kind = 'need_key'
        payload = { reason: payload.kind === 'key' ? 'bad_key' : (payload.own_keys ? 'own_quota' : 'site_quota') }
      }
      onEvent(kind, payload)
    }
  }
}

async function send(path, init) {
  let r
  try { r = await fetch(path, init) } catch { throw new Error('Could not reach the server. Check your connection and try again.') }
  let body = null
  try { body = await r.json() } catch { /* not JSON */ }
  if (!r.ok) throw new Error(explainError(r.status, detailOf(body).code ? detailOf(body) : detailOf(body).message))
  return body
}

/** Upload one CSV / Excel / SQLite file. `into` adds it to an earlier upload. */
export function uploadFile(file, into) {
  const headers = { 'X-Filename': encodeURIComponent(file.name), 'content-type': 'application/octet-stream' }
  if (into) headers['X-Upload-Into'] = into
  return send('/api/uploads', { method: 'POST', headers, body: file })
}

export function getUpload(id) {
  return send(`/api/uploads/${encodeURIComponent(id)}`)
}

export function deleteUpload(id) {
  return send(`/api/uploads/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

/** Test keys through the gateway. Returns {provider: result}; result shapes vary, see keyWorks. */
export function checkKeys(keys) {
  return send('/api/keys/check', {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(keys),
  }).then((b) => b.results || {})
}

export function keyWorks(result) {
  if (result === true) return true
  if (!result || typeof result !== 'object') return false
  return result.ok === true || result.valid === true || result.status === 'ok'
}

export function keyProblem(result) {
  if (result && typeof result === 'object') return result.error || result.message || result.reason || ''
  return typeof result === 'string' ? result : ''
}
