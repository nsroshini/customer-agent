import { NavLink, Outlet, useNavigate } from 'react-router'
import { useAuth } from '../auth/AuthContext'
import type { Role } from '../services/api'
import { ConnectivityBanner } from './ConnectivityBanner'

const LINKS: Record<Role, { to: string; text: string }[]> = {
  customer: [
    { to: '/chat', text: 'Chat' },
    { to: '/orders', text: 'Orders' },
    { to: '/tickets', text: 'My tickets' },
  ],
  support_agent: [{ to: '/staff/tickets', text: 'Ticket queue' }],
  admin: [
    { to: '/admin', text: 'Dashboard' },
    { to: '/staff/tickets', text: 'Ticket queue' },
    { to: '/admin/kb', text: 'Knowledge base' },
    { to: '/admin/sync', text: 'Sync queue' },
    { to: '/admin/audit', text: 'Audit log' },
  ],
}

export function Layout() {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  if (!user) return null

  return (
    <div className="flex min-h-screen flex-col bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-4 py-3">
          <span className="font-semibold text-indigo-700">Support Desk</span>
          <nav className="flex flex-1 flex-wrap gap-1" aria-label="Main">
            {LINKS[user.role_name].map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                end
                className={({ isActive }) =>
                  `rounded-md px-3 py-1.5 text-sm ${isActive ? 'bg-indigo-50 font-medium text-indigo-700' : 'text-slate-600 hover:bg-slate-100'}`
                }
              >
                {link.text}
              </NavLink>
            ))}
          </nav>
          <span className="text-sm text-slate-500">
            {user.full_name} · <span className="capitalize">{user.role_name.replace('_', ' ')}</span>
          </span>
          <button
            type="button"
            className="rounded-md px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-100"
            onClick={async () => {
              await logout()
              navigate('/login')
            }}
          >
            Log out
          </button>
        </div>
      </header>
      <ConnectivityBanner />
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6">
        <Outlet />
      </main>
    </div>
  )
}
