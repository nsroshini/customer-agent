import { useState } from 'react'
import { Badge, Card, ErrorBox, Loading, PageTitle } from '../components/ui'
import { inr, label, secondaryButtonClass, when } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { api, type Order, type TrackingResult } from '../services/api'

export function OrdersPage() {
  const { data, error } = useLoad(() => api.orders())
  const [open, setOpen] = useState<string | null>(null)

  return (
    <>
      <PageTitle>My orders</PageTitle>
      <ErrorBox message={error} />
      {!data && !error && <Loading />}
      {data?.length === 0 && <p className="text-sm text-slate-500">You have no orders yet.</p>}
      <div className="space-y-3">
        {data?.map((o) => (
          <Card key={o.order_number}>
            <button
              type="button"
              className="flex w-full flex-wrap items-center gap-3 text-left"
              aria-expanded={open === o.order_number}
              onClick={() => setOpen(open === o.order_number ? null : o.order_number)}
            >
              <span className="font-mono font-medium">{o.order_number}</span>
              <Badge value={o.status} />
              <span className="text-sm text-slate-500">Placed {when(o.placed_at)}</span>
              <span className="ml-auto font-medium">{inr(o.total_cents)}</span>
            </button>
            {open === o.order_number && (
              <div className="mt-3 border-t border-slate-100 pt-3 text-sm">
                <table className="w-full">
                  <tbody>
                    {o.items.map((i) => (
                      <tr key={i.sku}>
                        <td className="py-1">{i.product_name}</td>
                        <td className="py-1 text-slate-500">× {i.quantity}</td>
                        <td className="py-1 text-right">{inr(i.unit_price_cents * i.quantity)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-slate-600 sm:grid-cols-4">
                  <dt>Shipped</dt>
                  <dd>{when(o.shipped_at)}</dd>
                  <dt>Delivered</dt>
                  <dd>{when(o.delivered_at)}</dd>
                  <dt>Carrier</dt>
                  <dd>{o.carrier ?? '—'}</dd>
                  <dt>Tracking</dt>
                  <dd className="font-mono">{o.tracking_number ?? '—'}</dd>
                  <dt>Ship to</dt>
                  <dd>
                    {o.ship_city}, {o.ship_country}
                  </dd>
                </dl>
                <LiveStatus order={o} />
              </div>
            )}
          </Card>
        ))}
      </div>
    </>
  )
}

const NOT_LIVE_REASONS: Record<string, string> = {
  offline: 'the carrier service is offline',
  unavailable: 'the carrier did not respond',
  carrier_unknown: 'the carrier has no record of this parcel yet',
  carrier_behind_record: 'the carrier data is older than our record',
  not_with_carrier: 'this order has not been handed to the carrier yet',
  tracking_disabled: 'live tracking is turned off',
}

/** Stored status is always labelled as stored; "live" appears only right after a successful carrier check. */
function LiveStatus({ order }: { order: Order }) {
  const [result, setResult] = useState<TrackingResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const check = async () => {
    setBusy(true)
    setError(null)
    try {
      setResult(await api.tracking(order.order_number))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const saved = order.status_synced_at ? ` (last saved ${when(order.status_synced_at)})` : ''
  return (
    <div className="mt-3 rounded-lg bg-slate-50 p-3">
      {!result && (
        <p className="text-slate-600">
          Status above: <strong>stored record</strong>
          {saved}. It may be out of date.
        </p>
      )}
      {result?.live && (
        <p className="text-emerald-800">
          <span className="font-medium">Live from the carrier</span>, checked {when(result.delivery.as_of)}:{' '}
          <Badge value={result.delivery.status} /> {result.delivery.explanation}
        </p>
      )}
      {result && !result.live && (
        <p className="text-amber-900">
          Live status unavailable: {NOT_LIVE_REASONS[result.reason ?? ''] ?? 'unknown reason'}. Showing our stored record
          {result.delivery.as_of ? ` from ${when(result.delivery.as_of)}` : ''}: <Badge value={result.delivery.status} />
        </p>
      )}
      <ErrorBox message={error} />
      <button type="button" className={`${secondaryButtonClass} mt-2`} disabled={busy} onClick={check}>
        {busy ? 'Checking…' : 'Check live status'}
      </button>
    </div>
  )
}

export function MyTicketsPage() {
  const { data, error } = useLoad(() => api.myTickets())
  return (
    <>
      <PageTitle>My support tickets</PageTitle>
      <ErrorBox message={error} />
      {!data && !error && <Loading />}
      {data?.length === 0 && (
        <p className="text-sm text-slate-500">No tickets. You can ask the assistant to connect you with an agent.</p>
      )}
      <div className="space-y-3">
        {data?.map((t) => (
          <Card key={t.ticket_number}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-medium">{t.ticket_number}</span>
              <Badge value={t.status} />
              <Badge value={t.priority} />
              <span className="text-sm capitalize text-slate-600">{label(t.category)}</span>
              {t.order_number && <span className="font-mono text-sm text-slate-500">{t.order_number}</span>}
              <span className="ml-auto text-xs text-slate-400">Updated {when(t.updated_at)}</span>
            </div>
            <p className="mt-2 whitespace-pre-wrap text-sm text-slate-700">{t.summary}</p>
          </Card>
        ))}
      </div>
    </>
  )
}
