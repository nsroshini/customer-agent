import { useState } from 'react'
import { Badge, Card, ErrorBox, Loading, PageTitle } from '../components/ui'
import { inr, label, when } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { api } from '../services/api'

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
                  <dt>Status data</dt>
                  <dd>{o.status_source === 'remote' ? `live (${when(o.status_synced_at)})` : 'stored record'}</dd>
                </dl>
              </div>
            )}
          </Card>
        ))}
      </div>
    </>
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
