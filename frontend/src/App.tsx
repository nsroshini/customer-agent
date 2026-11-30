import { useEffect, useState } from 'react'
import { getReadiness, type ReadinessResponse } from './services/api'

type State =
  | { kind: 'loading' }
  | { kind: 'loaded'; data: ReadinessResponse }
  | { kind: 'unreachable' }

function App() {
  const [state, setState] = useState<State>({ kind: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    getReadiness(controller.signal)
      .then((data) => setState({ kind: 'loaded', data }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          console.error(error)
          setState({ kind: 'unreachable' })
        }
      })
    return () => controller.abort()
  }, [])

  const healthy = state.kind === 'loaded' && state.data.status === 'ok'
  const label =
    state.kind === 'loading'
      ? 'Checking backend…'
      : state.kind === 'unreachable'
        ? 'Backend unreachable'
        : healthy
          ? 'Backend and database OK'
          : 'Backend up, database unavailable'

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
      <section className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-xl font-semibold text-slate-900">Customer Support Agent</h1>
        <p className="mt-1 text-sm text-slate-500">Phase 1 foundation — system status</p>
        <div className="mt-5 flex items-center gap-3" role="status" aria-live="polite">
          <span
            aria-hidden="true"
            className={`h-3 w-3 rounded-full ${
              state.kind === 'loading' ? 'bg-amber-400' : healthy ? 'bg-emerald-500' : 'bg-rose-500'
            }`}
          />
          <span className="text-sm font-medium text-slate-700">{label}</span>
        </div>
      </section>
    </main>
  )
}

export default App
