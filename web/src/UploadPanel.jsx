import { useEffect, useRef, useState } from 'react'
import { deleteUpload, getUpload, uploadFile } from './api.js'

const STORE = 't2s-upload-id'

function remember(id) {
  try { id ? sessionStorage.setItem(STORE, id) : sessionStorage.removeItem(STORE) } catch { /* ignore */ }
}

function minutes(s) {
  const m = Math.max(1, Math.round(s / 60))
  return `${m} minute${m === 1 ? '' : 's'}`
}

/**
 * Upload CSV / Excel / SQLite files as a private, temporary database.
 * `onReady(upload | null)` tells the Ask page which database to use.
 */
export default function UploadPanel({ upload, onReady, maxMb = 10, ttlMinutes = 60 }) {
  const [agreed, setAgreed] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const input = useRef(null)

  // Pick up an upload from earlier in this tab, if it hasn't expired.
  useEffect(() => {
    let id = null
    try { id = sessionStorage.getItem(STORE) } catch { /* ignore */ }
    if (id && !upload) getUpload(id).then(onReady).catch(() => remember(null))
  }, [])

  async function onFiles(files) {
    setError('')
    let current = upload
    for (const f of files) {
      if (f.size > maxMb * 1024 * 1024) { setError(`"${f.name}" is larger than ${maxMb} MB.`); continue }
      setBusy(`Reading ${f.name}…`)
      try {
        current = await uploadFile(f, current?.id)
        remember(current.id)
        onReady(current)
      } catch (e) {
        setError(`${f.name}: ${e.message}`)
        break
      }
    }
    setBusy('')
    if (input.current) input.current.value = ''
  }

  async function remove() {
    if (upload) await deleteUpload(upload.id).catch(() => {})
    remember(null)
    onReady(null)
  }

  return (
    <div className="card stack" style={{ gap: 12 }}>
      <div className="row" style={{ alignItems: 'center', gap: 8 }}>
        <span className="lab" style={{ flex: '1 1 auto' }}>Ask about your own data</span>
        {upload ? <span className="tag ok">ready</span> : null}
      </div>

      {!upload ? (
        <>
          <p className="muted" style={{ margin: 0 }}>
            Upload a spreadsheet (CSV or Excel) or a SQLite database, up to {maxMb} MB. Each sheet or file becomes a table.
            Your data is private to this browser tab and deleted after {ttlMinutes} minutes.
          </p>
          <div className="notice">
            To write the SQL, parts of your data (column names, some sample values and a few rows) are sent to outside AI services.
            <b> Don't upload personal, confidential or customer data.</b>
          </div>
          <label className="check">
            <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
            <span>I understand, and my file has no personal or confidential data. <a className="link inline" href="#privacy">Read the privacy page</a></span>
          </label>
        </>
      ) : (
        <>
          <div className="muted">
            Deleted automatically in {minutes(upload.expires_in_s)}. Files: {upload.files.join(', ')}
          </div>
          <div className="row" style={{ gap: 10 }}>
            {upload.tables.map((t) => (
              <div key={t.name} className="card" style={{ flex: '1 1 220px', background: 'var(--panel)' }}>
                <div className="row" style={{ gap: 8, alignItems: 'center' }}>
                  <b className="mono">{t.name}</b>
                  <span className="tag num">{t.rows.toLocaleString()} rows</span>
                </div>
                <div className="muted mono" style={{ marginTop: 6, fontSize: 12.5 }}>
                  {t.columns.map((c) => c.name).join(', ')}
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      <div className="row" style={{ gap: 10, alignItems: 'center' }}>
        <input ref={input} type="file" multiple accept=".csv,.tsv,.txt,.xlsx,.xlsm,.sqlite,.sqlite3,.db"
          onChange={(e) => onFiles([...e.target.files])} hidden />
        <button onClick={() => input.current?.click()} disabled={(!upload && !agreed) || !!busy}>
          {upload ? 'Add another file' : 'Choose file…'}
        </button>
        {upload ? <button onClick={remove} disabled={!!busy}>Delete my data</button> : null}
        {busy ? <span className="muted" role="status">{busy}</span> : null}
      </div>
      {error ? <div className="notice" role="alert">{error}</div> : null}
    </div>
  )
}
