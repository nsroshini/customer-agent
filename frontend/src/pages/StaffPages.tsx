import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { Badge, Card, ErrorBox, Loading, PageTitle } from '../components/ui'
import { buttonClass, inputClass, label, secondaryButtonClass, when } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { TICKET_STATUSES, api, type StaffTicketDetail, type TicketStatus } from '../services/api'

export function TicketQueuePage() {
  const [status, setStatus] = useState('')
  const [priority, setPriority] = useState('')
  const [openOnly, setOpenOnly] = useState(true)
  const { data, error, reload } = useLoad(
    () => api.staffTickets({ status, priority, open_only: openOnly && !status }),
    [status, priority, openOnly],
  )

  return (
    <>
      <PageTitle>Ticket queue</PageTitle>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="block text-slate-600">Status</span>
          <select className={inputClass} value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Any</option>
            {TICKET_STATUSES.map((s) => (
              <option key={s} value={s}>
                {label(s)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-slate-600">Priority</span>
          <select className={inputClass} value={priority} onChange={(e) => setPriority(e.target.value)}>
            <option value="">Any</option>
            {['urgent', 'high', 'medium', 'low'].map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 pb-2 text-sm text-slate-700">
          <input type="checkbox" checked={openOnly} disabled={!!status} onChange={(e) => setOpenOnly(e.target.checked)} />
          Open tickets only
        </label>
        <button type="button" className={secondaryButtonClass} onClick={reload}>
          Refresh
        </button>
      </div>
      <ErrorBox message={error} />
      {!data && !error && <Loading />}
      {data && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-slate-600">
              <tr>
                <th className="p-2">Ticket</th>
                <th className="p-2">Priority</th>
                <th className="p-2">Status</th>
                <th className="p-2">Category</th>
                <th className="p-2">Customer</th>
                <th className="p-2">Order</th>
                <th className="p-2">Assigned</th>
                <th className="p-2">Created</th>
              </tr>
            </thead>
            <tbody>
              {data.map((t) => (
                <tr key={t.ticket_number} className="border-t border-slate-100 hover:bg-slate-50">
                  <td className="p-2 font-mono">
                    <Link className="text-indigo-700 underline" to={`/staff/tickets/${t.ticket_number}`}>
                      {t.ticket_number}
                    </Link>
                  </td>
                  <td className="p-2">
                    <Badge value={t.priority} />
                  </td>
                  <td className="p-2">
                    <Badge value={t.status} />
                  </td>
                  <td className="p-2 capitalize">{label(t.category)}</td>
                  <td className="p-2">
                    {t.customer_name} <span className="text-slate-400">{t.customer_email}</span>
                  </td>
                  <td className="p-2 font-mono">{t.order_number ?? '—'}</td>
                  <td className="p-2">{t.assigned_to_name ?? '—'}</td>
                  <td className="p-2 text-slate-500">{when(t.created_at)}</td>
                </tr>
              ))}
              {data.length === 0 && (
                <tr>
                  <td className="p-4 text-center text-slate-500" colSpan={8}>
                    No tickets match these filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

function Detail({ ticket, onChange }: { ticket: StaffTicketDetail; onChange: (t: StaffTicketDetail) => void }) {
  const [status, setStatus] = useState<TicketStatus>(ticket.status)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const closed = ticket.status === 'closed'

  async function save(body: { status?: TicketStatus; assign_to_me?: boolean }) {
    setBusy(true)
    setError(null)
    try {
      onChange(await api.updateTicket(ticket.ticket_number, body))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
      <Card title="Conversation">
        {ticket.transcript.length === 0 && <p className="text-sm text-slate-500">No chat linked to this ticket.</p>}
        <ol className="space-y-3">
          {ticket.transcript.map((m, i) => (
            <li key={i} className={`rounded-lg p-3 text-sm ${m.sender === 'user' ? 'bg-indigo-50' : 'bg-slate-50'}`}>
              <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span className="font-semibold uppercase">{m.sender === 'user' ? 'Customer' : 'Assistant'}</span>
                <span>{when(m.created_at)}</span>
                {m.intent && <span className="rounded bg-white px-1.5">intent: {label(m.intent)}</span>}
                {m.latency_ms !== null && <span>{m.latency_ms} ms</span>}
                {m.tools.map((t, j) => (
                  <span key={j} className={`rounded px-1.5 ${t.ok ? 'bg-emerald-100' : 'bg-rose-100'}`}>
                    {t.tool}
                    {t.ok ? '' : ` (${t.error_code})`}
                  </span>
                ))}
              </div>
              <p className="whitespace-pre-wrap break-words text-slate-800">{m.content}</p>
              {m.sources.length > 0 && (
                <p className="mt-1 text-xs text-slate-500">Sources: {m.sources.map((s) => s.title).join(', ')}</p>
              )}
            </li>
          ))}
        </ol>
      </Card>
      <div className="space-y-4">
        <Card title="Details">
          <dl className="grid grid-cols-[110px_1fr] gap-y-1 text-sm">
            <dt className="text-slate-500">Status</dt>
            <dd>
              <Badge value={ticket.status} />
            </dd>
            <dt className="text-slate-500">Priority</dt>
            <dd>
              <Badge value={ticket.priority} />
            </dd>
            <dt className="text-slate-500">Category</dt>
            <dd className="capitalize">{label(ticket.category)}</dd>
            <dt className="text-slate-500">Customer</dt>
            <dd>
              {ticket.customer_name}
              <br />
              <span className="text-slate-400">{ticket.customer_email}</span>
            </dd>
            <dt className="text-slate-500">Order</dt>
            <dd className="font-mono">{ticket.order_number ?? '—'}</dd>
            <dt className="text-slate-500">Assigned</dt>
            <dd>{ticket.assigned_to_name ?? '—'}</dd>
            <dt className="text-slate-500">Created</dt>
            <dd>{when(ticket.created_at)}</dd>
            <dt className="text-slate-500">Sync</dt>
            <dd>{label(ticket.sync_state)}</dd>
          </dl>
          <p className="mt-3 whitespace-pre-wrap rounded bg-slate-50 p-2 text-sm text-slate-700">{ticket.summary}</p>
        </Card>
        <Card title="Actions">
          {closed ? (
            <p className="text-sm text-slate-500">This ticket is closed.</p>
          ) : (
            <div className="space-y-3">
              <button type="button" className={`${secondaryButtonClass} w-full`} disabled={busy} onClick={() => void save({ assign_to_me: true })}>
                Assign to me
              </button>
              <label className="block text-sm">
                <span className="text-slate-600">Status</span>
                <select className={inputClass} value={status} onChange={(e) => setStatus(e.target.value as TicketStatus)}>
                  {TICKET_STATUSES.map((s) => (
                    <option key={s} value={s}>
                      {label(s)}
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className={`${buttonClass} w-full`} disabled={busy || status === ticket.status} onClick={() => void save({ status })}>
                Update status
              </button>
              <p className="text-xs text-slate-500">
                Refunds and order changes are decided here by staff. The assistant only checks eligibility.
              </p>
            </div>
          )}
          <ErrorBox message={error} />
        </Card>
      </div>
    </div>
  )
}

export function TicketDetailPage() {
  const { ticketNumber = '' } = useParams()
  const { data, error } = useLoad(() => api.staffTicket(ticketNumber), [ticketNumber])
  const [ticket, setTicket] = useState<StaffTicketDetail | null>(null)
  const current = ticket?.ticket_number === ticketNumber ? ticket : data

  return (
    <>
      <p className="mb-2 text-sm">
        <Link className="text-indigo-700 underline" to="/staff/tickets">
          ← Back to queue
        </Link>
      </p>
      <PageTitle>Ticket {ticketNumber}</PageTitle>
      <ErrorBox message={error} />
      {!current && !error && <Loading />}
      {current && <Detail key={current.updated_at + current.status} ticket={current} onChange={setTicket} />}
    </>
  )
}
