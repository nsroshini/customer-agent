import { useEffect, useState } from 'react'
import { api, ApiError, type Connectivity } from '../services/api'

const POLL_MS = 30_000

const isServerDown = (e: unknown) => e instanceof ApiError && (e.status === 0 || e.status >= 500)

type State ={ kind: 'ok'; data: Connectivity } | { kind: 'server_down' } | { kind: 'unknown' }

/** Shows when remote services (carrier, helpdesk) or our own server cannot be reached.
 *  The app keeps working offline: stored data is shown and tickets are queued. */
export function ConnectivityBanner() {
  const [state, setState] = useState<State>({ kind: 'unknown' })

  useEffect(() => {
    let active = true
    const check = () =>
      api
        .connectivity()
        .then((data) => active && setState({ kind: 'ok', data }))
        // Status 0 = the fetch itself failed; 5xx from the dev proxy = backend not running.
        .catch((e: unknown) => active && setState(isServerDown(e) ? { kind: 'server_down' } : { kind: 'unknown' }))
    check()
    const timer = setInterval(check, POLL_MS)
    return () => {
      active = false
      clearInterval(timer)
    }
  }, [])

  if (state.kind === 'server_down') {
    return (
      <div role="alert" className="bg-red-50 px-4 py-2 text-center text-sm text-red-800">
        Cannot reach the support server. Check your connection; we will keep trying.
      </div>
    )
  }
  if (state.kind !== 'ok' || state.data.online) return null
  const pending = state.data.pending_sync
  return (
    <div role="status" className="bg-amber-50 px-4 py-2 text-center text-sm text-amber-900">
      Working offline: live carrier tracking is unavailable, so order status comes from our stored records.
      {pending > 0 && ` ${pending} ticket${pending === 1 ? '' : 's'} saved here will be sent to the helpdesk when we reconnect.`}
    </div>
  )
}
