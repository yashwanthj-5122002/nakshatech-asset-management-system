import { expect, test, type Browser, type Page } from '@playwright/test'

const API = 'http://127.0.0.1:38111'

interface Fixture { password: string; emails: Record<string, string> }

async function signIn(browser: Browser, fixture: Fixture, role: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage()
  await page.goto('/login')
  await page.locator('#login-email').fill(fixture.emails[role])
  await page.locator('#login-password').fill(fixture.password)
  await page.locator('.final-login-submit').click()
  await expect(page.locator('.sidebar')).toBeVisible()
  return page
}

function figure(page: Page, label: string) {
  return page.locator('.stat-card', { hasText: label }).locator('strong')
}

test('Finance allocates, Admin spends, and both see the same balance, bills and corrections', async ({ browser, request }) => {
  test.slow()
  const fixture: Fixture = await (await request.post(`${API}/__test__/ticket-fixture`)).json()
  const admin = await signIn(browser, fixture, 'admin')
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

  async function allocate(amount: string, mode: string, reference: string) {
    await finance.getByRole('button', { name: 'Allocate Funds' }).click()
    const dialog = finance.getByRole('dialog', { name: 'Allocate Funds' })
    const recipient = dialog.locator('select').first()
    const value = await recipient.locator('option', { hasText: fixture.emails.admin }).getAttribute('value')
    await recipient.selectOption(value)
    await expect(dialog.locator('select').nth(1)).not.toHaveValue('')
    await dialog.getByLabel('Amount').fill(amount)
    await dialog.locator('select').nth(2).selectOption(mode)
    await dialog.getByLabel('Transaction Reference').fill(reference)
    await dialog.getByLabel('Remarks').fill('Monthly office float')
    await dialog.getByRole('button', { name: 'Allocate Funds' }).click()
    return dialog
  }
  const reference = `UTR-${Date.now()}`
  await expect(await allocate('5000.50', 'upi', reference)).toHaveCount(0)
  await expect(figure(finance, 'Total Funds Allocated')).toHaveText('₹5,000.50')
  // A second allocation in the month asks first. Cancel, Close and Escape record nothing and keep the form.
  const repeated = await allocate('5000.50', 'upi', reference)
  const confirm = finance.getByRole('dialog', { name: 'Funds Already Allocated' })
  await expect(confirm.locator('dd').nth(0)).toContainText('Ticket admin')
  await expect(confirm.locator('dd').nth(2)).toHaveText('₹5,000.50')
  await expect(confirm.locator('dd').nth(3)).toHaveText('₹5,000.50')
  await expect(confirm.locator('dd').nth(4)).toHaveText('₹10,001.00')
  const reopen = () => repeated.getByRole('button', { name: 'Allocate Funds' }).click()
  await confirm.getByRole('button', { name: 'Cancel' }).click()
  await reopen()
  await confirm.getByRole('button', { name: 'Close' }).click()
  await reopen()
  await expect(confirm).toBeVisible()
  await finance.keyboard.press('Escape')
  await expect(confirm).toHaveCount(0)
  await expect(repeated.getByLabel('Amount')).toHaveValue('5000.50')
  await expect(repeated.getByLabel('Remarks')).toHaveValue('Monthly office float')
  await expect(figure(finance, 'Total Funds Allocated')).toHaveText('₹5,000.50')
  await reopen()
  await confirm.getByRole('button', { name: 'Continue Allocation' }).click()
  await expect(repeated.getByRole('alert')).toContainText('already recorded')
  await repeated.getByRole('button', { name: 'Cancel' }).click()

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
  await expect(admin.locator('.finance-table')).toHaveCount(0)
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
  await expect(finance.locator('.finance-table')).toHaveCount(0)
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
  await finance.keyboard.press('Escape')
  await expect(register).toHaveCount(0)

  // Replenishment, then a correction that keeps the original entry.
  const topUp = await allocate('1000', 'cash', '')
  await confirm.getByRole('button', { name: 'Continue Allocation' }).click()
  await expect(topUp).toHaveCount(0)
  await expect(figure(finance, 'Available Balance')).toHaveText('₹4,750.25')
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
