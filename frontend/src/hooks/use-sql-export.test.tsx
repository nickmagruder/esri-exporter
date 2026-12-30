import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { useSqlExport } from './use-sql-export';

const request = { mode: 'Pedestrian', startDate: '2026-01-01', endDate: '2026-01-31' } as const;

const fetchMock = vi.fn<typeof fetch>();
const linkClick = vi.spyOn(HTMLElement.prototype, 'click');

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  linkClick.mockReset();
  linkClick.mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderExport() {
  const client = new QueryClient();
  return renderHook(() => useSqlExport(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  }).result;
}

test('keeps every export, newest first', async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ error: 'WSDOT failed' }, { status: 502 }));
  fetchMock.mockResolvedValueOnce(new Response('-- Records: 12\n'));
  const result = renderExport();

  act(() => result.current.start(request));
  await waitFor(() => expect(result.current.exports).toHaveLength(1));
  await waitFor(() => expect(result.current.isPending).toBe(false));
  act(() => result.current.start(request));
  await waitFor(() => expect(result.current.exports).toHaveLength(2));

  expect(result.current.exports).toEqual([
    {
      id: 2,
      finishedAt: expect.any(Date),
      request,
      ok: true,
      fileName: 'crashmap_pedestrian_20260101_20260131.sql',
      bytes: 15,
      records: 12,
    },
    { id: 1, finishedAt: expect.any(Date), request, ok: false, message: 'WSDOT failed' },
  ]);
});

test('downloads a file that has no record count', async () => {
  fetchMock.mockResolvedValue(new Response('-- CrashMap Data Import\n'));
  const result = renderExport();
  act(() => result.current.start(request));
  await waitFor(() => expect(result.current.exports).toHaveLength(1));
  expect(result.current.exports[0]).toMatchObject({ ok: true, records: null });
  expect(linkClick).toHaveBeenCalledTimes(1);
});
