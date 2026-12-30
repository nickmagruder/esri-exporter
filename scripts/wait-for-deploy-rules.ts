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

export interface WaitOptions {
  expected: string
  timeoutMs: number
  intervalMs: number
  getLive: () => Promise<string>
  now: () => number
  sleep: (ms: number) => Promise<void>
  log: (message: string) => void
}

export type WaitResult = { live: true } | { live: false; lastSeen: string }

// One line only: the text goes into a workflow command.
const message = (error: unknown): string =>
  (error instanceof Error ? error.message : String(error)).replace(/\s+/g, ' ')

/**
 * Polls until the site serves the expected build. Errors only mean "not yet", so the timeout is
 * the one way to fail.
 */
export async function waitForDeploy(options: WaitOptions): Promise<WaitResult> {
  const { expected, timeoutMs, intervalMs, getLive, now, sleep, log } = options
  const deadline = now() + timeoutMs

  for (;;) {
    let lastSeen = 'a different build'
    try {
      if (isSameBuild(await getLive(), expected)) return { live: true }
    } catch (error) {
      lastSeen = `an error (${message(error)})`
    }
    if (now() + intervalMs > deadline) return { live: false, lastSeen }
    log(`not live yet; last saw ${lastSeen}`)
    await sleep(intervalMs)
  }
}
