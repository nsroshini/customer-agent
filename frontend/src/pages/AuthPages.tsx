import { useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'
import { useAuth } from '../auth/AuthContext'
import { homeFor } from '../lib/format'
import { ErrorBox } from '../components/ui'
import { buttonClass, inputClass } from '../lib/format'
import { api } from '../services/api'

function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
      <section className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <p className="text-sm font-semibold text-indigo-700">Support Desk</p>
        <h1 className="mb-4 mt-1 text-xl font-semibold text-slate-900">{title}</h1>
        {children}
      </section>
    </main>
  )
}

export function LoginPage() {
  const { user, login } = useAuth()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (user) return <Navigate to={homeFor(user.role_name)} replace />

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const me = await login(email, password)
      navigate(homeFor(me.role_name), { replace: true })
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Shell title="Sign in">
      <form className="space-y-3" onSubmit={submit}>
        <label className="block text-sm">
          <span className="text-slate-700">Email</span>
          <input className={inputClass} type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label className="block text-sm">
          <span className="text-slate-700">Password</span>
          <input className={inputClass} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        <ErrorBox message={error} />
        <button className={`${buttonClass} w-full`} disabled={busy}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        New customer? <Link className="text-indigo-700 underline" to="/register">Create an account</Link>
      </p>
    </Shell>
  )
}

export function RegisterPage() {
  const { user, login } = useAuth()
  const navigate = useNavigate()
  const [form, setForm] = useState({ full_name: '', email: '', password: '' })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (user) return <Navigate to={homeFor(user.role_name)} replace />

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.register(form.email, form.password, form.full_name)
      await login(form.email, form.password)
      navigate('/chat', { replace: true })
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm({ ...form, [key]: e.target.value })

  return (
    <Shell title="Create an account">
      <form className="space-y-3" onSubmit={submit}>
        <label className="block text-sm">
          <span className="text-slate-700">Full name</span>
          <input className={inputClass} required maxLength={100} value={form.full_name} onChange={set('full_name')} />
        </label>
        <label className="block text-sm">
          <span className="text-slate-700">Email</span>
          <input className={inputClass} type="email" autoComplete="username" required value={form.email} onChange={set('email')} />
        </label>
        <label className="block text-sm">
          <span className="text-slate-700">Password (at least 12 characters)</span>
          <input className={inputClass} type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={form.password} onChange={set('password')} />
        </label>
        <ErrorBox message={error} />
        <button className={`${buttonClass} w-full`} disabled={busy}>
          {busy ? 'Creating…' : 'Create account'}
        </button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        Already registered? <Link className="text-indigo-700 underline" to="/login">Sign in</Link>
      </p>
    </Shell>
  )
}
