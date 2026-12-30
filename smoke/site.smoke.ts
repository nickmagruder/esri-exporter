import { expect, test } from '@playwright/test'

// The critical path after a deploy: the static site renders the form without
// uncaught errors, and the API answers through the site's /api rewrite. Nothing
// here calls WSDOT, so a WSDOT outage can't fail a deploy.

test('the page loads and shows the export form', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (err) => errors.push(err.message))

  const response = await page.goto('/')
  expect(response?.status()).toBe(200)
  await expect(page).toHaveTitle('ESRI Exporter')
  await expect(page.getByRole('heading', { level: 1, name: 'ESRI Exporter' })).toBeVisible()
  await expect(page.getByRole('button', { name: /fetch from wsdot/i })).toBeVisible()

  expect(errors, `uncaught page errors:\n${errors.join('\n')}`).toEqual([])
})

test('the API decodes a known WSDOT-style response', async ({ request }) => {
  const records = [{ ColliRptNum: 'SMOKE1', CityName: 'Seattle' }]
  const res = await request.post('/api/fix-json', {
    // Encoded twice, as in WSDOT's legacy responses.
    data: { malformed_json: JSON.stringify(JSON.stringify(records)) },
  })
  expect(res.status(), await res.text()).toBe(200)
  const body = (await res.json()) as { fixed_json: string }
  expect(JSON.parse(body.fixed_json)).toEqual(records)
})
