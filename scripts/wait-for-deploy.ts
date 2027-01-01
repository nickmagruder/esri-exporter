// CI step before the smoke test: waits until the live API runs this commit's backend and the
// live site serves the build in frontend/dist, so the test doesn't check the previous deploy.
// A commit that leaves either one unchanged passes that wait at once.
// Logic and tests: scripts/wait-for-deploy-rules.ts, scripts/__tests__/.

import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import {
  fetchApiCommit,
  fetchIndex,
  isSameBackend,
  waitForApi,
  waitForDeploy,
  type WaitResult,
} from './wait-for-deploy-rules.ts'

const TIMEOUT_MINUTES = 15
const INTERVAL_SECONDS = 15

const root = resolve(import.meta.dirname, '..')
const siteUrl = process.env.SMOKE_URL ?? 'https://esri-exporter-web.onrender.com'
const apiUrl = process.env.SMOKE_API_URL ?? 'https://esri-exporter.onrender.com'
const expected = readFileSync(resolve(root, 'frontend/dist/index.html'), 'utf8')

const options = {
  timeoutMs: TIMEOUT_MINUTES * 60_000,
  intervalMs: INTERVAL_SECONDS * 1000,
  now: Date.now,
  sleep: (ms: number) => sleep(ms),
}

function check(result: WaitResult, url: string, what: string): void {
  if (result.live) {
    console.log(`wait-for-deploy: ${url} serves this commit's ${what}`)
    return
  }
  console.log(
    `::error title=Deploy not live::${url} did not serve this commit's ${what} within ${TIMEOUT_MINUTES} minutes; last saw ${result.lastSeen}. Check the deploy in Render, or whether a later commit has replaced it. The smoke test did not run.`
  )
  process.exit(1)
}

const git = (args: string[]): number | null => spawnSync('git', args, { cwd: root }).status

check(
  await waitForApi({
    ...options,
    getCommit: () => fetchApiCommit(fetch, apiUrl),
    hasSameBackend: (commit) => isSameBackend(git, commit),
    log: (line) => console.log(`wait-for-deploy: API ${line}`),
  }),
  apiUrl,
  'backend'
)
check(
  await waitForDeploy({
    ...options,
    expected,
    getLive: () => fetchIndex(fetch, siteUrl),
    log: (line) => console.log(`wait-for-deploy: site ${line}`),
  }),
  siteUrl,
  'build'
)
