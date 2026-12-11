import { expect, test } from '@playwright/test'

for (const end of ['logout', 'idle expiry']) {
  test(`shared session extends across tabs and broadcasts ${end}`, async ({ context, page }) => {
    const token = `header.${Buffer.from(JSON.stringify({ sid: 44, exp: Math.floor(Date.now() / 1000) + 3600 })).toString('base64url')}.signature`
    // Use independent sessionStorage in each tab to verify logout does not rely on
    // deleting a remembered token from localStorage.
    await context.addInitScript((value) => {
      sessionStorage.setItem('asset_token', value)
      sessionStorage.setItem('asset_user', JSON.stringify({
        id: 44, email: 'fixture@nakshatech.com', full_name: 'Session Fixture', role: 'employee', branch: 'Head Office',
      }))
      sessionStorage.setItem('asset_branch_required', 'true')
    }, token)

    let deadline = Date.now() + 90_000
    let activityPosts = 0
    let logoutPosts = 0
    await context.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/my-branches') return route.fulfill({ json: [] })
      if (path === '/api/auth/logout') {
        logoutPosts++
        return route.fulfill({ json: { message: 'Logged out' } })
      }
      if (path === '/api/auth/session/activity') {
        activityPosts++
        deadline = Date.now() + 30 * 60_000
      } else if (path !== '/api/auth/session') {
        return route.fulfill({ json: {} })
      }
      const remaining = deadline - Date.now()
      if (remaining <= 0) return route.fulfill({ status: 401, json: { detail: 'Session expired' } })
      return route.fulfill({ json: { remaining_ms: remaining } })
    })

    const second = await context.newPage()
    await Promise.all([page.goto('/select-branch'), second.goto('/select-branch')])
    const warning = 'Your session will expire soon.'
    await expect(page.getByText(warning)).toBeVisible()
    await expect(second.getByText(warning)).toBeVisible()
    expect(activityPosts).toBe(0)
    await second.getByRole('button', { name: 'Continue session' }).click()
    await expect(page.getByText(warning)).toHaveCount(0)
    expect(activityPosts).toBe(1)

    if (end === 'logout') {
      await second.getByRole('button', { name: 'Sign out and use another account' }).click()
      await expect.poll(() => logoutPosts).toBe(1)
    } else {
      deadline = Date.now() + 1000
      // Reload this tab to read the server's deadline. The second tab should
      // receive the sign-out even though its local timer still has time left.
      await page.reload()
      await expect(second.getByText('Your session expired. Sign in again.')).toBeVisible()
      expect(activityPosts).toBe(1)
    }
    await expect(page).toHaveURL(/\/login$/)
    await expect(second).toHaveURL(/\/login$/)
  })
}
