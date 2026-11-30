// Thin wrapper around fetch. Later phases add auth headers and error mapping here.

export interface ReadinessResponse {
  status: 'ok' | 'unavailable'
  database: 'ok' | 'error'
}

export async function getReadiness(signal?: AbortSignal): Promise<ReadinessResponse> {
  const response = await fetch('/api/health/ready', { signal })
  if (!response.ok && response.status !== 503) {
    throw new Error(`Unexpected status ${response.status}`)
  }
  return (await response.json()) as ReadinessResponse
}
