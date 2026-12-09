import { useState } from 'react'
import { checkKeys, keyProblem, keyWorks } from './api.js'
import { clearKeys, isRemembered, loadKeys, saveKeys } from './keys.js'

const HEADLINE = {
  free_used: "You've used today's free questions",
  site_quota: "The site's free AI allowance is used up for today",
  own_quota: "Your key's free allowance is used up for now",
  bad_key: "Your key didn't work",
  manual: 'Use your own free key',
}

const INTRO = {
  free_used: 'You can keep going with your own free key from Google. It takes about 2 minutes, needs only a Google account, and costs nothing. No card, no coding.',
  site_quota: 'Too many people asked questions today. You can keep going right now with your own free key from Google. It takes about 2 minutes and costs nothing.',
  own_quota: "Google limits how many questions a free key can ask per minute and per day. Wait a minute and try again. If it still fails, your key's daily limit is used up and it resets tomorrow.",
  bad_key: 'The key may have been copied only partly, or it was deleted in Google AI Studio. Copy it again (steps 3 and 4 below) and paste it here.',
  manual: 'With your own free key there is no daily limit from this site. Your questions use your own free Google allowance instead of the shared one.',
}

/**
 * Step-by-step guide to getting a free Gemini key, plus the box to paste it into.
 * `reason` picks the wording; `onChange(keys)` is called after keys are saved or removed.
 */
export default function KeyGuide({ reason = 'manual', onChange, onClose }) {
  const saved = loadKeys()
  const [gemini, setGemini] = useState(saved.gemini || '')
  const [groq, setGroq] = useState(saved.groq || '')
  const [openrouter, setOpenrouter] = useState(saved.openrouter || '')
  const [remember, setRemember] = useState(isRemembered())
  const [show, setShow] = useState(false)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)   // {ok: bool, text}
  const hasSaved = Object.keys(saved).length > 0

  async function saveAndTest() {
    const keys = Object.fromEntries(Object.entries({ gemini, groq, openrouter }).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v))
    if (!Object.keys(keys).length) { setMsg({ ok: false, text: 'Paste your key in the box first.' }); return }
    setBusy(true); setMsg(null)
    try {
      const results = await checkKeys(keys)
      const bad = Object.keys(keys).filter((p) => !keyWorks(results[p]))
      const good = Object.keys(keys).filter((p) => keyWorks(results[p]))
      if (!good.length) {
        const why = keyProblem(results[bad[0]])
        setMsg({ ok: false, text: `That key didn't work${why ? ` (${why})` : ''}. Copy it again from Google AI Studio and paste the whole key.` })
      } else {
        const kept = Object.fromEntries(good.map((p) => [p, keys[p]]))
        saveKeys(kept, remember)
        onChange?.(kept)
        setMsg({ ok: true, text: bad.length ? `Saved. Your ${good.join(' and ')} key works; the ${bad.join(' and ')} key didn't and was left out.` : "Your key works and is saved. Ask your question again." })
      }
    } catch (e) {
      setMsg({ ok: false, text: e.message })
    }
    setBusy(false)
  }

  function remove() {
    clearKeys()
    setGemini(''); setGroq(''); setOpenrouter('')
    onChange?.({})
    setMsg({ ok: true, text: 'Your key was removed from this browser.' })
  }

  return (
    <section className="win pop" aria-label="Use your own free key">
      <div className="bar"><span>{HEADLINE[reason] || HEADLINE.manual}</span>
        {onClose ? <button className="barbtn" onClick={onClose} aria-label="Close">✕</button> : null}
      </div>
      <div className="pad stack" style={{ gap: 16 }}>
        <p className="lead">{INTRO[reason] || INTRO.manual}</p>

        {reason !== 'own_quota' ? (
          <ol className="steps">
            <li>
              <b>Open Google AI Studio.</b>{' '}
              <a className="btnlink" href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer">Open Google AI Studio ↗</a>
              <span className="muted">It opens in a new tab, so this page stays open.</span>
            </li>
            <li><b>Sign in with your Google account</b> (the one you use for Gmail). If Google asks you to accept its terms, accept them.</li>
            <li><b>Click “Create API key”.</b> If it asks you to choose a project, pick the one it suggests.</li>
            <li><b>Copy the key.</b> It's a long code that starts with <code>AIza</code>. Click the copy icon next to it.</li>
            <li><b>Come back to this tab, paste it below and click “Save &amp; test”.</b></li>
          </ol>
        ) : null}

        <div className="card stack" style={{ gap: 12 }}>
          <label>
            <span className="lab">Your Google (Gemini) key</span>
            <div className="row" style={{ gap: 8, flexWrap: 'nowrap' }}>
              <input type={show ? 'text' : 'password'} value={gemini} onChange={(e) => setGemini(e.target.value)}
                placeholder="AIza..." autoComplete="off" spellCheck={false} style={{ flex: 1, minWidth: 0 }} />
              <button type="button" onClick={() => setShow(!show)} aria-pressed={show} style={{ flex: '0 0 auto' }}>{show ? 'Hide' : 'Show'}</button>
            </div>
          </label>
          <details>
            <summary>I also have a Groq or OpenRouter key (optional)</summary>
            <div className="stack" style={{ gap: 10, marginTop: 10 }}>
              <label><span className="lab">Groq key</span>
                <input type={show ? 'text' : 'password'} value={groq} onChange={(e) => setGroq(e.target.value)} placeholder="gsk_..." autoComplete="off" spellCheck={false} /></label>
              <label><span className="lab">OpenRouter key</span>
                <input type={show ? 'text' : 'password'} value={openrouter} onChange={(e) => setOpenrouter(e.target.value)} placeholder="sk-or-..." autoComplete="off" spellCheck={false} /></label>
            </div>
          </details>
          <label className="check">
            <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
            <span>Remember my key on this device. Leave it unticked on a shared computer.</span>
          </label>
          <div className="row" style={{ gap: 10, alignItems: 'center' }}>
            <button className="go" onClick={saveAndTest} disabled={busy}>{busy ? 'Testing…' : 'Save & test'}</button>
            {hasSaved ? <button onClick={remove} disabled={busy}>Remove my key</button> : null}
          </div>
          {msg ? <div className={msg.ok ? 'notice ok' : 'notice'} role="status">{msg.text}</div> : null}
        </div>

        <p className="muted">
          Your key stays in this browser. It is sent only with your own questions, is never saved on our server,
          and your questions then use your own free Google allowance. <a className="link inline" href="#privacy">Privacy</a>
        </p>
      </div>
    </section>
  )
}
