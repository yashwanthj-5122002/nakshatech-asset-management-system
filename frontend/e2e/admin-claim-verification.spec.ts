import { expect, test, type Browser, type Page } from '@playwright/test'

const API = 'http://127.0.0.1:38111'
const BILL = { name: 'hotel-bill.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF') }

interface Fixture { password: string; emails: Record<string, string>; projectId: number; managementToken: string }
interface Claim { id: number; claim_code: string; status: string }

function isoDay(offset: number) {
  return new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10)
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

async function ignorePopups(page: Page) {
  const later = page.getByRole('button', { name: 'Later', exact: true })
  await page.addLocatorHandler(later, () => later.click({ timeout: 1_000 }).catch(() => undefined))
}

async function api<T>(page: Page, method: string, path: string, options: { data?: unknown; multipart?: Record<string, typeof BILL> } = {}): Promise<T> {
  const token = await page.evaluate(() => localStorage.getItem('asset_token') ?? sessionStorage.getItem('asset_token'))
  const response = await page.request.fetch(`${API}/api${path}`, { method, headers: { Authorization: `Bearer ${token}` }, ...options })
  expect(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`).toBe(true)
  return response.json() as Promise<T>
}

async function submitAdvance(employee: Page, projectId: number, purpose: string): Promise<Claim> {
  const claim = await api<Claim>(employee, 'POST', '/finance/claims', { data: {
    project_id: projectId, claim_type: 'advance', purpose_description: purpose,
    requested_work_start_date: isoDay(1), requested_work_end_date: isoDay(3),
    items: [{ category: 'hotel', description: 'Hotel near the site', amount: 1500 }],
  } })
  return api<Claim>(employee, 'POST', `/finance/claims/${claim.id}/submit`)
}

const badge = (page: Page) => page.locator('.expense-claim-pending-badge')

test('a claim goes Employee → Admin → Finance → settlement with each department on its own path', async ({ browser, request }) => {
  test.setTimeout(120_000)
  const fixture: Fixture = await (await request.post(`${API}/__test__/ticket-fixture`)).json()
  const employee = await signIn(browser, fixture, 'employee')
  await ignorePopups(employee)
  const admin = await signIn(browser, fixture, 'admin')
  const finance = await signIn(browser, fixture, 'finance')
  await ignorePopups(finance)

  // Employee raises the claim in the real form, with a bill.
  await employee.goto('/expenses/new')
  await employee.locator('select').first().selectOption(String(fixture.projectId))
  await employee.getByLabel('Requested Work Start *').fill(isoDay(1))
  await employee.getByLabel('Requested Work End *').fill(isoDay(3))
  await employee.getByLabel('Purpose / Description *').fill('Three day site survey for the client')
  await employee.getByLabel('What was / will be used for *').fill('Hotel near the site')
  await employee.getByLabel('Amount *', { exact: true }).fill('1500')
  await employee.locator('input[type=file]').setInputFiles(BILL)
  await employee.getByRole('button', { name: 'Submit Expense Claim' }).click()
  await expect(employee).toHaveURL(/\/expenses\/\d+$/)
  const claimId = Number(employee.url().split('/').pop())

  // The popup opens the claim on the Admin path although the stored link is the Finance one.
  await admin.evaluate(() => window.dispatchEvent(new Event('focus')))
  await admin.getByRole('button', { name: 'View Details' }).click({ timeout: 45_000 })
  await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claimId}$`))
  await ignorePopups(admin)
  await expect(admin.getByText('ADMIN · CLAIM VERIFICATION')).toBeVisible()
  const code = (await admin.locator('h1').innerText()).trim()
  await expect(admin.locator('.sidebar a.active')).toContainText('Expense Claim Verification')

  // The bell does the same.
  await admin.goto('/admin/my-dashboard')
  await admin.locator('.notification-bell-button').click()
  await admin.locator('.notification-item', { hasText: code }).first().click()
  await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claimId}$`))

  await admin.getByRole('link', { name: /Back/ }).click()
  await expect(admin).toHaveURL(/\/admin\/claims$/)
  await expect(admin.locator('h1')).toHaveText('Expense Claim Verification')
  const pending = Number(await badge(admin).innerText())
  await expect(admin.getByText(`${pending} claim(s) pending verification`)).toBeVisible()
  if (process.env.CLAIM_SHOTS) await admin.screenshot({ path: `${process.env.CLAIM_SHOTS}/admin-list.png`, fullPage: true })
  await admin.locator('tr', { hasText: code }).getByRole('link', { name: 'Review Claim' }).click()
  await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claimId}$`))

  // The existing review form is complete: bill, A4, dates, due date, comments and all three actions.
  await expect(admin.getByText(BILL.name)).toBeVisible()
  for (const name of ['View A4', 'All Bills', 'Send Back', 'Reject']) await expect(admin.getByRole('button', { name })).toBeVisible()
  await expect(admin.getByLabel('Admin Proposed Work Start')).toHaveValue(isoDay(1))
  await expect(admin.getByLabel('Admin Proposed Work End')).toHaveValue(isoDay(3))
  const a4 = admin.waitForResponse(response => response.url().endsWith(`/finance/claims/${claimId}/documents/report.pdf`))
  await admin.getByRole('button', { name: 'View A4' }).click()
  expect((await a4).status()).toBe(200)
  await admin.getByLabel('Proposed Settlement Due').fill(isoDay(10))
  await admin.locator('textarea').fill('Verified against the project plan')
  if (process.env.CLAIM_SHOTS) await admin.screenshot({ path: `${process.env.CLAIM_SHOTS}/admin-detail.png`, fullPage: true })
  await admin.getByRole('button', { name: 'Approve & Send to Finance' }).click()
  await expect(admin.getByRole('button', { name: 'Approve & Send to Finance' })).toHaveCount(0)
  await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claimId}$`))
  if (pending === 1) await expect(badge(admin)).toHaveCount(0)
  else await expect(badge(admin)).toHaveText(String(pending - 1))

  // Finance keeps its own path, headings and sidebar, even from an Admin link.
  await finance.goto(`/admin/claims/${claimId}`)
  await expect(finance).toHaveURL(new RegExp(`/finance/claims/${claimId}$`))
  await expect(finance.getByText('FINANCE CRM · CLAIM REVIEW')).toBeVisible()
  await expect(finance.locator('.sidebar a', { hasText: 'Expense Claim Verification' })).toHaveCount(0)
  await finance.getByRole('link', { name: /Back/ }).click()
  await expect(finance).toHaveURL(/\/finance\/claims$/)
  await expect(finance.locator('h1')).toHaveText('Expense Claims & Settlements')
  await finance.locator('tr', { hasText: code }).getByRole('link', { name: 'Finance Review' }).click()
  await finance.locator('textarea').fill('Approved by Finance')
  await finance.getByRole('button', { name: 'Finance Approve' }).click()
  await finance.getByLabel('Payment / UTR Reference *').fill(`UTR-${Date.now()}`)
  await finance.getByRole('button', { name: 'Record Payment' }).click()
  await expect(finance.getByText('Recorded payments')).toBeVisible()
  await expect(finance).toHaveURL(new RegExp(`/finance/claims/${claimId}$`))

  // Settlement follows the same route: employee bills, Admin verification, Finance finalization.
  const settlement = await api<{ id: number }>(employee, 'PUT', `/finance/claims/${claimId}/settlement`, {
    data: { items: [{ category: 'hotel', description: 'Hotel near the site', amount: 1500, payment_mode: 'upi', expense_date: isoDay(0) }] },
  })
  await api(employee, 'POST', `/finance/settlements/${settlement.id}/attachments`, { multipart: { files: BILL } })
  await api(employee, 'POST', `/finance/settlements/${settlement.id}/submit`)
  await admin.goto('/admin/claims')
  await admin.locator('tr', { hasText: code }).getByRole('link', { name: 'Verify Settlement' }).click()
  await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claimId}$`))
  await admin.locator('textarea').fill('Bills verified')
  await admin.getByRole('button', { name: 'Verify & Send to Finance' }).click()
  await expect(admin.getByRole('button', { name: 'Verify & Send to Finance' })).toHaveCount(0)
  await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claimId}$`))
  await finance.reload()
  await finance.locator('textarea').fill('Settlement finalized')
  await finance.getByRole('button', { name: 'Finalize Settlement' }).click()
  await expect(finance.getByRole('button', { name: 'Finalize Settlement' })).toHaveCount(0)
  await expect(finance).toHaveURL(new RegExp(`/finance/claims/${claimId}$`))

  // The employee follows the same claim on the employee path.
  await employee.reload()
  await expect(employee.getByText('PROJECT EXPENSES · CLAIM DETAIL')).toBeVisible()
  await employee.goto('/admin/claims')
  await expect(employee).not.toHaveURL(/claims/)
})

test('Admin can search, filter, page, send back and reject; Management stays read-only on the Finance path', async ({ browser, request }) => {
  test.setTimeout(120_000)
  const fixture: Fixture = await (await request.post(`${API}/__test__/ticket-fixture`)).json()
  const employee = await signIn(browser, fixture, 'employee')
  const marker = `Batch${Date.now()}`
  const claims: Claim[] = []
  for (let index = 0; index < 11; index += 1) claims.push(await submitAdvance(employee, fixture.projectId, `${marker} site visit number ${index}`))

  const admin = await signIn(browser, fixture, 'admin')
  await ignorePopups(admin)
  await admin.locator('.sidebar a', { hasText: 'Expense Claim Verification' }).click()
  await expect(admin).toHaveURL(/\/admin\/claims$/)
  const rows = admin.locator('tbody tr', { hasText: 'Review Claim' })
  await admin.getByPlaceholder('Search claim, employee, Project ID...').fill(marker)
  await expect(admin.getByText('Showing 1–10 of 11 · Page 1 of 2')).toBeVisible()
  await expect(rows).toHaveCount(10)
  await admin.getByRole('button', { name: 'Next' }).click()
  await expect(rows).toHaveCount(1)
  // Narrowing the list from page 2 returns to the first page.
  await admin.getByPlaceholder('Search claim, employee, Project ID...').fill(claims[4].claim_code)
  await expect(rows).toHaveCount(1)
  await expect(admin.getByText('Page 1 of 1')).toBeVisible()

  for (const [claim, button, status] of [[claims[4], 'Send Back', 'admin_sent_back'], [claims[5], 'Reject', 'admin_rejected']] as const) {
    // An old Finance link, as used in emails, still lands on the Admin page.
    await admin.goto(`/finance/claims/${claim.id}`)
    await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claim.id}$`))
    await admin.locator('textarea').fill('Needs correction')
    await admin.getByRole('button', { name: button, exact: true }).click()
    await expect(admin.getByRole('button', { name: button, exact: true })).toHaveCount(0)
    await expect(admin).toHaveURL(new RegExp(`/admin/claims/${claim.id}$`))
    expect((await api<Claim>(admin, 'GET', `/finance/claims/${claim.id}`)).status).toBe(status)
  }
  await admin.getByRole('link', { name: /Back/ }).click()
  await admin.locator('.finance-filter-group select').first().selectOption('admin_rejected')
  await expect(admin.locator('tr', { hasText: claims[5].claim_code })).toBeVisible()
  await expect(admin.locator('tr', { hasText: claims[4].claim_code })).toHaveCount(0)

  const management = await (await browser.newContext()).newPage()
  const profile = await request.get(`${API}/api/auth/me`, { headers: { Authorization: `Bearer ${fixture.managementToken}` } })
  expect(profile.ok(), await profile.text()).toBe(true)
  await management.addInitScript(([token, user]) => {
    sessionStorage.setItem('asset_token', token)
    sessionStorage.setItem('asset_user', user)
  }, [fixture.managementToken, await profile.text()])
  await management.goto(`/admin/claims/${claims[0].id}`)
  await expect(management).toHaveURL(new RegExp(`/finance/claims/${claims[0].id}$`))
  await expect(management.getByText('FINANCE CRM · CLAIM REVIEW')).toBeVisible()
  await expect(management.getByRole('button', { name: 'Approve & Send to Finance' })).toHaveCount(0)
  await management.getByRole('link', { name: /Back/ }).click()
  await expect(management).toHaveURL(/\/finance\/claims$/)
  await expect(management.locator('.sidebar a', { hasText: 'Expense Claim Verification' })).toHaveCount(0)
})
