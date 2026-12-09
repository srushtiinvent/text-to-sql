import { useEffect, useState } from 'react'
import { getJSON } from './api.js'
import { ABOUT } from './samples.js'

/**
 * "What's in this data?": a plain description, then each table's columns and first few rows,
 * so a visitor knows what they can ask before they type a question.
 */
export default function DataPreview({ database, label }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [table, setTable] = useState(0)
  const about = ABOUT[database]

  // A different database means different tables: drop what was loaded.
  useEffect(() => { setData(null); setError(''); setTable(0) }, [database])

  useEffect(() => {
    if (!open || data || !database) return
    let live = true
    getJSON(`/api/databases/${encodeURIComponent(database)}/preview`)
      .then((d) => { if (live) setData(d) })
      .catch(() => { if (live) setError("Couldn't load a preview of this data right now.") })
    return () => { live = false }
  }, [open, data, database])

  const t = data?.tables?.[table]
  return (
    <div className="preview">
      <button className="toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span aria-hidden="true">{open ? '▾' : '▸'}</span> {open ? 'Hide' : 'See'} what's in {label || 'this data'}
      </button>
      {open ? (
        <div className="card previewbody">
          {about ? (
            <>
              <p className="lead" style={{ margin: 0 }}>{about.summary}</p>
              <ul className="facts">{about.facts.map((f) => <li key={f}>{f}</li>)}</ul>
            </>
          ) : null}
          {error ? <div className="notice">{error}</div> : null}
          {!data && !error ? <div className="muted">Loading…</div> : null}
          {data ? (
            <>
              <div className="row" role="tablist" aria-label="Tables" style={{ gap: 8 }}>
                {data.tables.map((x, i) => (
                  <button key={x.name} role="tab" aria-selected={i === table} className={`tabbtn${i === table ? ' on' : ''}`} onClick={() => setTable(i)}>
                    {x.name} <span className="num">({x.row_count?.toLocaleString() ?? '?'})</span>
                  </button>
                ))}
              </div>
              {t ? (
                <div role="tabpanel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div className="muted">
                    Table <b className="mono">{t.name}</b> has <span className="num">{t.row_count?.toLocaleString() ?? '?'}</span> rows. Its columns:
                  </div>
                  <ul className="cols">
                    {t.columns.map((c) => (
                      <li key={c.name}>
                        <span className="mono">{c.name}</span>
                        {c.description ? <span className="muted"> · {c.description}</span> : null}
                      </li>
                    ))}
                  </ul>
                  {t.sample?.rows?.length ? (
                    <>
                      <div className="muted">First {t.sample.rows.length} rows:</div>
                      <div className="scroll">
                        <table>
                          <thead><tr>{t.sample.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                          <tbody>
                            {t.sample.rows.map((r, i) => (
                              <tr key={i}>{r.map((v, j) => <td key={j}>{v === null ? 'NULL' : String(v)}</td>)}</tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  ) : <div className="muted">This table is empty.</div>}
                </div>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
