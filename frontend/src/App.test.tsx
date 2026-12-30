import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import App from './App';

const SUBMIT = 'Fetch from WSDOT & Download SQL';

const fetchMock = vi.fn<typeof fetch>();
// jsdom can't download, so record the clicked link instead.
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

function renderApp() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

type User = ReturnType<typeof renderApp>;

async function setDate(user: User, label: string, date: string) {
  const input = screen.getByLabelText(label);
  await user.clear(input);
  await user.type(input, date);
}

async function submitExport(user: User, start = '2026-01-01', end = '2026-01-31') {
  await user.selectOptions(screen.getByRole('combobox', { name: 'Mode' }), 'Bicyclist');
  await setDate(user, 'Start Date', start);
  await setDate(user, 'End Date', end);
  await user.click(screen.getByRole('button', { name: SUBMIT }));
}

const sqlResponse = () => new Response('-- Records: 1\n');

function expectOnePost(url: string, body: unknown) {
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [calledUrl, init] = fetchMock.mock.calls[0];
  expect(calledUrl).toBe(url);
  expect(init?.method).toBe('POST');
  expect(JSON.parse(String(init?.body))).toEqual(body);
}

test('sends the chosen mode and dates', async () => {
  fetchMock.mockResolvedValue(sqlResponse());
  const user = renderApp();
  await submitExport(user);
  await waitFor(() => {
    expectOnePost('/api/fetch-and-generate-sql', {
      mode: 'Bicyclist',
      start_date: '20260101',
      end_date: '20260131',
    });
  });
});

test('names the download', async () => {
  fetchMock.mockResolvedValue(sqlResponse());
  const user = renderApp();
  await submitExport(user);
  await waitFor(() => expect(linkClick).toHaveBeenCalledTimes(1));
  expect(linkClick.mock.contexts[0]).toHaveProperty(
    'download',
    'crashmap_bicyclist_20260101_20260131.sql',
  );
});

test('reports success', async () => {
  fetchMock.mockResolvedValue(sqlResponse());
  const user = renderApp();
  await submitExport(user);
  expect(await screen.findByText('SQL file downloaded successfully.')).toBeVisible();
});

test("shows the server's error", async () => {
  fetchMock.mockResolvedValue(Response.json({ error: 'WSDOT failed' }, { status: 502 }));
  const user = renderApp();
  await submitExport(user);
  expect(await screen.findAllByText('WSDOT failed')).not.toHaveLength(0);
});

test("shows the HTTP status when the error isn't JSON", async () => {
  fetchMock.mockResolvedValue(
    new Response('<html><body>Gateway Timeout</body></html>', {
      status: 504,
      statusText: 'Gateway Timeout',
    }),
  );
  const user = renderApp();
  await submitExport(user);
  expect(await screen.findAllByText(/^HTTP 504/)).not.toHaveLength(0);
});

test('rejects a start date after the end date', async () => {
  fetchMock.mockResolvedValue(sqlResponse());
  const user = renderApp();
  await submitExport(user, '2026-02-01', '2026-01-31');
  expect(await screen.findAllByText('Start date must be before end date.')).not.toHaveLength(0);
  expect(fetchMock).not.toHaveBeenCalled();
});

test('accepts equal dates', async () => {
  fetchMock.mockResolvedValue(sqlResponse());
  const user = renderApp();
  await submitExport(user, '2026-01-15', '2026-01-15');
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
});

test('shows progress', async () => {
  let respond: (response: Response) => void = () => {};
  fetchMock.mockReturnValue(
    new Promise<Response>((resolve) => {
      respond = resolve;
    }),
  );
  const user = renderApp();
  await submitExport(user);
  expect(await screen.findByRole('button', { name: 'Fetching from WSDOT…' })).toBeVisible();
  respond(sqlResponse());
  expect(await screen.findByRole('button', { name: SUBMIT })).toBeVisible();
});

test('fixes JSON', async () => {
  const fixedJson = '{\n  "a": 1\n}';
  fetchMock.mockResolvedValue(Response.json({ fixed_json: fixedJson }));
  const user = renderApp();
  await user.click(screen.getByRole('button', { name: /Debug: Fix Raw JSON/ }));
  await user.click(screen.getByRole('textbox', { name: 'Paste malformed JSON:' }));
  await user.paste('{a:1}');
  await user.click(screen.getByRole('button', { name: 'Fix JSON' }));
  // The result's textbox has no accessible name yet, so look at every one.
  await waitFor(() => {
    const boxes = screen.getAllByRole<HTMLTextAreaElement>('textbox');
    expect(boxes.map((box) => box.value)).toContain(fixedJson);
  });
  expectOnePost('/api/fix-json', { malformed_json: '{a:1}' });
});

test('ignores empty JSON', async () => {
  fetchMock.mockResolvedValue(Response.json({ fixed_json: '' }));
  const user = renderApp();
  await user.click(screen.getByRole('button', { name: /Debug: Fix Raw JSON/ }));
  await user.click(screen.getByRole('button', { name: 'Fix JSON' }));
  expect(fetchMock).not.toHaveBeenCalled();
});

test('sends one request when submitted twice at once', async () => {
  fetchMock.mockReturnValue(new Promise<Response>(() => {}));
  renderApp();
  const form = screen.getByRole<HTMLButtonElement>('button', { name: SUBMIT }).form!;
  await act(async () => {
    form.requestSubmit();
    form.requestSubmit();
  });
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

test('a second Enter during an export sends nothing and keeps focus', async () => {
  fetchMock.mockReturnValue(new Promise<Response>(() => {}));
  const user = renderApp();
  const button = screen.getByRole('button', { name: SUBMIT });
  button.focus();
  await user.keyboard('{Enter}{Enter}');
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(button).toHaveFocus();
  expect(button).toHaveAttribute('aria-disabled', 'true');
});

test('the date error belongs to End Date', async () => {
  const user = renderApp();
  await submitExport(user, '2026-02-01', '2026-01-01');
  const endDate = screen.getByLabelText('End Date');
  expect(endDate).toHaveAccessibleDescription('Start date must be before end date.');
  expect(endDate).toBeInvalid();
});

test('the debug button says whether it is open', async () => {
  const user = renderApp();
  const toggle = screen.getByRole('button', { name: /Debug: Fix Raw JSON/ });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await user.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
});

test('the fixed JSON has a label', async () => {
  fetchMock.mockResolvedValue(Response.json({ fixed_json: '{}' }));
  const user = renderApp();
  await user.click(screen.getByRole('button', { name: /Debug: Fix Raw JSON/ }));
  await user.click(screen.getByRole('textbox', { name: 'Paste malformed JSON:' }));
  await user.paste('{a:1}');
  await user.click(screen.getByRole('button', { name: 'Fix JSON' }));
  expect(await screen.findByRole('textbox', { name: 'Fixed JSON:' })).toHaveAttribute('readonly');
});

test('announces a successful JSON fix', async () => {
  fetchMock.mockResolvedValue(Response.json({ fixed_json: '{"a":1}' }));
  const user = renderApp();
  await user.click(screen.getByRole('button', { name: /Debug: Fix Raw JSON/ }));
  // The live region has to be there before its text changes.
  const before = screen.getAllByRole('status');
  await user.click(screen.getByRole('textbox', { name: 'Paste malformed JSON:' }));
  await user.paste('{a:1}');
  await user.click(screen.getByRole('button', { name: 'Fix JSON' }));
  const message = await screen.findByText('JSON fixed.');
  expect(before).toContain(message);
});

const SUCCESS = 'SQL file downloaded successfully.';
const resultRegion = () => within(screen.getByRole('region', { name: 'Result' }));
const logItems = () =>
  within(screen.getByRole('region', { name: 'Log (this visit)' })).queryAllByRole('listitem');
const failure = () => Response.json({ error: 'WSDOT failed' }, { status: 502 });

async function exportAgain(user: User) {
  await user.click(screen.getByRole('button', { name: SUBMIT }));
}

test('starts empty', () => {
  renderApp();
  expect(screen.getByRole('status')).toHaveTextContent('Nothing fetched yet.');
  expect(screen.queryByRole('list')).not.toBeInTheDocument();
});

test('describes the file', async () => {
  fetchMock.mockResolvedValue(new Response('-- Records: 1234\n'));
  const user = renderApp();
  await submitExport(user);
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(SUCCESS));
  const result = resultRegion();
  expect(result.getByText('1,234 records')).toBeVisible();
  expect(result.getByText('crashmap_bicyclist_20260101_20260131.sql')).toBeVisible();
  expect(result.getByText('17 B')).toBeVisible();
  expect(result.getByText('Bicyclist')).toBeVisible();
  expect(result.getByText('2026-01-01 to 2026-01-31')).toBeVisible();
});

test('shows an empty date range', async () => {
  fetchMock.mockResolvedValue(new Response('-- Records: 0\n'));
  const user = renderApp();
  await submitExport(user);
  expect(await resultRegion().findByText('0 records')).toBeVisible();
});

test('leaves out an unknown count', async () => {
  fetchMock.mockResolvedValue(new Response('-- CrashMap Data Import\n'));
  const user = renderApp();
  await submitExport(user);
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(SUCCESS));
  expect(linkClick).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/records?\b/)).not.toBeInTheDocument();
});

test('a failure after a success keeps only the log', async () => {
  fetchMock.mockResolvedValueOnce(sqlResponse()).mockResolvedValueOnce(failure());
  const user = renderApp();
  await submitExport(user);
  await screen.findByText(SUCCESS);
  await exportAgain(user);
  expect(await screen.findByRole('alert')).toHaveTextContent('WSDOT failed');
  expect(screen.getByRole('status')).toHaveTextContent(/^$/);
  const result = resultRegion();
  expect(result.getByText('Bicyclist')).toBeVisible();
  expect(result.getByText('2026-01-01 to 2026-01-31')).toBeVisible();
  expect(result.queryByText(/\.sql$/)).not.toBeInTheDocument();
  expect(result.queryByText(/\d B$/)).not.toBeInTheDocument();
  expect(logItems()).toHaveLength(2);
  expect(logItems()[0]).toHaveTextContent('WSDOT failed');
  expect(logItems()[1]).toHaveTextContent('1 record');
});

test('keeps the result when the form changes', async () => {
  fetchMock.mockResolvedValue(sqlResponse());
  const user = renderApp();
  await submitExport(user);
  await screen.findByText(SUCCESS);
  await user.selectOptions(screen.getByRole('combobox', { name: 'Mode' }), 'Pedestrian');
  expect(resultRegion().getByText('Bicyclist')).toBeVisible();
});

test('logs nothing for a date error', async () => {
  fetchMock.mockResolvedValue(sqlResponse());
  const user = renderApp();
  await submitExport(user);
  await screen.findByText(SUCCESS);
  await submitExport(user, '2026-02-01', '2026-01-01');
  expect(logItems()).toHaveLength(1);
});

async function expectNoViolations() {
  // jsdom has no layout or canvas, so contrast is checked in a real browser.
  const { violations } = await axe.run(document.body, {
    rules: { 'color-contrast': { enabled: false } },
  });
  expect(violations).toEqual([]);
}

test('has no axe violations when idle or debugging', async () => {
  const user = renderApp();
  await expectNoViolations();
  await user.click(screen.getByRole('button', { name: /Debug: Fix Raw JSON/ }));
  await expectNoViolations();
});

test('has no axe violations after a success or a failure', async () => {
  fetchMock.mockResolvedValueOnce(sqlResponse()).mockResolvedValueOnce(failure());
  const user = renderApp();
  await submitExport(user);
  await screen.findByText(SUCCESS);
  await expectNoViolations();
  await exportAgain(user);
  await screen.findByRole('alert');
  await expectNoViolations();
});
