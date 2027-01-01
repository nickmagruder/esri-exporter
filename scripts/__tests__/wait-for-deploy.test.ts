import { describe, expect, it, vi } from 'vitest'
import {
  fetchApiCommit,
  fetchIndex,
  isSameBackend,
  isSameBuild,
  waitForApi,
  waitForDeploy,
  type Fetch,
} from '../wait-for-deploy-rules.ts'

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

const OLD = 'a'.repeat(40)
const NEW = 'b'.repeat(40)

describe('waitForApi', () => {
  async function runApi(commits: (string | null | Error)[], same: string[]) {
    let time = 0
    let poll = 0
    const log = vi.fn<(message: string) => void>()
    const result = await waitForApi({
      timeoutMs: 30_000,
      intervalMs: 15_000,
      getCommit: async () => {
        const commit = commits[Math.min(poll++, commits.length - 1)]
        if (commit instanceof Error) throw commit
        return commit
      },
      hasSameBackend: (commit) => same.includes(commit),
      now: () => time,
      sleep: async (ms) => {
        time += ms
      },
      log,
    })
    return { result, polls: poll, log }
  }

  it('passes at once on an older commit with the same backend', async () => {
    expect(await runApi([OLD], [OLD])).toMatchObject({ result: { live: true }, polls: 1 })
  })

  it('polls through an error and a different backend until the new one is live', async () => {
    const { result, polls } = await runApi([new Error('HTTP 502'), OLD, NEW], [NEW])
    expect(result).toEqual({ live: true })
    expect(polls).toBe(3)
  })

  it('gives up when the API never names a commit', async () => {
    expect((await runApi([null], [])).result).toEqual({ live: false, lastSeen: 'no commit' })
  })

  it('gives up when the backend stays different', async () => {
    expect((await runApi([OLD], [NEW])).result).toEqual({
      live: false,
      lastSeen: `commit ${OLD}, whose backend doesn't match`,
    })
  })
})

describe('fetchApiCommit', () => {
  const answer = (body: string, status = 200): Fetch =>
    vi.fn<Fetch>(async () => new Response(body, { status }))

  it('reads the commit from /api', async () => {
    const fetchFn = answer(JSON.stringify({ commit: NEW }))
    expect(await fetchApiCommit(fetchFn, 'https://site.test')).toBe(NEW)
    expect(fetchFn).toHaveBeenCalledWith('https://site.test/api', expect.anything())
  })

  it.each([{}, { commit: 'HEAD' }, { commit: '--output=x' }, { commit: 5 }])(
    'takes no commit from %j',
    async (body) => {
      expect(await fetchApiCommit(answer(JSON.stringify(body)), 'https://site.test')).toBeNull()
    }
  )

  it('throws on an HTTP error or a page that is not JSON', async () => {
    await expect(fetchApiCommit(answer('', 503), 'https://site.test')).rejects.toThrow('HTTP 503')
    await expect(fetchApiCommit(answer('<html>'), 'https://site.test')).rejects.toThrow()
  })
})

describe('isSameBackend', () => {
  /** A git that answers the diffs with `statuses` in turn and records every command. */
  function run(statuses: number[]) {
    const commands: string[] = []
    const same = isSameBackend((args) => {
      commands.push(args[0])
      return args[0] === 'diff' ? (statuses.shift() ?? null) : 0
    }, OLD)
    return { same, commands }
  }

  it.each([
    [0, true],
    [1, false],
  ])('answers from a diff that exits %i without fetching', (status, same) => {
    expect(run([status])).toEqual({ same, commands: ['diff'] })
  })

  it('fetches main for a commit the clone lacks, then compares again', () => {
    expect(run([128, 0])).toEqual({ same: true, commands: ['diff', 'fetch', 'diff'] })
  })

  it('says no when the commit is still unknown', () => {
    expect(run([128, 128]).same).toBe(false)
  })
})
