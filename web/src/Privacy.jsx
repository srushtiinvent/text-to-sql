// Plain-language privacy notice. Keep it in step with what the code does:
// api/main.py (keys, limits, uploads), t2s/uploads.py (storage, deletion), web/src/keys.js.

function Section({ title, children }) {
  return (
    <section className="win pop" aria-label={title}>
      <div className="bar"><span>{title}</span></div>
      <div className="pad prose">{children}</div>
    </section>
  )
}

export default function Privacy({ ttlMinutes = 60, freePerDay = 3 }) {
  return (
    <main className="stack">
      <Section title="privacy, in plain words">
        <p className="lead">
          This is a demo. There are no accounts, no advertising and no tracking. To answer a question, the site has to show
          parts of the database to AI services, so please don't upload anything personal or confidential.
        </p>
        <p className="muted">Last updated: 9 December 2026</p>
      </Section>

      <Section title="what happens when you ask a question">
        <ol>
          <li>Your question, any hint you add, and a description of the database go to our server.</li>
          <li>
            The server sends them through the <a className="link inline" href="https://llm-gateway-vy5j.onrender.com/" target="_blank" rel="noopener noreferrer">LLM Gateway</a> to
            AI services (Google Gemini, Groq and OpenRouter) to write and check SQL. What they receive: table and column names,
            some sample values from the data, and sometimes a few rows used to compare two possible answers.
          </li>
          <li>The SQL runs on our server in read-only mode. The answer comes back to your browser.</li>
        </ol>
        <p>
          The site uses the <b>free</b> plans of these AI services. Free plans may keep what they receive and use it to improve
          their products, and Google says people may review it. Their policies:{' '}
          <a className="link inline" href="https://ai.google.dev/gemini-api/terms" target="_blank" rel="noopener noreferrer">Google Gemini API</a>,{' '}
          <a className="link inline" href="https://groq.com/privacy-policy/" target="_blank" rel="noopener noreferrer">Groq</a>,{' '}
          <a className="link inline" href="https://openrouter.ai/privacy" target="_blank" rel="noopener noreferrer">OpenRouter</a>.
          The gateway may briefly cache identical requests so the same question isn't sent twice.
        </p>
        <p>Our server does not save your questions or answers.</p>
      </Section>

      <Section title="your uploaded data">
        <ul>
          <li>Your file is turned into a temporary database on our server, readable only from the browser tab you uploaded it from.</li>
          <li>It is deleted after <b>{ttlMinutes} minutes</b>, when you click “Delete my data”, or when the server restarts, whichever comes first.</li>
          <li>It is never shown to other visitors and never used for anything except answering your questions.</li>
          <li>Parts of it go to the AI services as described above. <b>Do not upload personal data</b> (names with contact details, salaries of real people, ID numbers, health information) <b>or anything confidential.</b> Use sample or made-up data instead.</li>
        </ul>
      </Section>

      <Section title="your own key">
        <ul>
          <li>If you add your own key, it stays in your browser: for this tab only, or on this device if you tick “Remember”.</li>
          <li>It is sent only with your own questions, passed to the AI service for that question, and never saved or logged by our server. The LLM Gateway also states that it never stores or logs keys.</li>
          <li>Questions asked with your key use your own free allowance with that AI service, under your agreement with them.</li>
          <li>You can remove it any time with “Remove my key”. To cancel it completely, delete it in Google AI Studio.</li>
        </ul>
      </Section>

      <Section title="what the server keeps, and for how long">
        <ul>
          <li><b>Your IP address</b>, in memory only, to stop abuse: for one minute (questions per minute), until the end of the day (your {freePerDay} free questions) and for one hour (uploads per hour). Nothing is written to disk and it all disappears on restart.</li>
          <li><b>Standard server logs</b> kept by our hosting provider (Render), such as which page was requested, when, and from which IP address. Your questions, data and keys are not part of these logs.</li>
          <li><b>In your browser:</b> your light/dark theme choice, your key if you chose to keep it, and the name of your upload for this tab.</li>
        </ul>
      </Section>

      <Section title="questions">
        <p>
          This site is a personal project. Questions about this page can be raised on the project's{' '}
          <a className="link inline" href="https://github.com/srushtiinvent/text-to-sql" target="_blank" rel="noopener noreferrer">GitHub page</a>.
        </p>
      </Section>
    </main>
  )
}
