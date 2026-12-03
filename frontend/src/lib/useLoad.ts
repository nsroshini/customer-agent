import { useEffect, useState } from 'react'

/** Load data when `deps` change; `reload` re-runs the loader (e.g. after a mutation). */
export function useLoad<T>(loader: () => Promise<T>, deps: unknown[] = []) {
  const [result, setResult] = useState<{ data: T | null; error: string | null }>({ data: null, error: null })
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let active = true
    loader()
      .then((data) => active && setResult({ data, error: null }))
      .catch((e: Error) => active && setResult((r) => ({ data: r.data, error: e.message })))
    return () => {
      active = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick])
  return { ...result, reload: () => setTick((t) => t + 1) }
}
