import type { ReactNode } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import { AuthProvider, useAuth } from './auth/AuthContext'
import { Layout } from './components/Layout'
import { homeFor } from './lib/format'
import { Loading } from './components/ui'
import { AuditPage, DashboardPage, KnowledgeBasePage, SyncPage } from './pages/AdminPages'
import { LoginPage, RegisterPage } from './pages/AuthPages'
import { ChatPage } from './pages/ChatPage'
import { MyTicketsPage, OrdersPage } from './pages/CustomerPages'
import { TicketDetailPage, TicketQueuePage } from './pages/StaffPages'
import type { Role } from './services/api'

/** Client-side guard for navigation only. The backend enforces every permission. */
function RequireRole({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return <Loading text="Restoring your session…" />
  if (!user) return <Navigate to="/login" replace />
  if (!roles.includes(user.role_name)) return <Navigate to={homeFor(user.role_name)} replace />
  return children
}

function Home() {
  const { user, loading } = useAuth()
  if (loading) return <Loading text="Restoring your session…" />
  return <Navigate to={user ? homeFor(user.role_name) : '/login'} replace />
}

const STAFF: Role[] = ['support_agent', 'admin']

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route
            element={
              <RequireRole roles={['customer', 'support_agent', 'admin']}>
                <Layout />
              </RequireRole>
            }
          >
            <Route path="/chat" element={<RequireRole roles={['customer']}><ChatPage /></RequireRole>} />
            <Route path="/orders" element={<RequireRole roles={['customer']}><OrdersPage /></RequireRole>} />
            <Route path="/tickets" element={<RequireRole roles={['customer']}><MyTicketsPage /></RequireRole>} />
            <Route path="/staff/tickets" element={<RequireRole roles={STAFF}><TicketQueuePage /></RequireRole>} />
            <Route path="/staff/tickets/:ticketNumber" element={<RequireRole roles={STAFF}><TicketDetailPage /></RequireRole>} />
            <Route path="/admin" element={<RequireRole roles={['admin']}><DashboardPage /></RequireRole>} />
            <Route path="/admin/kb" element={<RequireRole roles={['admin']}><KnowledgeBasePage /></RequireRole>} />
            <Route path="/admin/sync" element={<RequireRole roles={['admin']}><SyncPage /></RequireRole>} />
            <Route path="/admin/audit" element={<RequireRole roles={['admin']}><AuditPage /></RequireRole>} />
          </Route>
          <Route path="*" element={<Home />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  )
}
