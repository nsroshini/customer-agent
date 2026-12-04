import { useRef, useState, type FormEvent } from 'react'
import { Badge, Card, ErrorBox, Loading, PageTitle } from '../components/ui'
import { buttonClass, inputClass, label, secondaryButtonClass, when } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { api, type ChainVerification, type UploadResult } from '../services/api'

function Stat({ name, value, tone = 'text-slate-900' }: { name: string; value: string | number; tone?: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <p className="text-xs uppercase tracking-wide text-slate-500">{name}</p>
      <p className={`mt-1 text-2xl font-semibold ${tone}`}>{value}</p>
    </div>
  )
}

function Bars({ data }: { data: Record<string, number> }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1])
  const max = Math.max(1, ...entries.map(([, v]) => v))
  if (entries.length === 0) return <p className="text-sm text-slate-500">No data yet.</p>
  return (
    <ul className="space-y-1.5">
      {entries.map(([k, v]) => (
        <li key={k} className="grid grid-cols-[150px_1fr_40px] items-center gap-2 text-sm">
          <span className="truncate capitalize text-slate-700">{label(k)}</span>
          <span className="h-2.5 rounded bg-slate-100" aria-hidden="true">
            <span className="block h-2.5 rounded bg-indigo-500" style={{ width: `${(v / max) * 100}%` }} />
          </span>
          <span className="text-right tabular-nums text-slate-600">{v}</span>
        </li>
      ))}
    </ul>
  )
}

function SystemHealth() {
  const ready = useLoad(() => api.readiness())
  const llm = useLoad(() => api.llmHealth())
  const dot = (ok: boolean | undefined) => (
    <span aria-hidden="true" className={`inline-block h-2.5 w-2.5 rounded-full ${ok === undefined ? 'bg-amber-400' : ok ? 'bg-emerald-500' : 'bg-rose-500'}`} />
  )
  return (
    <Card title="System health" actions={<button type="button" className={secondaryButtonClass} onClick={() => { ready.reload(); llm.reload() }}>Check again</button>}>
      <ul className="space-y-2 text-sm">
        <li className="flex items-center gap-2">
          {dot(ready.data ? ready.data.database === 'ok' : ready.error ? false : undefined)}
          Database: {ready.data?.database ?? (ready.error ? 'unreachable' : '…')}
        </li>
        <li className="flex items-center gap-2">
          {dot(llm.data ? llm.data.available && llm.data.model_installed : llm.error ? false : undefined)}
          Local LLM ({llm.data?.model ?? '…'}):{' '}
          {llm.data
            ? llm.data.available
              ? `${llm.data.model_loaded ? 'loaded' : 'not loaded (loads on first use)'}${llm.data.gpu_fraction !== null ? `, ${Math.round(llm.data.gpu_fraction * 100)}% on GPU` : ''}`
              : 'not running: policy answers fall back to quoting documents'
            : llm.error ?? '…'}
        </li>
      </ul>
    </Card>
  )
}

export function DashboardPage() {
  const { data: s, error, reload } = useLoad(() => api.stats())
  return (
    <>
      <div className="flex items-center justify-between">
        <PageTitle>Dashboard</PageTitle>
        <button type="button" className={secondaryButtonClass} onClick={reload}>
          Refresh
        </button>
      </div>
      <ErrorBox message={error} />
      {!s && !error && <Loading />}
      {s && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat name={`Chat turns (${s.window_days}d)`} value={s.chat_turns} />
            <Stat name="Median reply time" value={s.latency_ms_median === null ? '—' : `${Math.round(s.latency_ms_median)} ms`} />
            <Stat name={`Escalations (${s.window_days}d)`} value={s.escalations} />
            <Stat name="Open urgent tickets" value={s.open_urgent_tickets} tone={s.open_urgent_tickets ? 'text-rose-600' : 'text-slate-900'} />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <Card title={`Intents (last ${s.window_days} days)`}>
              <Bars data={s.intents} />
            </Card>
            <Card title="How intents were decided">
              <Bars data={s.intent_sources} />
              <p className="mt-2 text-xs text-slate-500">
                rules → embeddings → LLM fallback; "context" = a follow-up answer. p90 reply time:{' '}
                {s.latency_ms_p90 === null ? '—' : `${s.latency_ms_p90} ms`}
              </p>
            </Card>
            <Card title="Open tickets by priority">
              <Bars data={s.tickets_by_priority} />
            </Card>
            <Card title="All tickets by status">
              <Bars data={s.tickets_by_status} />
            </Card>
            <Card title={`Security events (last ${s.window_days} days)`}>
              <Bars data={s.security_events} />
            </Card>
            <Card title="Data">
              <dl className="grid grid-cols-2 gap-y-1 text-sm">
                <dt className="text-slate-500">Orders</dt>
                <dd>{s.orders}</dd>
                <dt className="text-slate-500">Conversations</dt>
                <dd>{s.conversations}</dd>
                {Object.entries(s.users_by_role).map(([r, n]) => (
                  <div key={r} className="contents">
                    <dt className="capitalize text-slate-500">{label(r)}s</dt>
                    <dd>{n}</dd>
                  </div>
                ))}
                {Object.entries(s.kb_documents).map(([st, n]) => (
                  <div key={st} className="contents">
                    <dt className="text-slate-500">KB docs ({st})</dt>
                    <dd>{n}</dd>
                  </div>
                ))}
              </dl>
            </Card>
          </div>
          <SystemHealth />
        </div>
      )}
    </>
  )
}

export function KnowledgeBasePage() {
  const docs = useLoad(() => api.kbDocuments())
  const fileInput = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<UploadResult | null>(null)

  async function upload(e: FormEvent) {
    e.preventDefault()
    const file = fileInput.current?.files?.[0]
    if (!file) return
    setBusy(true)
    setError(null)
    setResult(null)
    try {
      setResult(await api.uploadKb(file))
      if (fileInput.current) fileInput.current.value = ''
      docs.reload()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function remove(id: number, filename: string) {
    if (!window.confirm(`Remove "${filename}" from the knowledge base?`)) return
    setError(null)
    try {
      await api.deleteKb(id)
      docs.reload()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <>
      <PageTitle>Knowledge base</PageTitle>
      <div className="space-y-4">
        <Card title="Upload a document">
          <form className="flex flex-wrap items-center gap-3" onSubmit={upload}>
            <input ref={fileInput} type="file" accept=".md,.txt,text/markdown,text/plain" className={`${inputClass} max-w-sm`} aria-label="Document file" />
            <button className={buttonClass} disabled={busy}>
              {busy ? 'Indexing…' : 'Upload'}
            </button>
          </form>
          <p className="mt-2 text-xs text-slate-500">
            Markdown or plain text, UTF-8, up to 1 MB. Every document is scanned for prompt-injection text;
            suspicious documents are quarantined and never used for answers. Uploading a file with an existing
            name replaces the old version.
          </p>
          {result && (
            <p role="status" className={`mt-3 rounded-lg px-3 py-2 text-sm ${result.status === 'quarantined' ? 'bg-rose-50 text-rose-800' : 'bg-emerald-50 text-emerald-800'}`}>
              {result.filename}: {result.status}
              {result.chunks ? ` (${result.chunks} chunks)` : ''}
              {result.reasons.length > 0 && ` — flagged: ${result.reasons.map(label).join(', ')}`}
            </p>
          )}
          <div className="mt-3">
            <ErrorBox message={error} />
          </div>
        </Card>
        <Card title="Documents">
          <ErrorBox message={docs.error} />
          {!docs.data && !docs.error && <Loading />}
          {docs.data && (
            <table className="w-full text-sm">
              <thead className="text-left text-slate-600">
                <tr>
                  <th className="p-2">Title</th>
                  <th className="p-2">File</th>
                  <th className="p-2">Category</th>
                  <th className="p-2">Status</th>
                  <th className="p-2">Chunks</th>
                  <th className="p-2">Added</th>
                  <th className="p-2" />
                </tr>
              </thead>
              <tbody>
                {docs.data.map((d) => (
                  <tr key={d.id} className="border-t border-slate-100">
                    <td className="p-2">{d.title}</td>
                    <td className="p-2 font-mono text-xs">{d.filename}</td>
                    <td className="p-2 capitalize">{d.category}</td>
                    <td className="p-2">
                      <Badge value={d.status} />
                    </td>
                    <td className="p-2 tabular-nums">{d.chunk_count}</td>
                    <td className="p-2 text-slate-500">{when(d.created_at)}</td>
                    <td className="p-2 text-right">
                      <button type="button" className={secondaryButtonClass} onClick={() => void remove(d.id, d.filename)}>
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
                {docs.data.length === 0 && (
                  <tr>
                    <td colSpan={7} className="p-4 text-center text-slate-500">
                      No documents indexed.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </Card>
      </div>
    </>
  )
}

const AUDIT_ACTIONS = [
  'auth.login',
  'order.read',
  'chat.message',
  'chat.escalation',
  'chat.injection_suspected',
  'chat.output_blocked',
  'ticket.create',
  'ticket.update',
  'ticket.read',
  'kb.ingest',
  'kb.quarantine',
  'kb.delete',
]

/** Recomputes the tamper-evident audit hash chain. The head shown here should be copied
 *  somewhere outside this database: it is the anchor that also reveals removed newest rows. */
function ChainCheck({ onDone }: { onDone: () => void }) {
  const [result, setResult] = useState<ChainVerification | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [anchor, setAnchor] = useState('')

  const run = async () => {
    setBusy(true)
    setError(null)
    try {
      const [seq, hash] = anchor.trim() ? anchor.trim().split(':') : []
      setResult(await api.verifyAudit(seq ? Number(seq) : undefined, hash))
      onDone()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mb-4 rounded-xl border border-slate-200 bg-white p-3 text-sm">
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex-1">
          <span className="block text-slate-600">Anchor from an earlier check (optional, seq:hash)</span>
          <input className={`${inputClass} w-full font-mono text-xs`} value={anchor} onChange={(e) => setAnchor(e.target.value)} />
        </label>
        <button type="button" className={buttonClass} disabled={busy} onClick={run}>
          {busy ? 'Verifying…' : 'Verify integrity'}
        </button>
      </div>
      <ErrorBox message={error} />
      {result && (
        <div className={`mt-2 ${result.ok ? 'text-emerald-800' : 'text-red-800'}`} role="status">
          <p className="font-medium">
            {result.ok
              ? `Chain intact: ${result.checked} records verified.`
              : `Tampering detected: ${result.problems.length} problem(s) in ${result.checked} records.`}
          </p>
          {!result.ok && (
            <ul className="mt-1 list-disc pl-5 font-mono text-xs">
              {result.problems.map((p, i) => (
                <li key={i}>
                  {String(p.problem)} at #{String(p.seq ?? p.anchor_seq ?? '?')}
                </li>
              ))}
            </ul>
          )}
          {result.head_seq !== null && (
            <p className="mt-1 break-all font-mono text-xs text-slate-600">
              Current head (save outside this app): {result.head_seq}:{result.head_hash}
            </p>
          )}
        </div>
      )}
    </div>
  )
}

export function AuditPage() {
  const [action, setAction] = useState('')
  const { data, error, reload } = useLoad(() => api.auditLogs(action || undefined), [action])
  return (
    <>
      <PageTitle>Audit log</PageTitle>
      <div className="mb-4 flex items-end gap-3">
        <label className="text-sm">
          <span className="block text-slate-600">Action</span>
          <select className={inputClass} value={action} onChange={(e) => setAction(e.target.value)}>
            <option value="">All (latest 100)</option>
            {AUDIT_ACTIONS.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className={secondaryButtonClass} onClick={reload}>
          Refresh
        </button>
      </div>
      <ChainCheck onDone={reload} />
      <ErrorBox message={error} />
      {!data && !error && <Loading />}
      {data && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-slate-600">
              <tr>
                <th className="p-2">Time</th>
                <th className="p-2">Action</th>
                <th className="p-2">Outcome</th>
                <th className="p-2">Actor</th>
                <th className="p-2">Resource</th>
                <th className="p-2">Details</th>
              </tr>
            </thead>
            <tbody>
              {data.map((row) => (
                <tr key={row.id} className="border-t border-slate-100 align-top">
                  <td className="whitespace-nowrap p-2 text-slate-500">{when(row.created_at)}</td>
                  <td className="p-2 font-mono text-xs">{row.action}</td>
                  <td className="p-2">
                    <Badge value={row.outcome} />
                  </td>
                  <td className="p-2">{row.actor_user_id ?? '—'}</td>
                  <td className="p-2 font-mono text-xs">
                    {row.resource_type ? `${row.resource_type}:${row.resource_id ?? ''}` : '—'}
                  </td>
                  <td className="max-w-md break-words p-2 font-mono text-xs text-slate-600">
                    {row.details_json ? JSON.stringify(row.details_json) : ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}


const SYNC_STATUSES = ['pending', 'in_progress', 'done', 'failed', 'conflict'] as const

/** The persistent outbox: tickets waiting for (or refused by) the remote helpdesk. Nothing is deleted. */
export function SyncPage() {
  const { data, error, reload } = useLoad(() => api.syncOverview())
  const [message, setMessage] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const act = async (fn: () => Promise<string>) => {
    setActionError(null)
    try {
      setMessage(await fn())
      reload()
    } catch (e) {
      setActionError((e as Error).message)
    }
  }
  const runNow = () =>
    act(async () => {
      const r = await api.syncRun()
      return r.online
        ? `Sent ${r.sent}, retry later ${r.retry_later}, failed ${r.failed}, conflicts ${r.conflicts}.`
        : 'Remote helpdesk is offline: nothing was sent and no attempts were used.'
    })

  return (
    <>
      <PageTitle>Sync queue</PageTitle>
      <ErrorBox message={error ?? actionError} />
      {!data && !error && <Loading />}
      {data && (
        <div className="space-y-4">
          <Card
            title="Helpdesk sync"
            actions={
              <button type="button" className={buttonClass} onClick={runNow}>
                Sync now
              </button>
            }
          >
            <div className="flex flex-wrap gap-4 text-sm">
              {SYNC_STATUSES.map((s) => (
                <span key={s}>
                  <Badge value={s} /> {data.counts[s] ?? 0}
                </span>
              ))}
            </div>
            {message && <p className="mt-2 text-sm text-slate-600" role="status">{message}</p>}
          </Card>
          <Card title="Latest items">
            {data.items.length === 0 ? (
              <p className="text-sm text-slate-500">The queue is empty.</p>
            ) : (
              <table className="w-full text-sm">
                <thead className="text-left text-slate-500">
                  <tr>
                    <th className="py-1">Key</th>
                    <th>Status</th>
                    <th>Attempts</th>
                    <th>Next attempt</th>
                    <th>Last error</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((i) => (
                    <tr key={i.id} className="border-t border-slate-100">
                      <td className="py-1 font-mono">{i.idempotency_key}</td>
                      <td>
                        <Badge value={i.status} />
                      </td>
                      <td>{i.attempts}</td>
                      <td>{i.status === 'pending' ? when(i.next_attempt_at) : '—'}</td>
                      <td className="text-slate-600">{i.last_error ?? '—'}</td>
                      <td className="text-right">
                        {(i.status === 'failed' || i.status === 'conflict') && (
                          <button
                            type="button"
                            className={secondaryButtonClass}
                            onClick={() => act(async () => (await api.syncRetry(i.id), `Item ${i.id} queued again.`))}
                          >
                            Retry
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      )}
    </>
  )
}