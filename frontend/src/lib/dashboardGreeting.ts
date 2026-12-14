/**
 * Centralised dynamic dashboard greeting.
 *
 * Every authenticated role's main dashboard builds its welcome heading from
 * this module so the time-of-day rules, the application time zone and the
 * missing-name fallback live in exactly one place. Rendering (font size,
 * weight, colour, uppercase, hero background, icon, animation, spacing and
 * responsiveness) stays with the existing shared DashboardHeader /
 * CommandCenterHero styles — this module only produces the heading string.
 */

/** Application time-zone convention (same as lib/date.ts and the profile header). */
export const DASHBOARD_GREETING_TIME_ZONE = 'Asia/Kolkata'

/** Used when the signed-in profile carries no usable employee name. */
export const DASHBOARD_GREETING_FALLBACK_NAME = 'Welcome'

export type GreetingPart = 'Good morning' | 'Good afternoon' | 'Good evening'

/** Profile values that must never be rendered as an employee name. */
const MISSING_NAME_TOKENS = new Set(['undefined', 'null', 'none', 'n/a', 'na', '-', '—', 'test'])

/** Keeps letters and name punctuation; drops digits, symbols and stray markup. */
const NAME_TOKEN_CLEANER = /[^\p{L}\p{M}'’-]/gu

const zoneClockFormatter = new Intl.DateTimeFormat('en-GB', {
  timeZone: DASHBOARD_GREETING_TIME_ZONE,
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})

type ZoneClock = {
  hour: number
  minute: number
  second: number
  millisecond: number
}

/**
 * Wall-clock time in the application time zone. Milliseconds are read straight
 * from the Date because they are identical in every time zone.
 */
export function readGreetingClock(date: Date = new Date()): ZoneClock {
  const parts = zoneClockFormatter.formatToParts(date)
  const read = (type: string) =>
    Number(parts.find(part => part.type === type)?.value ?? '0')

  return {
    hour: read('hour') % 24,
    minute: read('minute'),
    second: read('second'),
    millisecond: Number.isFinite(date.getMilliseconds()) ? date.getMilliseconds() : 0,
  }
}

/**
 * 00:00–11:59 → Good morning · 12:00–16:59 → Good afternoon · 17:00–23:59 → Good evening.
 */
export function greetingPartFor(date: Date = new Date()): GreetingPart {
  const { hour } = readGreetingClock(date)
  if (hour < 12) return 'Good morning'
  if (hour < 17) return 'Good afternoon'
  return 'Good evening'
}

/**
 * Milliseconds until the next greeting period begins, so a mounted dashboard
 * can re-render itself exactly at 12:00 / 17:00 / 00:00 without a refresh.
 */
export function msUntilNextGreetingPart(date: Date = new Date()): number {
  const { hour, minute, second, millisecond } = readGreetingClock(date)
  const nextBoundaryHour = hour < 12 ? 12 : hour < 17 ? 17 : 24
  const remaining =
    (nextBoundaryHour - hour) * 3_600_000 - minute * 60_000 - second * 1_000 - millisecond

  // Re-arm at least a second out (never spin) and never more than a full day out.
  return Math.min(Math.max(remaining, 1_000), 86_400_000)
}

/**
 * First name of the signed-in employee. Returns null for missing, empty,
 * placeholder or malformed values so "undefined" / "null" can never reach a
 * dashboard heading.
 */
export function resolveGreetingFirstName(fullName?: string | null): string | null {
  if (typeof fullName !== 'string') return null

  const cleaned = fullName.replace(/\s+/g, ' ').trim()
  if (!cleaned || MISSING_NAME_TOKENS.has(cleaned.toLowerCase())) return null

  const firstToken = cleaned.split(' ')[0]
  const first = firstToken.replace(NAME_TOKEN_CLEANER, '').trim()
  if (!first || !/\p{L}/u.test(first)) return null

  return first
}

/** `Good afternoon, Vinod` — falls back to `Good morning, Welcome`. */
export function buildDashboardGreeting(part: GreetingPart, fullName?: string | null): string {
  const name = resolveGreetingFirstName(fullName) ?? DASHBOARD_GREETING_FALLBACK_NAME
  return `${part}, ${name}`
}
