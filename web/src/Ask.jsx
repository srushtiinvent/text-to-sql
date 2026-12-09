import { useEffect, useRef, useState } from 'react'
import { askStream, getJSON } from './api.js'
import KeyGuide from './KeyGuide.jsx'
import DataPreview from './DataPreview.jsx'
import { loadKeys } from './keys.js'
import { ABOUT, questionsFor } from './samples.js'
import Trace from './Trace.jsx'
import UploadPanel from './UploadPanel.jsx'

// Recorded examples are revealed step by step so the page shows how an answer is reached.
const STEPS = ['retrieval', 'candidates', 'clusters', 'distinguishing', 'judge', 'confidence']
const STATUS = ['finding tables', 'writing candidates', 'running and grouping', 'building a tiny example', 'asking the judge', 'scoring confidence']

function reveal(trace, stage) {
  const out = {}
  STEPS.slice(0, stage).forEach((k) => { out[k] = trace[k] })
  if (stage >= 5) out.judge_error = trace.judge_error
  if (stage >= 6) Object.assign(out, { answer: trace.answer, clarifying_question: trace.clarifying_question, usage: trace.usage, timings_ms: trace.timings_ms })
  return out
}

export default function Ask() {
  const [mode, setMode] = useState('examples')
  const [examples, setExamples] = useState([])
  const [picked, setPicked] = useState(0)
  const [stage, setStage] = useState(0)
  const [databases, setDatabases] = useState([])
  const [database, setDatabase] = useState('shop')
  const [question, setQuestion] = useState('')
  const [evidence, setEvidence] = useState('')
  const [live, setLive] = useState(null)       // partial trace of a live run
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [keys, setKeys] = useState(loadKeys)       // visitor's own provider keys (browser only)
  const [quota, setQuota] = useState(null)         // {free_per_day, free_left, ...}
  const [upload, setUpload] = useState(null)       // visitor's uploaded data, if any
  const [guide, setGuide] = useState(null)         // why the key guide is open, or null
  const timer = useRef(null)
  const abort = useRef(null)
  const guideRef = useRef(null)
  const ownKey = Object.keys(keys).length > 0

  const refreshQuota = () => getJSON('/api/quota').then(setQuota).catch(() => {})

  function openGuide(reason) {
    setGuide(reason)
    setTimeout(() => guideRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50)
  }

  function onUpload(u) {
    setUpload(u)
    setDatabase(u ? u.id : (databases[0]?.name || 'shop'))
  }

  useEffect(() => {
    getJSON('/examples.json').then(setExamples).catch(() => setExamples([]))
    getJSON('/api/databases')
      .then((dbs) => {
        const ok = dbs.filter((d) => d.available)
        setDatabases(ok)
        if (ok.length && !ok.some((d) => d.name === 'shop')) setDatabase(ok[0].name)
      })
      .catch(() => setDatabases([]))
    refreshQuota()
    return () => { clearInterval(timer.current); abort.current?.abort() }
  }, [])

  function play() {
    clearInterval(timer.current)
    setStage(0)
    timer.current = setInterval(() => {
      setStage((s) => {
        if (s >= 6) { clearInterval(timer.current); return s }
        return s + 1
      })
    }, 700)
  }

  // replay whenever the examples load or another one is picked
  useEffect(() => { if (mode === 'examples' && examples.length) play() }, [examples, picked, mode])

  async function runLive() {
    if (busy || question.trim().length < 3) return
    abort.current?.abort()
    abort.current = new AbortController()
    setBusy(true); setError(''); setLive({}); setStatus(STATUS[0])
    try {
      await askStream({ database, question: question.trim(), evidence, keys }, (kind, data) => {
        if (kind === 'error') { setError(data.message); return }
        if (kind === 'need_key') { setLive(null); openGuide(data.reason); return }
        if (kind === 'upload_expired') { onUpload(null); setLive(null); setError(data.message); return }
        if (kind === 'retrieval') { setLive((t) => ({ ...t, retrieval: data })); setStatus(STATUS[1]) }
        else if (kind === 'candidate') setLive((t) => ({ ...t, candidates: [...(t.candidates || []), data].sort((a, b) => a.id - b.id) }))
        else if (kind === 'clusters') {
          setLive((t) => {
            const of = {}
            data.clusters.forEach((k) => k.members.forEach((id) => { of[id] = k.id }))
            return { ...t, clusters: data.clusters, candidates: (t.candidates || []).map((c) => ({ ...c, cluster: of[c.id] ?? null })) }
          })
          setStatus(STATUS[4])
        }
        else if (kind === 'distinguishing') setLive((t) => ({ ...t, distinguishing: data.example }))
        else if (kind === 'judge') { setLive((t) => ({ ...t, judge: data })); setStatus(STATUS[5]) }
        else if (kind === 'final') setLive((t) => ({ ...t, ...data }))
        else if (kind === 'trace') setLive(data)
      }, abort.current.signal)
    } catch (e) {
      if (e.name !== 'AbortError') setError('Could not reach the server. The recorded examples keep working.')
    } finally {
      setBusy(false); setStatus('')
      if (!ownKey) refreshQuota()
    }
  }

  const example = examples[picked]
  const onUploadDb = Boolean(upload && database === upload.id)
  const starters = onUploadDb ? questionsFor(upload.tables) : (ABOUT[database]?.questions || [])
  const dbLabel = onUploadDb ? 'your data' : `the ${database} database`

  function pickStarter(q) {
    setQuestion(q)
    setTimeout(() => document.getElementById('ask-question')?.focus(), 0)
  }
  const shown = mode === 'examples' ? (example ? reveal(example, stage) : null) : live
  const replaying = mode === 'examples' && example && stage < 6

  return (
    <main className="stack">
      <section className="win" aria-label="Ask a question">
        <div className="bar"><span>ask.exe</span><span className="dots" aria-hidden="true"><i /><i /><i /></span></div>
        <div className="pad" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="row" style={{ gap: 8, alignItems: 'center' }}>
            <button className={mode === 'examples' ? 'on' : ''} onClick={() => setMode('examples')}>Recorded examples</button>
            <button className={mode === 'live' ? 'on' : ''} onClick={() => setMode('live')}>Live</button>
            <span className="tag" style={{ marginLeft: 'auto' }}>database: {mode === 'examples' ? (example?.database || 'shop') : (upload && database === upload.id ? 'your data' : database)}</span>
          </div>

          {mode === 'examples' ? (
            <>
              {examples.length === 0 ? <div className="muted">No recorded examples found (web/public/examples.json).</div> : null}
              <div className="row" style={{ gap: 10 }}>
                {examples.map((ex, i) => (
                  <button key={i} className={`chip${i === picked ? ' on' : ''}`} onClick={() => { setPicked(i); if (i === picked) play() }}>
                    {ex.question}
                  </button>
                ))}
              </div>
              {example?.sample ? <div className="muted">Sample trace on the demo shop database, recorded with scripted model replies. Replays instantly and uses no model quota.</div> : null}
              {example?.evidence ? <div className="muted">Hint given with the question: {example.evidence}</div> : null}
              <DataPreview database={example?.database || 'shop'} label={`the ${example?.database || 'shop'} database`} />
              <div className="row" style={{ alignItems: 'center' }}>
                <button className="go" onClick={play}>Replay <span aria-hidden="true">▶</span></button>
                {replaying ? <span className="px muted" role="status" style={{ fontSize: 15 }}>{STATUS[Math.min(stage, 5)]}<span className="blink">_</span></span> : null}
              </div>
            </>
          ) : (
            <>
              <div className="row keyrow" style={{ alignItems: 'center', gap: 10 }}>
                {ownKey ? (
                  <>
                    <span className="tag ok">Using your own key</span>
                    <span className="muted" style={{ flex: '1 1 200px' }}>No daily limit from this site.</span>
                    <button onClick={() => openGuide('manual')}>Manage key</button>
                  </>
                ) : (
                  <>
                    <span className="muted" style={{ flex: '1 1 240px' }}>
                      {quota?.free_left != null
                        ? <>Free live questions left today: <b className="num">{Math.max(0, quota.free_left)}</b> of <span className="num">{quota.free_per_day}</span>.</>
                        : 'Live questions use a shared free AI allowance.'}
                      {' '}The recorded examples are always free.
                    </span>
                    <button onClick={() => openGuide('manual')}>Use my own free key</button>
                  </>
                )}
              </div>
              <UploadPanel upload={upload} onReady={onUpload} maxMb={quota?.upload_max_mb || 10} ttlMinutes={quota?.upload_ttl_minutes || 60} />
              <div className="row" style={{ alignItems: 'end' }}>
                <label style={{ flex: '0 1 220px' }}>
                  <span className="lab">Database</span>
                  <select value={database} onChange={(e) => setDatabase(e.target.value)}>
                    {upload ? <option value={upload.id}>Your uploaded data</option> : null}
                    {(databases.length ? databases : [{ name: 'shop' }]).map((d) => <option key={d.name} value={d.name}>{d.name} (demo)</option>)}
                  </select>
                </label>
                <label style={{ flex: '1 1 420px' }}>
                  <span className="lab">Question</span>
                  <input id="ask-question" type="text" value={question} maxLength={500} placeholder={onUploadDb ? `e.g. How many rows are in ${upload.tables[0]?.name}?` : "Which city has the most Corporate customers?"}
                    onChange={(e) => setQuestion(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') runLive() }} />
                </label>
              </div>
              {starters.length ? (
                <div className="starters">
                  <span className="muted">Not sure what to ask? Click one to try it{onUploadDb ? ' (these are guesses from your column names)' : ''}:</span>
                  <div className="row">
                    {starters.map((q) => <button key={q} className="starter" onClick={() => pickStarter(q)}>{q}</button>)}
                  </div>
                </div>
              ) : null}
              <DataPreview database={database} label={dbLabel} />
              <div className="row" style={{ alignItems: 'end' }}>
                <label style={{ flex: '1 1 420px' }}>
                  <span className="lab">Hint (optional)</span>
                  <input type="text" value={evidence} maxLength={500} placeholder="e.g. last month refers to October 2026"
                    onChange={(e) => setEvidence(e.target.value)} style={{ fontWeight: 500, fontSize: 14 }} />
                </label>
                <button className="go" onClick={runLive} disabled={busy || question.trim().length < 3} style={{ minHeight: 48 }}>
                  {busy ? 'Running' : 'Run'} <span aria-hidden="true">▶</span>
                </button>
              </div>
              {busy && status ? <div className="px muted" role="status" style={{ fontSize: 15 }}>{status}<span className="blink">_</span></div> : null}
              {error ? <div className="notice" role="alert">{error}</div> : null}
            </>
          )}
        </div>
      </section>

      {guide && mode === 'live' ? (
        <div ref={guideRef}>
          <KeyGuide reason={guide} onChange={(k) => { setKeys(k); if (Object.keys(k).length) setError('') }} onClose={() => setGuide(null)} />
        </div>
      ) : null}

      <Trace t={shown} />
    </main>
  )
}
