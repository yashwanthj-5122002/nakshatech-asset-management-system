import { expect, test, type Page } from '@playwright/test'

const API = 'http://127.0.0.1:38111'

interface Fixture { password: string; emails: Record<string, string>; assetTag: string }

async function signIn(page: Page, fixture: Fixture, role: string) {
  await page.goto('/login')
  await page.locator('#login-email').fill(fixture.emails[role])
  await page.locator('#login-password').fill(fixture.password)
  await page.locator('.final-login-submit').click()
}

test.describe('Admin My Dashboard', () => {
  let fixture: Fixture

  test.beforeEach(async ({ request }) => {
    const response = await request.post(`${API}/__test__/ticket-fixture`)
    expect(response.ok()).toBeTruthy()
    fixture = await response.json()
  })

  test('is the Admin landing page and a standalone sidebar link above System Administration, with the rest of the menu unchanged', async ({ page }) => {
    await page.addLocatorHandler(
  page.locator('.nk-notification-popup-backdrop'),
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
await signIn(page, fixture, 'admin')
    await expect(page).toHaveURL(/\/admin\/my-dashboard$/)
    const links = page.locator('.sidebar nav a')
    await expect(page.locator('.sidebar nav > a')).toHaveText(['My Dashboard', 'My Petty Cash'])
    await expect(page.locator('.sidebar-group-items a', { hasText: 'My Dashboard' })).toHaveCount(0)
    await expect(page.locator('.sidebar-group-toggle', { hasText: 'System Administration' })).toBeVisible()
    await expect(links).toHaveText([
      'My Dashboard', 'My Petty Cash', 'Travel KM Verification', /^Expense Claim Verification/, 'Admin Overview', 'Employee Master', 'New Joiner Onboarding', 'System Settings & Future',
    ])
    await expect(page.locator('.sidebar nav a.active')).toHaveText('My Dashboard')
    await expect(page.locator('.support-action-card h2')).toHaveText(['Raise a New Ticket', 'My Tickets', 'Record Petty Cash Expense', 'Request Petty Cash', 'My Petty Cash'])

    for (const [label, path] of [
      ['My Petty Cash', '/admin/petty-cash'], ['Travel KM Verification', '/admin/travel-km'], ['Expense Claim Verification', '/admin/claims'], ['Admin Overview', '/admin'], ['Employee Master', '/software-team/employee-master'],
      ['New Joiner Onboarding', '/onboarding'], ['System Settings & Future', '/future'], ['My Dashboard', '/admin/my-dashboard'],
    ]) {
      await links.filter({ hasText: label }).click()
      await expect(page).toHaveURL(url => url.pathname === path)
      await expect(page.locator('.sidebar nav a.active')).toContainText(label)
    }
  })

  test('raises an IT ticket and tracks it through reply, resolution and reopening', async ({ page, request }) => {
    await page.addLocatorHandler(
  page.locator('.nk-notification-popup-backdrop'),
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
await signIn(page, fixture, 'admin')
    await page.locator('.support-action-card', { hasText: 'Raise a New Ticket' }).click()
    await expect(page).toHaveURL(/\/support\/new$/)
    await expect(page.locator('.sidebar nav a.active')).toHaveText('My Dashboard')
    await page.getByLabel('Reporting Manager Email').fill('manager@nakshatech.com')
    await page.getByLabel('CPU / Asset Tag').fill(fixture.assetTag)
    await page.locator('.ticket-simple-asset-results button', { hasText: fixture.assetTag }).click()
    await page.locator('.ticket-component-listbox').selectOption({ index: 0 })
    await page.locator('.ticket-simple-fault-side select').selectOption({ index: 1 })
    await page.getByLabel('Issue Title').fill('Admin workstation fault')
    const description = 'The admin workstation stops responding every few minutes and a restart does not help. '.repeat(3)
    await page.getByLabel('Problem Description').fill(description)
    await page.getByRole('button', { name: 'Submit Ticket' }).click()

    await expect(page).toHaveURL(/\/tickets\/\d+$/)
    await expect(page.locator('h1')).toHaveText('Admin workstation fault')
    const ticketId = page.url().split('/').pop()

    // The IT team handles the ticket through the same API its queue uses.
    const login = await request.post(`${API}/api/auth/login`, { data: { email: fixture.emails.it, password: fixture.password } })
    const headers = { Authorization: `Bearer ${(await login.json()).access_token}` }
    const queue = await (await request.get(`${API}/api/tickets`, { headers })).json()
    expect(queue.find((item: { id: number }) => item.id === Number(ticketId))?.branch_name).toBe('Head Office')
    expect((await request.patch(`${API}/api/tickets/${ticketId}`, { headers, data: { assign_to_self: true } })).ok()).toBeTruthy()
    expect((await request.post(`${API}/api/tickets/${ticketId}/messages`, { headers, data: { message: 'IT is checking this now.' } })).ok()).toBeTruthy()
    expect((await request.patch(`${API}/api/tickets/${ticketId}`, { headers, data: { status: 'resolved', resolution: 'Cable replaced' } })).ok()).toBeTruthy()

    await page.goto('/admin/my-dashboard')
    await page.removeLocatorHandler(
      page.locator('.nk-notification-popup-backdrop')
    )

    // Inspect the maximum supported notification queue.
    await page.route('**/notifications/global/popup-queue?*', async route => {
      const url = new URL(route.request().url())
      url.searchParams.set('limit', '20')
      url.searchParams.delete('exclude_ids')

      const response = await route.fetch({ url: url.toString() })
      expect(response.ok()).toBeTruthy()

      const rows = await response.json()

      console.log('QUEUE:', JSON.stringify(rows.map(item => ({
        id: item.id,
        event_type: item.event_type,
        target_url: item.target_url,
        title: item.title,
      }))))

      const matching = rows.filter(
        item => item.target_url === `/tickets/${ticketId}`
      )

      console.log('Ticket notification matches:', matching.length)

      await route.fulfill({ response, json: matching })
    })

    await page.evaluate(() => {
      sessionStorage.removeItem('nk_notification_popup_seen')
    })

    await page.reload()

    const ticketPopup = page.locator('.nk-notification-popup-backdrop')

    await expect(ticketPopup).toBeVisible({ timeout: 15000 })

    await ticketPopup.getByRole('button', {
      name: 'View Details',
      exact: true
    }).click()

    // Keep this test isolated from unrelated Finance notifications.
    await expect(page).toHaveURL(new RegExp(`/tickets/${ticketId}$`))
    await expect(ticketPopup).toBeHidden({ timeout: 15000 })

    await page.addLocatorHandler(
      ticketPopup,
      async notice => {
        await notice.getByRole('button', {
          name: 'Close notification',
          exact: true
        }).click({ timeout: 5000 })
      },
      { noWaitAfter: true }
    )
    await page.locator('.sidebar nav > a', { hasText: 'My Dashboard' }).click()
    await page.locator('.support-action-card', { hasText: 'My Tickets' }).click()
    await expect(page).toHaveURL(/\/tickets$/)
    await expect(page.locator('h1')).toHaveText('My Support Tickets')
    await expect(page.locator('.ticket-table tbody tr')).toHaveCount(1)
    await expect(page.locator('.ticket-table tbody tr')).toContainText('Completed')
    await page.locator('.ticket-table tbody a').click()
    await expect(page.locator('.ticket-message-thread')).toContainText('IT is checking this now.')
    await page.getByPlaceholder('Add a message or update').fill('The fault is back.')
    await page.getByRole('button', { name: 'Send Reply' }).click()
    await expect(page.locator('.ticket-message-thread')).toContainText('The fault is back.')
    await page.getByRole('button', { name: /Reopen Ticket/ }).click()
    await expect(page.getByRole('button', { name: /Reopen Ticket/ })).toHaveCount(0)
    const reopened = await (await request.get(`${API}/api/tickets/${ticketId}`, { headers })).json()
    expect(reopened.status).toBe('reopened')
  })

  test('Software Team keeps its own home and does not gain the Admin pages', async ({ page }) => {
    await signIn(page, fixture, 'software_team')
    await expect(page).toHaveURL(/\/software-team$/)
    await expect(page.locator('.sidebar a', { hasText: 'My Dashboard' })).toHaveCount(0)
    await expect(page.locator('.sidebar a', { hasText: 'My Petty Cash' })).toHaveCount(0)
    for (const path of ['/admin/my-dashboard', '/admin/petty-cash', '/support/new']) {
      await page.goto(path)
      await expect(page).toHaveURL(/\/software-team$/)
    }
  })

  test('employee support dashboard and ticket form still open', async ({ page }) => {
    await signIn(page, fixture, 'employee')
    await expect(page).toHaveURL(/\/support$/)
    await expect(page.locator('.support-action-card')).toHaveCount(4)
    await page.locator('.support-action-card', { hasText: 'Raise a New Ticket' }).click()
    await expect(page).toHaveURL(/\/support\/new$/)
  })
})
