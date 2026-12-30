import { expect, test, type APIRequestContext, type Browser, type Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'

const API = 'http://127.0.0.1:38111'

interface Fixture {
  password: string
  emails: Record<string, string>
  managementToken: string
  managementSecondaryToken: string
}

async function signIn(browser: Browser, fixture: Fixture, role: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage()
  await page.goto('/login')
  await page.locator('#login-email').fill(fixture.emails[role])
  await page.locator('#login-password').fill(fixture.password)
  await page.locator('.final-login-submit').click()
  await expect(page.locator('.sidebar')).toBeVisible()
  return page
}

/** Management signs in with an emailed code, so its pages start from an issued session. */
async function managementPage(browser: Browser, request: APIRequestContext, token: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage()
  await page.goto('/login')
  const profile = await request.get(`${API}/api/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
  await page.evaluate(([value, user]) => {
    sessionStorage.setItem('asset_token', value)
    sessionStorage.setItem('asset_user', user)
  }, [token, await profile.text()] as [string, string])
  await page.goto('/management/approvals')
  await expect(page.locator('.sidebar')).toBeVisible()
  const popup = page.getByRole('dialog', {
    name: /^Petty cash request .*approval/i
  })
  await expect(popup).toBeVisible({ timeout: 30000 })
  await popup.getByRole('button', { name: 'View Details' }).click()
  await expect(page).toHaveURL(/section=petty-cash/)
  return page
}

async function tokenOf(page: Page): Promise<string> {
  return (await page.evaluate(() => localStorage.getItem('asset_token') ?? sessionStorage.getItem('asset_token'))) ?? ''
}

function figure(page: Page, label: string) {
  return page.locator('.stat-card', { hasText: label }).locator('strong')
}

const today = () => new Date().toISOString().slice(0, 10)

/** A full request -> both approvals -> release cycle through the API (used for test setup speed). */
async function fundViaApi(request: APIRequestContext, fixture: Fixture, tokens: Record<string, string>, amount: string,
  options: { mode?: string; reference?: string | null } = {}) {
  const recipients = await (await request.get(`${API}/api/petty-cash/recipients`, {
    headers: { Authorization: `Bearer ${tokens.admin}` },
  })).json() as Array<{ id: number; email: string; branches: Array<{ id: number }> }>
  const mine = recipients.find(item => item.email === fixture.emails.admin)
  const created = await (await request.post(`${API}/api/petty-cash/requests`, {
    headers: { Authorization: `Bearer ${tokens.admin}` },
    multipart: {
      submission_key: randomUUID(), recipient_id: String(mine?.id), branch_id: String(mine?.branches[0].id),
      amount, purpose: 'Office float', remarks: '', request_date: today(),
    },
  })).json() as { id: number }
  for (const token of [tokens.vinod, tokens.chethan]) {
    await request.post(`${API}/api/petty-cash/requests/${created.id}/decision`, {
      headers: { Authorization: `Bearer ${token}` }, data: { action: 'approve', remarks: null },
    })
  }
  return (await request.post(`${API}/api/petty-cash/requests/${created.id}/release`, {
    headers: { Authorization: `Bearer ${tokens.finance}` },
    data: {
      release_key: randomUUID(), amount, payment_mode: options.mode ?? 'cash', payment_date: today(),
      reference: options.reference ?? null, remarks: null,
    },
  })).json()
}

test('Admin requests, both managers approve, Finance releases; balances, bills and corrections stay exact', async ({ browser, request }) => {
  test.setTimeout(180_000)
  const fixture: Fixture = await (await request.post(`${API}/__test__/ticket-fixture`)).json()
  const admin = await signIn(browser, fixture, 'admin')

  // Dismiss informational petty cash notifications during ledger testing.
  await admin.addLocatorHandler(
    admin.getByRole('dialog', {
      name: /^Petty cash (request|funds released)/i
    }),
    async notice => {
      const close = notice.getByRole('button', {
        name: 'Close notification'
      })

      try {
        await close.click({
          force: true,
          timeout: 1500
        })
      } catch (error) {
        if (await notice.isVisible()) {
          throw error
        }
      }
    }
  )
  await admin.locator('.support-action-card', { hasText: 'Record Petty Cash Expense' }).click()
  await expect(admin.getByText('Finance has not allocated any petty cash to you yet')).toBeVisible()

  // Finance: Expense Claims stays the default tab.
  const finance = await signIn(browser, fixture, 'finance')
  await expect(finance.locator('.sidebar a', { hasText: 'Petty Cash' })).toHaveCount(0)
  await finance.goto('/finance/claims')
  await expect(finance.getByRole('tab', { name: 'Expense Claims' })).toHaveAttribute('aria-selected', 'true')
  await expect(finance.getByText('ADVANCE SETTLEMENT QUEUE')).toBeVisible()
  await finance.getByRole('tab', { name: 'Petty Cash Management' }).click()
  await expect(finance.getByText('ADVANCE SETTLEMENT QUEUE')).toHaveCount(0)

  // Admin raises a petty cash request. Nothing is credited yet.
  const reference = `UTR-${Date.now()}`
  await admin.goto('/admin/my-dashboard')
  await admin.locator('.support-action-card', { hasText: 'Request Petty Cash' }).click()
  const ask = admin.getByRole('dialog', { name: 'Request Petty Cash' })
  // The current Admin is preselected; do not accidentally fund a seeded Admin.
  await expect(ask.getByLabel('Recipient Admin').locator('option:checked')).toContainText(fixture.emails.admin)
  await ask.getByLabel('Amount').fill('5000.50')
  await ask.getByLabel('Purpose').fill('Monthly office float')
  await ask.getByLabel('Remarks').fill('Monthly office float')
  await ask.getByRole('button', { name: 'Submit Request' }).click()
  await expect(ask).toHaveCount(0)
  await expect(admin.locator('.success-message')).toContainText('submitted for approval')
  await expect(admin.locator('.petty-cash-approval-line').first()).toContainText('Vinod Kumar CS')
  await expect(admin.locator('.petty-cash-approval-line').first()).toContainText('Pending')
  await expect(figure(admin, 'Available Balance')).toHaveText('₹0.00')

  // Finance sees the request immediately but cannot release before both approvals.
  await finance.reload()
  await expect(finance.locator('.finance-table').getByText('Pending Approval', { exact: true })).toBeVisible()
  await expect(finance.getByRole('button', { name: 'Release Funds' })).toHaveCount(0)

  // Vinod approves first in the Management approval area.
  const vinod = await managementPage(browser, request, fixture.managementToken)
  await expect(vinod.getByText('Petty Cash Fund Requests')).toBeVisible()
  const vinodCard = vinod.locator('.management-approval-card', { hasText: 'Monthly office float' })
  await expect(vinodCard).toBeVisible()
  await vinodCard.getByLabel('Your Remarks').fill('Approved for the office')
  await vinodCard.getByRole('button', { name: 'Approve Request' }).click()
  await expect(vinodCard.getByText('Partially Approved')).toBeVisible()

  // Still not releasable after one approval.
  await finance.reload()
  await expect(finance.locator('.finance-table').getByText('Partially Approved', { exact: true })).toBeVisible()
  await expect(finance.getByRole('button', { name: 'Release Funds' })).toHaveCount(0)

  // Chethan approves second.
  const chethan = await managementPage(browser, request, fixture.managementSecondaryToken)
  const chethanCard = chethan.locator('.management-approval-card', { hasText: 'Monthly office float' })
  await expect(chethanCard.getByText('Partially Approved')).toBeVisible()
  await chethanCard.getByRole('button', { name: 'Approve Request' }).click()
  await expect(chethanCard.getByText('Fully Approved')).toBeVisible()

  // Finance releases the approved funds.
  await finance.reload()
  await expect(finance.locator('.finance-table').getByText('Fully Approved', { exact: true })).toBeVisible()
  const financePopup = finance.getByRole('dialog', {
    name: /^Petty cash request .*fully approved/i
  })
  await expect(financePopup).toBeVisible({ timeout: 30000 })
  await financePopup.getByRole('button', { name: 'View Details' }).click()
  await expect(finance).toHaveURL(/tab=petty-cash/)
  await finance.getByRole('button', { name: 'Release Funds' }).click()
  const release = finance.getByRole('dialog', { name: /^Release Funds/ })
  await release.getByLabel('Payment Mode').selectOption('upi')
  await release.getByLabel('Transaction Reference').fill(reference)
  await release.getByLabel('Remarks').fill('Monthly office float')
  await release.getByRole('button', { name: 'Release Funds' }).click()
  await expect(release).toHaveCount(0)
  await expect(figure(finance, 'Total Funds Allocated')).toHaveText('₹5,000.50')
  await expect(finance.locator('.finance-table').getByText('Released', { exact: true })).toBeVisible()

  // Admin: overspending is refused, then a valid expense reduces the balance.
  await admin.goto('/admin/petty-cash/new')
  await expect(admin.locator('.finance-total-strip strong')).toHaveText('₹5,000.50')
  await admin.getByLabel('Expense Title').fill('Printer paper')
  await admin.getByLabel('Expense Category').selectOption('office_supplies')
  await admin.getByLabel('Amount').fill('5000.51')
  await admin.getByLabel('Description').fill('Two boxes for the front office')
  await admin.getByLabel('Bill or receipt').setInputFiles({ name: 'paper.pdf', mimeType: 'application/pdf', buffer: Buffer.from(`%PDF-1.4 ${reference}`) })
  await admin.getByRole('button', { name: 'Record Expense' }).click()
  await expect(admin.getByRole('alert')).toContainText('Insufficient petty cash')
  await admin.getByLabel('Amount').fill('1250.25')
  await admin.getByRole('button', { name: 'Record Expense' }).click()
  await expect(admin).toHaveURL(/\/admin\/petty-cash$/)
  await expect(admin.locator('.sidebar nav a.active')).toHaveText('My Petty Cash')
  await expect(figure(admin, 'Total Funds Received')).toHaveText('₹5,000.50')
  await expect(figure(admin, 'Total Expenses')).toHaveText('₹1,250.25')
  await expect(figure(admin, 'Available Balance')).toHaveText('₹3,750.25')
  await expect(admin.locator('.finance-table')).toHaveCount(1)  // the requests register
  await admin.getByRole('button', { name: 'Fund Allocation History' }).click()
  const received = admin.getByRole('dialog', { name: 'Fund Allocation History' })
  await expect(received).toContainText(reference)
  await expect(received.getByLabel('Allocation Month')).toHaveValue('')
  await expect(received.getByRole('button', { name: 'Reverse entry' })).toHaveCount(0)
  await expect(admin.getByRole('button', { name: 'Allocate Funds' })).toHaveCount(0)
  await received.getByRole('button', { name: 'Close' }).click()

  // Finance sees the expense and opens its bill straight away.
  await finance.getByRole('button', { name: 'Refresh' }).click()
  await expect(figure(finance, 'Available Balance')).toHaveText('₹3,750.25')
  await expect(finance.locator('.finance-table')).toHaveCount(1)  // the requests register
  await finance.getByRole('button', { name: 'Petty Cash Expense Register' }).click()
  const register = finance.getByRole('dialog', { name: 'Petty Cash Expense Register' })
  await expect(register).toContainText('Printer paper')
  await expect(register.locator('th')).toHaveText(['Entry', 'Date', 'Admin / Branch', 'Expense', 'Bills', 'Amount', 'Balance After', 'Status'])
  const month = register.getByLabel('Expense Month')
  const total = register.locator('.petty-cash-period-total strong')
  await expect(month.locator('option:checked')).toHaveText('All Months')
  await expect(total).toHaveText('₹1,250.25')
  await register.getByLabel('Expense Date').fill('2026-01-15')
  await expect(month).toHaveValue('2026-01')
  await expect(register).toContainText('Nothing matches')
  await expect(total).toHaveText('₹0.00')
  await register.getByRole('button', { name: 'Clear Filters' }).click()
  await expect(month).toHaveValue('')
  await month.selectOption({ index: 1 })
  await expect(register).toContainText('Printer paper')
  await register.getByLabel('Search Petty Cash Expense Register').fill('no such expense')
  await expect(register).toContainText('Nothing matches')
  await register.getByRole('button', { name: 'Clear Filters' }).click()
  await expect(register).toContainText('Printer paper')
  await expect(register.getByRole('button', { name: 'Reverse entry' })).toHaveCount(0)
  const [bill] = await Promise.all([
    finance.waitForResponse(response => /\/petty-cash\/bills\/\d+\/content$/.test(response.url())),
    register.getByRole('button', { name: 'View Bill' }).click(),
  ])
  expect(bill.status()).toBe(200)
  await finance.bringToFront()
  await register.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(register).toHaveCount(0)

  // Replenishment through the same approval workflow, then a correction that keeps the original entry.
  await fundViaApi(request, fixture, {
    admin: await tokenOf(admin), finance: await tokenOf(finance),
    vinod: fixture.managementToken, chethan: fixture.managementSecondaryToken,
  }, '1000')
  await finance.reload()
  await expect(figure(finance, 'Available Balance')).toHaveText('₹4,750.25')
  await admin.reload()
  await admin.getByRole('button', { name: 'Petty Cash Expense Register' }).click()
  const expenses = admin.getByRole('dialog', { name: 'Petty Cash Expense Register' })
  await expenses.getByLabel('Expense Date').fill('2026-01-15')
  await expect(expenses).toContainText('Nothing matches')
  await expenses.getByRole('button', { name: 'Clear Filters' }).click()
  const [ownBill] = await Promise.all([
    admin.waitForResponse(response => /\/petty-cash\/bills\/\d+\/content$/.test(response.url())),
    expenses.getByRole('button', { name: 'View Bill' }).click(),
  ])
  expect(ownBill.status()).toBe(200)
  await admin.bringToFront()
  await expenses.getByRole('button', { name: 'Reverse entry' }).click()
  const correction = admin.getByRole('dialog', { name: /^Reverse PC-EXP/ })
  await correction.getByLabel('Reason').fill('Wrong amount entered')
  await correction.getByRole('button', { name: 'Reverse Entry' }).click()
  await expect(figure(admin, 'Available Balance')).toHaveText('₹6,000.50')
  await expect(expenses.locator('tbody tr')).toHaveCount(2)
  await expect(expenses).toContainText('Reversed by')
  await expect(expenses).toContainText('Wrong amount entered')

  // Finance: totals are net of the reversal, and a correction can be made from inside the popup.
  await finance.getByRole('button', { name: 'Petty Cash Expense Register' }).click()
  await expect(total).toHaveText('₹0.00')
  await register.getByRole('button', { name: 'Close' }).click()
  await finance.getByRole('button', { name: 'Fund Allocation History' }).click()
  const allocations = finance.getByRole('dialog', { name: 'Fund Allocation History' })
  await expect(allocations.getByLabel('Allocation Month')).toHaveValue('')
  await expect(allocations.getByLabel('Allocation Date')).toHaveValue('')
  await expect(allocations.locator('.petty-cash-period-total strong')).toHaveText('₹6,000.50')
  await allocations.locator('tbody tr').first().getByRole('button', { name: 'Reverse entry' }).click()
  const reversal = finance.getByRole('dialog', { name: /^Reverse PC-ALC/ })
  await finance.keyboard.press('Escape')
  await expect(reversal).toHaveCount(0)
  await expect(allocations).toBeVisible()
  await allocations.locator('tbody tr').first().getByRole('button', { name: 'Reverse entry' }).click()
  await reversal.getByLabel('Reason').fill('Allocated by mistake')
  await reversal.getByRole('button', { name: 'Reverse Entry' }).click()
  await expect(allocations.locator('tbody tr')).toHaveCount(3)
  await expect(allocations.locator('.petty-cash-period-total strong')).toHaveText('₹5,000.50')
  await allocations.getByRole('button', { name: 'Close' }).click()
  await expect(figure(finance, 'Available Balance')).toHaveText('₹5,000.50')

  // Admin's claim page has no petty cash tab.
  await admin.goto('/finance/claims')
  await expect(admin).toHaveURL(/\/admin\/claims$/)
  await expect(admin.getByText('ADVANCE SETTLEMENT QUEUE')).toBeVisible()
  await expect(admin.getByRole('tab')).toHaveCount(0)
})
