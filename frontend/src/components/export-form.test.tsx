import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { ExportRequest } from '@/lib/sql-export';
import { ExportForm } from './export-form';

const onSubmit = vi.fn<(request: ExportRequest) => void>();

beforeEach(() => {
  onSubmit.mockReset();
  vi.stubEnv('TZ', 'America/Los_Angeles');
  // Only the clock is faked, so user-event's own timers still run.
  vi.useFakeTimers({ toFake: ['Date'] });
  // 9:30 PM on March 9 in Seattle, already March 10 in UTC.
  vi.setSystemTime('2026-03-10T04:30:00Z');
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

function renderForm() {
  render(<ExportForm onSubmit={onSubmit} isPending={false} />);
  return { user: userEvent.setup(), endDate: screen.getByLabelText('End Date') };
}

const passMidnight = () => vi.setSystemTime('2026-03-10T07:30:00Z');

const submit = (user: ReturnType<typeof userEvent.setup>) =>
  user.click(screen.getByRole('button', { name: /^Fetch from WSDOT/ }));

test('End Date defaults to the local date, not the UTC date', async () => {
  const { user, endDate } = renderForm();
  expect(endDate).toHaveValue('2026-03-09');
  await submit(user);
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ endDate: '2026-03-09' }));
});

test('an untouched End Date submits the new day after midnight', async () => {
  const { user } = renderForm();
  passMidnight();
  await submit(user);
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ endDate: '2026-03-10' }));
});

test.each([
  ['the window gets focus', () => fireEvent.focus(window)],
  ['the tab becomes visible', () => fireEvent(document, new Event('visibilitychange'))],
])('an untouched End Date shows the new day when %s', (_, comeBack) => {
  const { endDate } = renderForm();
  passMidnight();
  comeBack();
  expect(endDate).toHaveValue('2026-03-10');
});

test('a picked End Date is kept after midnight', async () => {
  const { user, endDate } = renderForm();
  // The field has to change to count as picked; it may end on the default day again.
  await user.clear(endDate);
  await user.type(endDate, '2026-03-09');
  passMidnight();
  fireEvent.focus(window);
  expect(endDate).toHaveValue('2026-03-09');
  await submit(user);
  expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ endDate: '2026-03-09' }));
});

// A screen reader reads an alert when it appears, so a repeated error needs a new element.
test('pressing again with the same bad dates puts the date error up afresh', async () => {
  const { user, endDate } = renderForm();
  fireEvent.change(endDate, { target: { value: '2025-12-31' } });
  await submit(user);
  const first = screen.getByRole('alert');

  await submit(user);

  const second = screen.getByRole('alert');
  expect(second).not.toBe(first);
  expect(second).toHaveTextContent('Start date must be before end date.');
  expect(onSubmit).not.toHaveBeenCalled();
});
