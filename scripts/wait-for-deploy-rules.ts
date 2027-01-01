// Logic for scripts/wait-for-deploy.ts, kept free of real time and network so
// scripts/__tests__/wait-for-deploy.test.ts can test it.

export type Fetch = (url: string, init: RequestInit) => Promise<Response>

const REQUEST_TIMEOUT_MS = 10_000

/** Reads the live site's index.html. Throws if it can't be reached or isn't a 200. */
export async function fetchIndex(fetchFn: Fetch, siteUrl: string): Promise<string> {
  // Render's CDN may keep the page for 5 minutes and ignores the query string, so a unique URL
  // wouldn't get past it. Polling outlasts it, and visitors get the same cached page.
  const res = await fetchFn(new URL('/', siteUrl).href, {
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  })
  if (!res.ok) throw new Error(`the site returned HTTP ${res.status}`)
  return res.text()
}

// A Windows build has CRLF line endings, with a doubled CR on one line.
const normalize = (html: string): string => html.replace(/\r/g, '').trim()

/**
 * Whether two index.html files come from the same build. Vite puts a content hash in each
 * asset's file name, so the pages differ whenever the scripts or styles they load do.
 */
export const isSameBuild = (a: string, b: string): boolean => normalize(a) === normalize(b)

/**
 * Reads the commit the API says it is running, or null if it names none. Throws if the API
 * can't be reached or answers with an error or something other than JSON.
 */
export async function fetchApiCommit(fetchFn: Fetch, apiUrl: string): Promise<string | null> {
  // Ask the API's own host: the site's /api/* rewrite doesn't match a bare /api.
  const res = await fetchFn(new URL('/api', apiUrl).href, {
    cache: 'no-store',
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  })
  if (!res.ok) throw new Error(`the API returned HTTP ${res.status}`)
  const { commit } = (await res.json()) as { commit?: unknown }
  // Only a full hash: the value is passed to git and printed in the log.
  return typeof commit === 'string' && /^[0-9a-f]{40}$/.test(commit) ? commit : null
}

/** Runs git and returns its exit status. */
export type Git = (args: string[]) => number | null

/** Whether backend/ at `commit` matches the checked-out commit. */
export function isSameBackend(git: Git, commit: string): boolean {
  const diff = () => git(['diff', '--quiet', commit, 'HEAD', '--', 'backend'])
  let status = diff()
  // 1 means they differ. Anything else may be a commit pushed to main since the checkout.
  if (status !== 0 && status !== 1) {
    git(['fetch', '--quiet', 'origin', 'main'])
    status = diff()
  }
  return status === 0
}

export interface PollOptions {
  timeoutMs: number
  intervalMs: number
  now: () => number
  sleep: (ms: number) => Promise<void>
  log: (message: string) => void
}

export interface WaitOptions extends PollOptions {
  expected: string
  getLive: () => Promise<string>
}

export interface ApiWaitOptions extends PollOptions {
  getCommit: () => Promise<string | null>
  /** Whether the API's code at that commit is the same as at the commit being tested. */
  hasSameBackend: (commit: string) => boolean
}

export type WaitResult = { live: true } | { live: false; lastSeen: string }

// One line only: the text goes into a workflow command.
const message = (error: unknown): string =>
  (error instanceof Error ? error.message : String(error)).replace(/\s+/g, ' ')

/**
 * Runs `check` until it returns null; until then it returns what it saw. Errors only mean
 * "not yet", so the timeout is the one way to fail.
 */
async function poll(check: () => Promise<string | null>, options: PollOptions): Promise<WaitResult> {
  const { timeoutMs, intervalMs, now, sleep, log } = options
  const deadline = now() + timeoutMs

  for (;;) {
    let lastSeen: string | null
    try {
      lastSeen = await check()
      if (lastSeen === null) return { live: true }
    } catch (error) {
      lastSeen = `an error (${message(error)})`
    }
    if (now() + intervalMs > deadline) return { live: false, lastSeen }
    log(`not live yet; last saw ${lastSeen}`)
    await sleep(intervalMs)
  }
}

/** Polls until the site serves the expected build. */
export function waitForDeploy(options: WaitOptions): Promise<WaitResult> {
  const { expected, getLive } = options
  return poll(
    async () => (isSameBuild(await getLive(), expected) ? null : 'a different build'),
    options
  )
}

/**
 * Polls until the API runs this commit's backend. It compares code, not commit hashes, so a
 * commit that Render doesn't redeploy the API for passes at once.
 */
export function waitForApi(options: ApiWaitOptions): Promise<WaitResult> {
  const { getCommit, hasSameBackend } = options
  return poll(async () => {
    const commit = await getCommit()
    if (commit === null) return 'no commit'
    return hasSameBackend(commit) ? null : `commit ${commit}, whose backend doesn't match`
  }, options)
}
