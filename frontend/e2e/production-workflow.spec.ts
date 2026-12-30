import { expect, test } from '@playwright/test'

for (const rework of [false, true]) {
  test(`production through QC, QA and delivery${rework ? ' with rejected correction' : ''}`, async ({ page }) => {
    await page.goto('/e2e/workflow.html')
<<<<<<< HEAD
    // Wait for the persisted stage status before changing the acting role.
    // A click alone does not wait for the save and the subsequent item refresh.
    const stageStatus = (stage: 'Production' | 'QC' | 'QA') =>
      page.locator('.isa-stage').filter({
        has: page.locator('.isa-stage-name', { hasText: new RegExp(`^${stage}$`) }),
      }).locator('.operations-status').first()
=======
    const file = page.getByRole('region', { name: 'Current file' })
>>>>>>> ALL_DEP_NAME
    await page.getByRole('button', { name: 'Start Work', exact: true }).click()
    await page.getByRole('button', { name: 'Complete File', exact: true }).click()
    await page.locator('.isa-form').getByRole('button', { name: 'Complete File', exact: true }).click()
    await expect(stageStatus('Production')).toHaveText('Completed')
    await expect(page.getByLabel('Production quantity')).toHaveText('3')
    await page.getByLabel('Acting role').selectOption('qc')
    await page.getByRole('button', { name: 'Start QC', exact: true }).click()
    await page.getByRole('button', { name: 'Complete QC', exact: true }).click()
    if (rework) {
      await page.getByLabel('Result').selectOption('rejected')
      await page.getByLabel('Comments').fill('Correct the roof geometry')
    }
    await page.getByRole('button', { name: 'Save QC Result' }).click()
    await expect(stageStatus('QC')).toHaveText(rework ? 'Rejected' : 'Passed')
    if (rework) {
      await expect(file).toHaveAttribute('data-qc', /^(rejected|rework)$/)
      await page.getByLabel('Acting role').selectOption('prod')
      await page.getByRole('button', { name: 'Start Rework', exact: true }).click()
      await page.getByRole('button', { name: 'Complete Rework', exact: true }).click()
      await page.locator('.isa-form').getByRole('button', { name: 'Complete Rework', exact: true }).click()
<<<<<<< HEAD
      await expect(stageStatus('Production')).toHaveText('Completed')
=======
      await expect(file).toHaveAttribute('data-production', 'completed')
>>>>>>> ALL_DEP_NAME
      await expect(page.getByLabel('Production quantity')).toHaveText('3')
      await page.getByLabel('Acting role').selectOption('qc')
      await page.getByRole('button', { name: 'Start QC', exact: true }).click()
      await page.getByRole('button', { name: 'Complete QC', exact: true }).click()
      await page.getByRole('button', { name: 'Save QC Result' }).click()
      await expect(stageStatus('QC')).toHaveText('Passed')
    }
    await expect(file).toHaveAttribute('data-qc', 'passed')
    await page.getByLabel('Acting role').selectOption('qa')
    await page.getByRole('button', { name: 'Start QA', exact: true }).click()
    await expect(file).toHaveAttribute('data-qa', 'in_progress')
    await page.getByRole('button', { name: 'Complete QA', exact: true }).click()
    await page.getByRole('button', { name: 'Save QA Result' }).click()
<<<<<<< HEAD
    await expect(stageStatus('QA')).toHaveText('Passed')
=======
    await expect(file).toHaveAttribute('data-qa', 'passed')
>>>>>>> ALL_DEP_NAME
    await page.getByLabel('Acting role').selectOption('tl')
    const [readyResponse] = await Promise.all([
      page.waitForResponse(response =>
        response.request().method() === 'POST' && response.url().endsWith('/ready-for-delivery')),
      page.getByRole('button', { name: 'Mark Ready', exact: true }).click(),
    ])
    expect(readyResponse.ok()).toBeTruthy()
    page.once('dialog', dialog => dialog.accept('QA delivery reference'))
    await page.getByRole('button', { name: 'Mark Delivered', exact: true }).click()
    await expect(page.getByLabel('Delivery status')).toHaveText('delivered')
    await expect(page.getByLabel('Production quantity')).toHaveText('3')
  })
}

test('missing source plan can be corrected before allocation', async ({ page }) => {
  await page.goto('/e2e/workflow.html?draft=true')
  await page.getByRole('button', { name: 'Start Work', exact: true }).waitFor()
  await page.getByLabel('Acting role').selectOption('tl')
  const plan = page.getByRole('form', { name: 'Plan for file DRAFT' })
  await plan.getByLabel('Planned quantity').fill('1250')
  await plan.getByLabel('Planned unit').fill('m')
  await plan.getByRole('button', { name: 'Save file plan' }).click()
  await expect(plan).toHaveCount(0)
  await expect(page.getByText('Complete missing file plans')).toHaveCount(0)
})
