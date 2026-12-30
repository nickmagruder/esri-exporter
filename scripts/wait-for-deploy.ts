// CI step before the smoke test: waits until the live site serves the build in
// frontend/dist, so the test doesn't check the previous deploy. A commit that
// leaves the frontend's output unchanged passes at once.
// Logic and tests: scripts/wait-for-deploy-rules.ts, scripts/__tests__/.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { fetchIndex, waitForDeploy } from './wait-for-deploy-rules.ts'

const TIMEOUT_MINUTES = 15
const INTERVAL_SECONDS = 15

const siteUrl = process.env.SMOKE_URL ?? 'https://esri-exporter-web.onrender.com'
const expected = readFileSync(resolve(import.meta.dirname, '../frontend/dist/index.html'), 'utf8')

const result = await waitForDeploy({
  expected,
  timeoutMs: TIMEOUT_MINUTES * 60_000,
  intervalMs: INTERVAL_SECONDS * 1000,
  getLive: () => fetchIndex(fetch, siteUrl),
  now: Date.now,
  sleep: (ms) => sleep(ms),
  log: (line) => console.log(`wait-for-deploy: ${line}`),
})

if (result.live) {
  console.log(`wait-for-deploy: ${siteUrl} serves this commit's build`)
} else {
  console.log(
    `::error title=Deploy not live::${siteUrl} did not serve this commit's build within ${TIMEOUT_MINUTES} minutes; last saw ${result.lastSeen}. Check the deploy in Render, or whether a later commit has replaced it. The smoke test did not run.`
  )
  process.exit(1)
}
