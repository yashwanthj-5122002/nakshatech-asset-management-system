import { expect, test, type Page, type Route } from '@playwright/test'
import { indiaMonth, previousMonths } from '../src/features/admin_analytics/analyticsMath'

const API = 'http://127.0.0.1:38111'
const month = indiaMonth()
const previous = previousMonths(month, 2)[0]

interface Fixture { emails: Record<string, string>; password: string }
async function login(page: Page, fixture: Fixture) {
  await page.goto('/login')
  await page.locator('#login-email').fill(fixture.emails.admin)
  await page.locator('#login-password').fill(fixture.password)
  await page.locator('.final-login-submit').click()
  await expect(page).toHaveURL(/\/admin\/my-dashboard$/)
}

async function json(route: Route, value: unknown, status = 200) {
  if (route.request().method() !== 'GET') return route.continue()
  await route.fulfill({ status, json: value, headers: { 'access-control-allow-origin': '*' } })
}

/** Check geometry, not viewport assumptions: the app shell may change sidebar width. */
async function verifyDashboardAlignment(page: Page) {
  for (const width of [1920, 1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 1080 })
    const layout = await page.locator('.admin-my-dashboard-content').evaluate(root => {
      const rect = (element: Element) => {
        const box = element.getBoundingClientRect()
        return { x: box.x, y: box.y, width: box.width, height: box.height, right: box.right }
      }
      return {
        root: rect(root),
        cards: [...root.querySelectorAll('.admin-action-grid .support-action-card')].map(rect),
        kpis: [...root.querySelectorAll('.aa-kpi')].map(rect),
        panels: [...root.querySelectorAll('.aa-panel')].map(rect),
        trendScroll: rect(root.querySelector('.aa-trend-scroll')!),
      }
    })
    const sameRow = (items: typeof layout.cards) => {
      for (const item of items) {
        expect(Math.abs(item.y - items[0].y)).toBeLessThanOrEqual(2)
        expect(Math.abs(item.height - items[0].height)).toBeLessThanOrEqual(2)
      }
    }
    expect(layout.cards).toHaveLength(5)
    for (const item of [...layout.cards, ...layout.kpis, ...layout.panels, layout.trendScroll]) {
      expect(item.width).toBeGreaterThan(0)
      expect(item.x).toBeGreaterThanOrEqual(layout.root.x - 2)
      expect(item.right).toBeLessThanOrEqual(layout.root.right + 2)
    }
    if (layout.root.width >= 1250) {
      sameRow(layout.cards)
      sameRow(layout.panels.slice(0, 2))
      sameRow(layout.panels.slice(2))
      for (const card of layout.cards) expect(Math.abs(card.width - layout.cards[0].width)).toBeLessThanOrEqual(2)
    } else if (layout.root.width >= 800) {
      sameRow(layout.cards.slice(0, 2))
      sameRow(layout.cards.slice(2))
      expect(layout.cards[2].y).toBeGreaterThan(layout.cards[0].y)
    } else if (layout.root.width >= 540) {
      sameRow(layout.cards.slice(0, 2))
      sameRow(layout.cards.slice(2, 4))
      expect(Math.abs(layout.cards[4].width - layout.root.width)).toBeLessThanOrEqual(2)
    } else {
      for (const card of layout.cards) expect(Math.abs(card.width - layout.root.width)).toBeLessThanOrEqual(2)
    }
    if (layout.root.width >= 540) sameRow(layout.kpis)
  }
  await page.setViewportSize({ width: 1440, height: 900 })
}

test('Admin My Dashboard charts render real API contract, net corrections, pagination and month filter', async ({ page, request }) => {
  const response = await request.post(API + '/__test__/ticket-fixture')
  expect(response.ok()).toBeTruthy()
  const fixture: Fixture = await response.json()
  let secondExpensePage = false
  const expenseRows = [
    ...Array.from({ length: 101 }, (_, i) => ({ id: i + 1, kind: 'expense', amount: '10.00', category: 'Office Supplies' })),
    { id: 102, kind: 'expense_reversal', amount: '10.00', category: null },
  ]
  await page.route('**/api/petty-cash/summary', route => json(route, {
    total_allocated: '5000.50', total_expenses: '1000.00', available_balance: '4000.50', accounts: [], categories: [],
  }))
  await page.route('**/api/petty-cash/transactions?*', async route => {
    const params = new URL(route.request().url()).searchParams
    const selected = params.get('month')
    const pageNumber = Number(params.get('page') || '1')
    const pageSize = Number(params.get('page_size') || '10')
    const expenses = params.get('section') === 'expenses'
    const matches = !selected || selected === month
    const rows = !matches ? [] : expenses ? expenseRows : [{ id: 500, amount: '5000.50', kind: 'allocation' }]
    if (expenses && pageNumber === 2) secondExpensePage = true
    return json(route, {
      total: rows.length, page: pageNumber, page_size: pageSize, months: [month],
      period_total: matches ? (expenses ? '1000.00' : '5000.50') : '0.00',
      items: rows.slice((pageNumber - 1) * pageSize, pageNumber * pageSize),
    })
  })
  await page.route('**/api/petty-cash/requests?*', route => {
    const selected = new URL(route.request().url()).searchParams.get('month')
    const items = selected === month ? [
      { id: 1, status: 'pending_approval' }, { id: 2, status: 'partially_approved' },
      { id: 3, status: 'approved' }, { id: 4, status: 'released' },
    ] : []
    return json(route, { total: items.length, page: 1, page_size: 100, items })
  })
  await page.route('**/api/tickets', route => json(route, [
    { id: 1, requester_email: fixture.emails.admin, status: 'resolved', created_at: month + '-02T08:00:00Z' },
    { id: 2, requester_email: fixture.emails.admin, status: 'in_progress', created_at: month + '-03T08:00:00Z' },
    { id: 3, requester_email: 'other@example.invalid', status: 'closed', created_at: month + '-02T08:00:00Z' },
  ]))
  await login(page, fixture)
  const analytics = page.getByRole('region', { name: 'My dashboard analytics' })
  await expect(analytics).toBeVisible()
  await expect(analytics.locator('.aa-kpis')).toContainText('₹4,000.50')
  await expect(analytics.getByRole('region', { name: 'Funds received vs expenses' })).toContainText('₹5,000.50')
  const categories = analytics.getByRole('region', { name: 'Expense categories' })
  await expect(categories).toContainText('Office Supplies')
  await expect(categories).toContainText('₹1,010.00')
  await expect(categories).toContainText('₹1,000.00')
  await expect(categories).toContainText('₹10.00')
  expect(secondExpensePage).toBeTruthy()
  await expect(analytics.getByRole('region', { name: 'Petty cash request status' })).toContainText('4 funding requests')
  await expect(analytics.getByRole('region', { name: 'Support ticket status' }).locator('.aa-donut-center strong')).toHaveText('2')
  await expect(page.locator('.support-action-card h2')).toHaveText(['Raise a New Ticket', 'My Tickets', 'Record Petty Cash Expense', 'Request Petty Cash', 'My Petty Cash'])
  await verifyDashboardAlignment(page)
  await analytics.getByLabel('Reporting month').fill(previous)
  await expect(categories).toContainText('No original expense entries this month.')
  await expect(analytics.getByRole('region', { name: 'Petty cash request status' })).toContainText('No petty cash requests for this month.')
  await expect(analytics.getByRole('region', { name: 'Support ticket status' })).toContainText('No matching tickets returned for this month.')
  await expect(analytics.locator('.aa-kpis')).toContainText('₹4,000.50')
})

test('Analytics errors leave dashboard actions available and do not fabricate money', async ({ page, request }) => {
  const response = await request.post(API + '/__test__/ticket-fixture')
  expect(response.ok()).toBeTruthy()
  const fixture: Fixture = await response.json()
  await page.route('**/api/petty-cash/summary', route => json(route, { detail: 'Unavailable' }, 503))
  await login(page, fixture)
  await expect(page.getByRole('region', { name: 'Petty cash utilization' })).toContainText('Could not load these figures')
  await expect(page.locator('.aa-kpis')).toHaveCount(0)
  await expect(page.locator('.support-action-card h2')).toHaveCount(5)
})
