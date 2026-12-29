import { expect, test, type Page } from '@playwright/test'

const FULL_NAME = 'Vinod Kumar Sharma'
const GREETING = /good (morning|afternoon|evening), vinod/i

const homes: Array<{ role: string; path: string }> = [
  { role: 'admin', path: '/admin/my-dashboard' },
  { role: 'admin', path: '/admin' },
  { role: 'software_team', path: '/software-team' },
  { role: 'management', path: '/management' },
  { role: 'it', path: '/it' },
  { role: 'drone', path: '/drone' },
  { role: 'finance', path: '/finance' },
  { role: 'hr', path: '/hr/travel-km' },
  { role: 'bd', path: '/bd' },
  { role: 'bd_employee', path: '/bd-employee' },
  { role: 'ortho', path: '/ortho' },
  { role: 'lidar', path: '/ortho' },
  { role: 'survey', path: '/ortho' },
  { role: 'civil', path: '/ortho' },
  { role: 'laser_scanning', path: '/ortho' },
  { role: 'mobile_mapping', path: '/ortho' },
  { role: 'employee', path: '/support' },
]

function itDashboardFixture(month: string) {
  return {
    month: { key: month, label: 'December 2026', status: 'live', source: 'fixture', is_live: true, read_only: false },
    monthly_activity: {
      new_assets: 0, work_records: 0, component_changes: 0,
      complete_replacements: 0, asset_edit_operations: 0, assets_edited: 0,
    },
    kpis: {
      total: 0, computers: 0, laptops: 0, smartphones: 0, printers: 0, external_hdds: 0,
      assigned: 0, available: 0, repair: 0, replacement_pending: 0,
      wfh: 0, field: 0, returned: 0, damaged: 0,
    },
    device_distribution: [], status_distribution: [], department_distribution: [],
    location_distribution: [], memory_distribution: [], os_distribution: [],
    alerts: [], recent_work: [], recent_replacements: [],
  }
}

const DRONE_FIXTURE = {
  kpis: {
    total_assets: 0, total_quantity: 0, flight_capable_drones: 0, available_assets: 0,
    assets_with_employees: 0, assets_at_projects: 0, under_maintenance: 0, calibration_overdue: 0,
    flight_ready_kits: 0, incomplete_kits: 0, missing_assets: 0, pending_verification: 0,
    active_projects: 0, completed_projects: 0, hdd_deliveries: 0, in_transit: 0,
    active_operations: 0, overdue_returns: 0,
  },
  category_distribution: [], status_distribution: [], project_distribution: [], recent_assets: [],
  import_quality: { missing_serial_numbers: 0, duplicate_imported_ids: 0, unresolved_import_exceptions: 0 },
  recent_movements: [], active_operations: [], telemetry: [],
}

async function signIn(page: Page, role: string, fullName: string | null) {
  const token = `header.${Buffer.from(JSON.stringify({ sid: 9, exp: Math.floor(Date.now() / 1000) + 3600 })).toString('base64url')}.signature`
  await page.addInitScript(([value, user]) => {
    sessionStorage.setItem('asset_token', value)
    sessionStorage.setItem('asset_user', user)
    sessionStorage.setItem('asset_branch_required', 'false')
  }, [token, JSON.stringify({ id: 9, email: 'vinod@nakshatech.com', full_name: fullName, role, branch: 'Head Office' })])

  // Never 401 (that would end the session); 500 keeps headers rendering.
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/dashboard/it') {
      const month = url.searchParams.get('month') ?? ''
      return route.fulfill({ status: 200, json: itDashboardFixture(month) })
    }
    if (url.pathname === '/api/drone/dashboard') {
      return route.fulfill({ status: 200, json: DRONE_FIXTURE })
    }
    if (url.pathname === '/api/reports/months') return route.fulfill({ status: 200, json: [] })
    return route.fulfill({ status: 500, json: { detail: 'greeting smoke fixture' } })
  })
}

test.describe('centralised dashboard greeting', () => {
  for (const { role, path } of homes) {
    test(`${role} home ${path} greets the signed-in employee`, async ({ page }) => {
      await signIn(page, role, FULL_NAME)
      await page.goto(path)
      await expect(page.locator('h1').first()).toHaveText(GREETING, { timeout: 15_000 })
    })
  }

  test('missing profile name falls back to Welcome', async ({ page }) => {
    await signIn(page, 'bd', '   ')
    await page.goto('/bd')
    await expect(page.locator('h1').first()).toHaveText(/good (morning|afternoon|evening), welcome/i, { timeout: 15_000 })
  })

  test('placeholder profile name never reaches the heading', async ({ page }) => {
    await signIn(page, 'management', 'undefined')
    await page.goto('/management')
    await expect(page.locator('h1').first()).toHaveText(/good (morning|afternoon|evening), welcome/i, { timeout: 15_000 })
  })
})
