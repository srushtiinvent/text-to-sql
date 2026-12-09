import { useEffect, useState } from 'react'
import Ask from './Ask.jsx'
import Evaluation from './Evaluation.jsx'
import Privacy from './Privacy.jsx'
import Decor, { Logo, ThemeIcon } from './Decor.jsx'

const TICKER = ['5 candidates per question', 'grouped by what they return', 'a tiny example settles disagreements', 'asks instead of guessing when unsure', 'read-only by construction']

function initialTheme() {
  try {
    const saved = localStorage.getItem('t2s-theme')
    if (saved === 'day' || saved === 'night') return saved
  } catch { /* storage unavailable */ }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'night' : 'day'
}

// Pages are addressed by the URL hash (#eval, #privacy) so links like "Privacy" work anywhere.
const TABS = { '': 'ask', '#ask': 'ask', '#eval': 'eval', '#privacy': 'privacy' }
const tabFromHash = () => TABS[window.location.hash] || 'ask'

export default function App() {
  const [theme, setTheme] = useState(initialTheme)
  const [tab, setTabState] = useState(tabFromHash)

  useEffect(() => {
    const onHash = () => { setTabState(tabFromHash()); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  function setTab(t) {
    window.location.hash = t === 'ask' ? '' : t
    setTabState(t)
  }

  useEffect(() => {
    try { localStorage.setItem('t2s-theme', theme) } catch { /* storage unavailable */ }
  }, [theme])

  return (
    <div className={`t2s ${theme}`}>
      <Decor />
      <div className="wrap">
        <header className="row" style={{ gap: 16, alignItems: 'center' }}>
          <div className="row" style={{ gap: 12, alignItems: 'center', flex: '1 1 280px' }}>
            <Logo />
            <div>
              <div className="px brand" style={{ fontSize: 26, fontWeight: 700, lineHeight: 1.1 }}>Verified Text-to-SQL</div>
              <div className="lab" style={{ marginTop: 2 }}>queries that check each other</div>
            </div>
          </div>
          <nav aria-label="Pages" className="row" style={{ gap: 8 }}>
            <button className={tab === 'ask' ? 'on' : ''} onClick={() => setTab('ask')}>Ask</button>
            <button className={tab === 'eval' ? 'on' : ''} onClick={() => setTab('eval')}>Evaluation</button>
          </nav>
          <button onClick={() => setTheme(theme === 'day' ? 'night' : 'day')} aria-label="Switch between day and night theme"
            style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <ThemeIcon theme={theme} />
            <span className="hide-sm">{theme === 'day' ? 'Night' : 'Day'}</span>
          </button>
        </header>

        <div className="win ticker" aria-hidden="true">
          <div className="tick px">
            {[...TICKER, ...TICKER].map((t, i) => <span key={i}>{t}</span>)}
          </div>
        </div>

        {/* Ask stays mounted so a typed question, saved key or upload survives a visit to another page. */}
        <div hidden={tab !== 'ask'}><Ask /></div>
        {tab === 'eval' ? <Evaluation /> : null}
        {tab === 'privacy' ? <Privacy /> : null}

        <footer className="muted" style={{ textAlign: 'center' }}>
          Runs on my <a className="link" href="https://llm-gateway-vy5j.onrender.com/" target="_blank" rel="noopener noreferrer">LLM Gateway</a>
          <span aria-hidden="true"> · </span>
          <a className="link" href="#privacy">Privacy</a>
        </footer>
      </div>
    </div>
  )
}
