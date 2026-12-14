import { useEffect, useState } from 'react'
import { useAuth } from '../context/AuthContext'
import {
  buildDashboardGreeting,
  greetingPartFor,
  msUntilNextGreetingPart,
  type GreetingPart,
} from '../lib/dashboardGreeting'

/**
 * Live, personalised welcome heading for a role's main dashboard.
 *
 * Reads the signed-in profile from the existing auth context (never a
 * hardcoded employee) and re-renders itself the moment the greeting period
 * changes in the application time zone, so no page refresh is needed.
 *
 *   const greeting = useDashboardGreeting()   // "Good afternoon, Vinod"
 *   <DashboardHeader title={greeting} … />
 */
export function useDashboardGreeting(): string {
  const { user } = useAuth()
  const [part, setPart] = useState<GreetingPart>(() => greetingPartFor())

  useEffect(() => {
    let timer: number | undefined

    function schedule() {
      window.clearTimeout(timer)
      timer = window.setTimeout(() => {
        setPart(greetingPartFor())
        schedule()
      }, msUntilNextGreetingPart())
    }

    // Re-check when the tab wakes up after sleep or a locked screen.
    function handleVisibility() {
      if (document.visibilityState !== 'visible') return
      setPart(greetingPartFor())
      schedule()
    }

    schedule()
    document.addEventListener('visibilitychange', handleVisibility)
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', handleVisibility)
    }
  }, [])

  return buildDashboardGreeting(part, user?.full_name)
}
