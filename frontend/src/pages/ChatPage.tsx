import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ErrorBox } from '../components/ui'
import { buttonClass, inputClass, label, when } from '../lib/format'
import { useLoad } from '../lib/useLoad'
import { api, type ChatResponse, type Source, type TicketBrief } from '../services/api'

interface Bubble {
  key: string
  sender: 'user' | 'assistant' | 'system'
  content: string
  sources: Source[]
  ticket?: TicketBrief | null
  escalated?: boolean
}

const SUGGESTIONS = [
  'Where is my order?',
  'Show my orders',
  'What is your return policy?',
  'I want a refund',
  'Talk to a human',
]

function Message({ bubble }: { bubble: Bubble }) {
  const mine = bubble.sender === 'user'
  return (
    <div className={`flex ${mine ? 'justify-end' : 'justify-start'}`}>
      <div
        className={`max-w-[80%] rounded-2xl px-4 py-2 text-sm shadow-sm ${mine ? 'bg-indigo-600 text-white' : 'border border-slate-200 bg-white text-slate-800'}`}
      >
        {/* Rendered as text (React escapes it); newlines are kept. */}
        <p className="whitespace-pre-wrap break-words">{bubble.content}</p>
        {bubble.sources.length > 0 && (
          <div className="mt-2 border-t border-slate-100 pt-2 text-xs text-slate-500">
            Sources:{' '}
            {bubble.sources.map((s, i) => (
              <span key={i} className="mr-2 inline-block rounded bg-slate-100 px-1.5 py-0.5" title={s.section}>
                [{i + 1}] {s.title}
              </span>
            ))}
          </div>
        )}
        {bubble.ticket && (
          <p className="mt-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-800">
            {bubble.escalated ? 'Escalated to a support agent · ' : ''}Ticket {bubble.ticket.ticket_number} ·{' '}
            {label(bubble.ticket.priority)} priority
          </p>
        )}
      </div>
    </div>
  )
}

export function ChatPage() {
  const conversations = useLoad(() => api.conversations())
  const [activeId, setActiveId] = useState<number | null>(null)
  const [bubbles, setBubbles] = useState<Bubble[]>([])
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [bubbles, sending])

  async function openConversation(id: number) {
    setError(null)
    setActiveId(id)
    try {
      const msgs = await api.messages(id)
      setBubbles(msgs.map((m) => ({ key: `m${m.id}`, sender: m.sender, content: m.content, sources: m.sources })))
    } catch (e) {
      setError((e as Error).message)
    }
  }

  function newConversation() {
    setActiveId(null)
    setBubbles([])
    setError(null)
  }

  async function send(message: string) {
    const trimmed = message.trim()
    if (!trimmed || sending) return
    setSending(true)
    setError(null)
    setText('')
    setBubbles((b) => [...b, { key: `u${Date.now()}`, sender: 'user', content: trimmed, sources: [] }])
    try {
      const res: ChatResponse = await api.chat(trimmed, activeId)
      setBubbles((b) => [
        ...b,
        {
          key: `a${Date.now()}`,
          sender: 'assistant',
          content: res.reply,
          sources: res.sources,
          ticket: res.ticket,
          escalated: res.escalated,
        },
      ])
      if (activeId === null) {
        setActiveId(res.conversation_id)
        conversations.reload()
      }
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSending(false)
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    void send(text)
  }

  return (
    <div className="grid gap-4 md:grid-cols-[240px_1fr]">
      <aside className="rounded-xl border border-slate-200 bg-white p-3">
        <button type="button" className={`${buttonClass} mb-3 w-full`} onClick={newConversation}>
          New conversation
        </button>
        <ErrorBox message={conversations.error} />
        <ul className="space-y-1" aria-label="Conversations">
          {conversations.data?.map((c) => (
            <li key={c.id}>
              <button
                type="button"
                onClick={() => void openConversation(c.id)}
                className={`w-full rounded-md px-2 py-1.5 text-left text-sm ${c.id === activeId ? 'bg-indigo-50 text-indigo-800' : 'text-slate-700 hover:bg-slate-100'}`}
              >
                <span className="block truncate">{c.title}</span>
                <span className="text-xs text-slate-400">{when(c.updated_at)}</span>
              </button>
            </li>
          ))}
          {conversations.data?.length === 0 && <li className="text-sm text-slate-400">No conversations yet</li>}
        </ul>
      </aside>

      <section className="flex h-[calc(100vh-10rem)] min-h-[420px] flex-col rounded-xl border border-slate-200 bg-slate-100/60">
        <div className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
          {bubbles.length === 0 && (
            <div className="mt-10 text-center text-sm text-slate-500">
              <p className="mb-3">Hi! Ask about your orders, returns, refunds or our policies.</p>
              <div className="flex flex-wrap justify-center gap-2">
                {SUGGESTIONS.map((s) => (
                  <button key={s} type="button" className="rounded-full border border-slate-300 bg-white px-3 py-1 hover:bg-slate-50" onClick={() => void send(s)}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}
          {bubbles.map((b) => (
            <Message key={b.key} bubble={b} />
          ))}
          {sending && <p className="text-sm text-slate-500">Assistant is typing…</p>}
          <div ref={bottom} />
        </div>
        <form onSubmit={onSubmit} className="flex gap-2 border-t border-slate-200 bg-white p-3">
          <label className="sr-only" htmlFor="chat-input">
            Message
          </label>
          <input
            id="chat-input"
            className={inputClass}
            placeholder="Type your message…"
            maxLength={2000}
            value={text}
            onChange={(e) => setText(e.target.value)}
            disabled={sending}
            autoComplete="off"
          />
          <button className={buttonClass} disabled={sending || !text.trim()}>
            Send
          </button>
        </form>
        <div className="px-3 pb-2">
          <ErrorBox message={error} />
          <p className="text-xs text-slate-400">
            Don't share card numbers, passwords or OTPs. Refunds are always approved by a person.
          </p>
        </div>
      </section>
    </div>
  )
}
