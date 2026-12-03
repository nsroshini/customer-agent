import type { ReactNode } from 'react'
import { label } from '../lib/format'

const TONES: Record<string, string> = {
  // order / ticket / kb statuses and priorities
  delivered: 'bg-emerald-100 text-emerald-800',
  indexed: 'bg-emerald-100 text-emerald-800',
  resolved: 'bg-emerald-100 text-emerald-800',
  success: 'bg-emerald-100 text-emerald-800',
  shipped: 'bg-sky-100 text-sky-800',
  out_for_delivery: 'bg-sky-100 text-sky-800',
  in_progress: 'bg-sky-100 text-sky-800',
  processing: 'bg-amber-100 text-amber-800',
  pending: 'bg-amber-100 text-amber-800',
  waiting_on_customer: 'bg-amber-100 text-amber-800',
  medium: 'bg-amber-100 text-amber-800',
  high: 'bg-orange-100 text-orange-800',
  open: 'bg-violet-100 text-violet-800',
  urgent: 'bg-rose-100 text-rose-800',
  quarantined: 'bg-rose-100 text-rose-800',
  failed: 'bg-rose-100 text-rose-800',
  failure: 'bg-rose-100 text-rose-800',
  denied: 'bg-rose-100 text-rose-800',
  cancelled: 'bg-slate-200 text-slate-700',
  closed: 'bg-slate-200 text-slate-700',
}

export function Badge({ value }: { value: string }) {
  return (
    <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium capitalize ${TONES[value] ?? 'bg-slate-100 text-slate-700'}`}>
      {label(value)}
    </span>
  )
}

export function Card({ title, children, actions }: { title?: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      {(title || actions) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          {title && <h2 className="font-semibold text-slate-900">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  )
}

export function ErrorBox({ message }: { message: string | null }) {
  if (!message) return null
  return (
    <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">
      {message}
    </p>
  )
}

export function Loading({ text = 'Loading…' }: { text?: string }) {
  return (
    <p className="text-sm text-slate-500" role="status">
      {text}
    </p>
  )
}

export function PageTitle({ children }: { children: ReactNode }) {
  return <h1 className="mb-4 text-2xl font-semibold text-slate-900">{children}</h1>
}
