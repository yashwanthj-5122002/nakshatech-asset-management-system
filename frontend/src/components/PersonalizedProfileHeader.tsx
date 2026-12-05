import { useEffect, useState } from 'react'
import { Sunrise, Sun, Moon, RefreshCcw } from 'lucide-react'
import { DashboardHeader } from './DashboardHeader'
import type { AuthUser } from '../types'

interface PersonalizedProfileHeaderProps {
  profile: AuthUser | null
  onRefresh: () => void
}

const TIME_ZONE = 'Asia/Kolkata'

function getISTHour(date: Date): number {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: TIME_ZONE,
    hour: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date)

  return Number(parts.find(part => part.type === 'hour')?.value ?? '0')
}

export function PersonalizedProfileHeader({
  profile,
  onRefresh,
}: PersonalizedProfileHeaderProps) {
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const timer = window.setInterval(() => {
      setNow(new Date())
    }, 30000)

    return () => window.clearInterval(timer)
  }, [])

  const hour = getISTHour(now)

  const greeting =
    hour < 12
      ? 'Good morning'
      : hour < 17
        ? 'Good afternoon'
        : 'Good evening'

  const GreetingIcon =
    hour < 12 ? Sunrise : hour < 17 ? Sun : Moon

  const name = profile?.full_name?.trim()

  const title = name
    ? `${greeting}, ${name}!`
    : `${greeting}!`

  const date = now.toLocaleDateString('en-IN', {
    timeZone: TIME_ZONE,
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
  })

  const description = [
    profile?.department,
    profile?.selected_branch_name || profile?.branch,
    date,
  ].filter(Boolean).join(' | ')

  return (
    <DashboardHeader
      eyebrow="MY ACCOUNT"
      title={title}
      description={description}
      actions={
        <>
          <GreetingIcon
            size={32}
            color="#FFD166"
            aria-hidden="true"
          />

          <button
            className="secondary-button"
            onClick={onRefresh}
          >
            <RefreshCcw size={16} />
            Refresh
          </button>
        </>
      }
    />
  )
}