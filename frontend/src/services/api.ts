// Typed API client. All requests go through `request`, which adds the bearer token and maps
// errors to ApiError with a safe message. The token lives in sessionStorage: it is cleared when
// the tab closes. (Any JS-readable storage is exposed to XSS; React escapes all rendered text
// and the app never uses dangerouslySetInnerHTML.)

const TOKEN_KEY = 'csa_token'

export const tokenStore = {
  get: (): string | null => sessionStorage.getItem(TOKEN_KEY),
  set: (token: string) => sessionStorage.setItem(TOKEN_KEY, token),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
}

export class ApiError extends Error {
  readonly status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

let onUnauthorized: (() => void) | null = null
export function setUnauthorizedHandler(handler: (() => void) | null) {
  onUnauthorized = handler
}

function detailMessage(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return 'Some fields are missing or invalid.'
  if (status >= 500) return 'The server had a problem. Please try again.'
  return `Request failed (${status})`
}

async function request<T>(
  path: string,
  options: { method?: string; json?: unknown; form?: FormData; signal?: AbortSignal } = {},
): Promise<T> {
  const headers: Record<string, string> = {}
  const token = tokenStore.get()
  if (token) headers.Authorization = `Bearer ${token}`
  let body: BodyInit | undefined
  if (options.json !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(options.json)
  } else if (options.form) {
    body = options.form
  }
  let response: Response
  try {
    response = await fetch(path, { method: options.method ?? 'GET', headers, body, signal: options.signal })
  } catch (error) {
    if ((error as Error).name === 'AbortError') throw error
    throw new ApiError(0, 'Cannot reach the server. Is the backend running?')
  }
  if (response.status === 401 && token) onUnauthorized?.()
  if (response.status === 204) return undefined as T
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) throw new ApiError(response.status, detailMessage(data, response.status))
  return data as T
}

// ---------- types (mirror the FastAPI response models) ----------

export type Role = 'customer' | 'support_agent' | 'admin'

export interface User {
  id: number
  email: string
  full_name: string
  role_name: Role
  created_at: string
}

export interface ReadinessResponse {
  status: 'ok' | 'unavailable'
  database: 'ok' | 'error'
}

export interface LLMHealth {
  available: boolean
  model: string
  model_installed: boolean
  model_loaded: boolean
  gpu_fraction: number | null
}

export interface OrderItem {
  sku: string
  product_name: string
  quantity: number
  unit_price_cents: number
}

export interface Order {
  order_number: string
  status: string
  placed_at: string
  shipped_at: string | null
  delivered_at: string | null
  carrier: string | null
  tracking_number: string | null
  total_cents: number
  ship_city: string
  ship_country: string
  status_source: 'local' | 'remote'
  status_synced_at: string | null
  items: OrderItem[]
}

export interface Source {
  title: string
  source: string
  section: string
  score: number
}

export interface TicketBrief {
  ticket_number: string
  category: string
  priority: string
  status: string
  created: boolean
}

export interface ChatResponse {
  conversation_id: number
  reply: string
  intent: string
  confidence: number
  intent_source: string
  risk_level: string
  escalated: boolean
  sources: Source[]
  tools: string[]
  ticket: TicketBrief | null
  latency_ms: number
}

export interface Conversation {
  id: number
  title: string
  status: string
  created_at: string
  updated_at: string
}

export interface ChatMessage {
  id: number
  sender: 'user' | 'assistant' | 'system'
  content: string
  sources: Source[]
  created_at: string
}

export type TicketStatus = 'open' | 'in_progress' | 'waiting_on_customer' | 'resolved' | 'closed'
export const TICKET_STATUSES: TicketStatus[] = [
  'open',
  'in_progress',
  'waiting_on_customer',
  'resolved',
  'closed',
]

export interface Ticket {
  ticket_number: string
  category: string
  priority: 'low' | 'medium' | 'high' | 'urgent'
  status: TicketStatus
  summary: string
  order_number: string | null
  created_at: string
  updated_at: string
}

export interface StaffTicket extends Ticket {
  customer_name: string
  customer_email: string
  conversation_id: number | null
  assigned_to_name: string | null
  sync_state: string
}

export interface TranscriptMessage {
  sender: 'user' | 'assistant' | 'system'
  content: string
  intent: string | null
  tools: { tool: string; ok: boolean; error_code: string | null }[]
  sources: Source[]
  latency_ms: number | null
  created_at: string
}

export interface StaffTicketDetail extends StaffTicket {
  transcript: TranscriptMessage[]
}

export interface DashboardStats {
  window_days: number
  users_by_role: Record<string, number>
  orders: number
  conversations: number
  chat_turns: number
  intents: Record<string, number>
  intent_sources: Record<string, number>
  latency_ms_median: number | null
  latency_ms_p90: number | null
  tickets_by_status: Record<string, number>
  tickets_by_priority: Record<string, number>
  open_urgent_tickets: number
  escalations: number
  security_events: Record<string, number>
  kb_documents: Record<string, number>
}

export interface KBDocument {
  id: number
  filename: string
  title: string
  category: string
  status: 'pending' | 'indexed' | 'quarantined' | 'failed'
  chunk_count: number
  created_at: string
}

export interface UploadResult {
  filename: string
  status: string
  chunks: number
  reasons: string[]
}

export interface AuditLog {
  id: number
  created_at: string
  actor_user_id: number | null
  action: string
  resource_type: string | null
  resource_id: string | null
  outcome: string
  details_json: Record<string, unknown> | null
}

export interface ChainVerification {
  ok: boolean
  checked: number
  unsealed: number
  head_seq: number | null
  head_hash: string | null
  problems: Record<string, unknown>[]
}

export interface Connectivity {
  online: boolean
  last_change: string | null
  pending_sync: number
}

export interface DeliveryInfo {
  status: string
  label: string
  explanation: string
  estimated_delivery_from: string | null
  estimated_delivery_to: string | null
  is_delayed: boolean
  next_step: string | null
  data_source: 'live' | 'local_record'
  as_of: string | null
}

/** `live` is true only if the carrier answered during this request. */
export interface TrackingResult {
  live: boolean
  reason: string | null
  changed: boolean
  delivery: DeliveryInfo
  order: Order
}

export type SyncStatus = 'pending' | 'in_progress' | 'done' | 'failed' | 'conflict'

export interface SyncItem {
  id: number
  operation: string
  idempotency_key: string
  status: SyncStatus
  attempts: number
  next_attempt_at: string
  last_error: string | null
  created_at: string
  updated_at: string
}

export interface SyncOverview {
  counts: Record<SyncStatus, number>
  items: SyncItem[]
}

export interface SyncRunReport {
  online: boolean
  recovered: number
  sent: number
  retry_later: number
  failed: number
  conflicts: number
}

// ---------- endpoints ----------

export const api = {
  readiness: async (signal?: AbortSignal): Promise<ReadinessResponse> => {
    // 503 still carries a useful body.
    const response = await fetch('/api/health/ready', { signal })
    if (!response.ok && response.status !== 503) throw new ApiError(response.status, 'Unexpected status')
    return (await response.json()) as ReadinessResponse
  },
  llmHealth: () => request<LLMHealth>('/api/health/llm'),

  login: (email: string, password: string) =>
    request<{ access_token: string; expires_at: string }>('/api/auth/login', {
      method: 'POST',
      json: { email, password },
    }),
  register: (email: string, password: string, full_name: string) =>
    request<User>('/api/auth/register', { method: 'POST', json: { email, password, full_name } }),
  logout: () => request<void>('/api/auth/logout', { method: 'POST' }),
  me: (signal?: AbortSignal) => request<User>('/api/auth/me', { signal }),

  orders: () => request<Order[]>('/api/orders'),

  chat: (message: string, conversationId: number | null) =>
    request<ChatResponse>('/api/chat', {
      method: 'POST',
      json: { message, conversation_id: conversationId },
    }),
  conversations: () => request<Conversation[]>('/api/conversations'),
  messages: (id: number) => request<ChatMessage[]>(`/api/conversations/${id}/messages`),

  myTickets: () => request<Ticket[]>('/api/tickets'),
  staffTickets: (params: { status?: string; priority?: string; open_only?: boolean }) => {
    const q = new URLSearchParams()
    if (params.status) q.set('status', params.status)
    if (params.priority) q.set('priority', params.priority)
    if (params.open_only) q.set('open_only', 'true')
    return request<StaffTicket[]>(`/api/staff/tickets?${q.toString()}`)
  },
  staffTicket: (number: string) =>
    request<StaffTicketDetail>(`/api/staff/tickets/${encodeURIComponent(number)}`),
  updateTicket: (number: string, body: { status?: TicketStatus; assign_to_me?: boolean }) =>
    request<StaffTicketDetail>(`/api/staff/tickets/${encodeURIComponent(number)}`, {
      method: 'PATCH',
      json: body,
    }),

  stats: () => request<DashboardStats>('/api/admin/stats'),
  kbDocuments: () => request<KBDocument[]>('/api/admin/kb/documents'),
  uploadKb: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<UploadResult>('/api/admin/kb/documents', { method: 'POST', form })
  },
  deleteKb: (id: number) => request<void>(`/api/admin/kb/documents/${id}`, { method: 'DELETE' }),
  auditLogs: (action?: string) =>
    request<AuditLog[]>(`/api/admin/audit-logs?limit=100${action ? `&action=${encodeURIComponent(action)}` : ''}`),

  verifyAudit: (anchorSeq?: number, anchorHash?: string) => {
    const q = new URLSearchParams()
    if (anchorSeq) q.set('anchor_seq', String(anchorSeq))
    if (anchorHash) q.set('anchor_hash', anchorHash)
    return request<ChainVerification>(`/api/admin/audit-logs/verify?${q.toString()}`)
  },
  connectivity: () => request<Connectivity>('/api/connectivity'),
  tracking: (orderNumber: string) =>
    request<TrackingResult>(`/api/orders/${encodeURIComponent(orderNumber)}/tracking`),
  syncOverview: () => request<SyncOverview>('/api/admin/sync'),
  syncRun: () => request<SyncRunReport>('/api/admin/sync/run', { method: 'POST' }),
  syncRetry: (id: number) => request<SyncItem>(`/api/admin/sync/${id}/retry`, { method: 'POST' }),
}
