import { Activity, BarChart3, FileSpreadsheet, HardDrive, LifeBuoy, MapPinned, MonitorCheck, RefreshCcw, Settings, ShieldCheck, UserRound, Users } from 'lucide-react'
import { useEffect, useState } from 'react'
import { DroneIcon as Drone } from '../components/DroneIcon'
import { Link } from 'react-router-dom'
import { DashboardHeader } from '../components/DashboardHeader'
import { StatCard } from '../components/StatCard'
import { useDashboardGreeting } from '../hooks/useDashboardGreeting'
import { apiFetch } from '../lib/api'
import type { DashboardSummary } from '../types'
import { useAuth } from '../context/AuthContext'

export function AdminDashboard() {
  const { user } = useAuth()
  const greeting = useDashboardGreeting()
  const softwareTeam = user?.role === 'software_team'
  const [summary, setSummary] = useState<DashboardSummary | null>(null)

  function load() {
    // Admin no longer repeats department dashboards, so only the Software Team view needs the org summary.
    if (softwareTeam) void apiFetch<DashboardSummary>('/dashboard/summary').then(setSummary)
  }

  useEffect(() => {
    load()
  }, [softwareTeam])
  return (
    <>
      <DashboardHeader
        variant="ops"
        icon={ShieldCheck}
        eyebrow={softwareTeam ? "SOFTWARE TEAM · FULL TECHNICAL ACCESS" : "ADMIN · SYSTEM ADMINISTRATION"}
        title={greeting}
        description={softwareTeam
          ? "Maintain and support every IT, drone, management, reporting and backup module without changing department workflows."
          : "Admin-owned processes: onboard new joiners and verify employee Travel KM claims."}
        actions={softwareTeam ? <button className="secondary-button" type="button" onClick={load}><RefreshCcw size={17} /> Refresh</button> : undefined}
        summary={softwareTeam ? <>
          <StatCard icon={HardDrive} label="IT Assets" value={summary?.assets_total ?? '—'} note="Organization-wide register" />
          <StatCard icon={Drone} label="Drones" value={summary?.drones_total ?? '—'} tone="cyan" note="Aerial fleet master" />
          <StatCard icon={BarChart3} label="Open Work" value={summary?.pending_work ?? '—'} tone="orange" note="Active work records" />
          <StatCard icon={ShieldCheck} label="Access Level" value="Full" tone="green" note="Cross-department visibility" />
        </> : undefined}
        meta={<>
          <span className="nk-meta-chip"><ShieldCheck size={14} /> {softwareTeam ? 'Software team · full technical access' : 'Admin · system administration'}</span>
          {softwareTeam && <span className="nk-meta-chip"><Users size={14} /> Management · IT · Drone · Finance workspaces</span>}
        </>}
      />
      <section className="module-grid admin-modules">
        {!softwareTeam && <Link className="module-card" to="/onboarding"><UserRound /><h3>New Joiner Onboarding</h3><p>Create, track and complete onboarding requests for new employees.</p></Link>}
        {!softwareTeam && <Link className="module-card" to="/admin/travel-km"><MapPinned /><h3>Travel KM Verification</h3><p>Verify submitted Travel/KM claims and set the eligible KM before they go to HR.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/it"><HardDrive /><h3>IT Operations</h3><p>Inventory, dashboard, work, repair and replacement records.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/drone"><Drone /><h3>Drone Operations</h3><p>Drone fleet, projects, pilot allocation and live location.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/management"><Users /><h3>Management View</h3><p>Combined oversight and approval workflows.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/reports"><FileSpreadsheet /><h3>Excel Control</h3><p>Import or export NakshaTech monthly asset files.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/software-team/agents"><MonitorCheck /><h3>Agent Monitoring</h3><p>View live employee systems, endpoint status, users, applications and device details.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/tickets"><LifeBuoy /><h3>All Ticket Monitoring</h3><p>Monitor every department ticket and directly handle Software Team issues.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/software-team/security"><Activity /><h3>Users & Audit</h3><p>Review account creation, logins, branch selection, resets, and module activity.</p></Link>}
        {softwareTeam && <Link className="module-card" to="/future"><Settings /><h3>Future Modules</h3><p>Extend without changing the main architecture.</p></Link>}
      </section>
    </>
  )
}
