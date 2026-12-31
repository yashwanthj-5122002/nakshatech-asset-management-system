import { Building2, FilePlus2, LifeBuoy, MessageSquarePlus, PlusCircle, Wallet } from 'lucide-react'
import { Link } from 'react-router-dom'
import { DashboardHeader } from '../components/DashboardHeader'
import { useAuth } from '../context/AuthContext'
import { useDashboardGreeting } from '../hooks/useDashboardGreeting'
import { AdminAnalytics } from '../features/admin_analytics/AdminAnalytics'
import '../features/finance/finance-expenses.css'

/** Admin's personal landing page. Ticket cards open the shared pages used by Employee Support. */
export function AdminMyDashboard() {
  const { user } = useAuth()
  const greeting = useDashboardGreeting()
  const branch = user?.selected_branch_name || user?.branch || 'Head Office'

  return (
    <>
      <DashboardHeader
        eyebrow="ADMIN · MY DASHBOARD"
        title={greeting}
        description="Raise support tickets, track department responses and manage your petty cash."
        meta={<>
          <span className="nk-meta-chip"><LifeBuoy size={14} /> Support tickets</span>
          <span className="nk-meta-chip"><Building2 size={14} /> Branch: {branch}</span>
        </>}
      />
      <div className="admin-my-dashboard-content">
        <section className="support-action-grid admin-action-grid" aria-label="Admin dashboard actions">
          <Link className="support-action-card primary" to="/support/new"><MessageSquarePlus /><div><span>IT / DEPARTMENT SUPPORT</span><h2>Raise a New Ticket</h2><p>Select the responsible department, explain the problem, and track the response.</p></div></Link>
          <Link className="support-action-card" to="/tickets"><LifeBuoy /><div><span>TRACK SUPPORT</span><h2>My Tickets</h2><p>Read department replies, provide updates, and confirm whether an issue is resolved.</p></div></Link>
          <Link className="support-action-card finance-support-card" to="/admin/petty-cash/new"><FilePlus2 /><div><span>PETTY CASH</span><h2>Record Petty Cash Expense</h2><p>Record an office expense with its bill against the funds Finance has allocated to you.</p></div></Link>
          <Link className="support-action-card finance-support-card" to="/admin/petty-cash?request=1"><PlusCircle /><div><span>PETTY CASH</span><h2>Request Petty Cash</h2><p>Request funds from Finance. Both Vinod Kumar CS and Chethan Kumar KG approve before release.</p></div></Link>
          <Link className="support-action-card finance-support-card" to="/admin/petty-cash"><Wallet /><div><span>TRACK PETTY CASH</span><h2>My Petty Cash</h2><p>See funds received, recorded expenses, supporting bills and your available balance.</p></div></Link>
        </section>
        <AdminAnalytics key={user?.id ?? 'admin'} email={user?.email ?? ''} />
      </div>
    </>
  )
}
