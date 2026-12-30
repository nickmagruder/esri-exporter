import { describe, expect, it, vi } from 'vitest'
import { fetchIndex, isSameBuild, waitForDeploy, type Fetch } from '../wait-for-deploy-rules.ts'

const page = (hash: string) => `<script src="/assets/index-${hash}.js"></script>\n`

/** Runs waitForDeploy on a fake clock; each `lives` entry answers one poll, the last one repeats. */
async function run(lives: (string | Error)[]) {
  let time = 0
  let poll = 0
  const log = vi.fn<(message: string) => void>()
  const result = await waitForDeploy({
    expected: page('new'),
    timeoutMs: 60_000,
    intervalMs: 15_000,
    getLive: async () => {
      const live = lives[Math.min(poll++, lives.length - 1)]
      if (live instanceof Error) throw live
      return live
    },
    now: () => time,
    sleep: async (ms) => {
      time += ms
    },
    log,
  })
  return { result, polls: poll, time, log }
}

describe('isSameBuild', () => {
  it('ignores line endings and outer whitespace', () => {
    expect(isSameBuild('<a>\r\n<b>\r\r\n<c>\r\n', '<a>\n<b>\n<c>')).toBe(true)
  })

  it('tells builds with different asset hashes apart', () => {
    expect(isSameBuild(page('old'), page('new'))).toBe(false)
  })
})

describe('waitForDeploy', () => {
  it('returns at once when the build is already live', async () => {
    expect(await run([page('new')])).toMatchObject({ result: { live: true }, polls: 1, time: 0 })
  })

  it('polls through the old build and errors until the new one is live', async () => {
    const { result, polls, log } = await run([page('old'), new Error('HTTP\n502'), page('new')])
    expect(result).toEqual({ live: true })
    expect(polls).toBe(3)
    expect(log).toHaveBeenLastCalledWith('not live yet; last saw an error (HTTP 502)')
  })

  it('gives up at the timeout and says what it last saw', async () => {
    const { result, polls, time } = await run([page('old')])
    expect(result).toEqual({ live: false, lastSeen: 'a different build' })
    expect(polls).toBe(5)
    expect(time).toBe(60_000)
  })
})

describe('fetchIndex', () => {
  it("reads the site's root page", async () => {
    const fetchFn = vi.fn<Fetch>(async () => new Response(page('new')))
    expect(await fetchIndex(fetchFn, 'https://site.test')).toBe(page('new'))
    expect(fetchFn).toHaveBeenCalledWith('https://site.test/', expect.anything())
  })

  it('throws on an HTTP error', async () => {
    const fetchFn: Fetch = async () => new Response('', { status: 503 })
    await expect(fetchIndex(fetchFn, 'https://site.test')).rejects.toThrow('HTTP 503')
  })
})
