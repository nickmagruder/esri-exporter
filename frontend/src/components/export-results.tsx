import { Card } from '@/components/ui/card';
import { StatusMessage } from '@/components/ui/status-message';
import type { ExportOutcome } from '@/hooks/use-sql-export';
import { formatBytes, type ExportRequest } from '@/lib/sql-export';

const dateRange = ({ startDate, endDate }: ExportRequest) => `${startDate} to ${endDate}`;

const recordCount = (records: number) =>
  `${records.toLocaleString('en-US')} ${records === 1 ? 'record' : 'records'}`;

function statusText(result: ExportOutcome | undefined, isPending: boolean) {
  if (isPending) return 'Fetching from WSDOT…';
  if (!result) return 'Nothing fetched yet.';
  return result.ok ? 'SQL file downloaded successfully.' : '';
}

/** The latest export's mode and date range, plus its file when it succeeded. */
function ResultDetails({ result }: { result: ExportOutcome }) {
  const rows: [string, string][] = [
    ['Mode', result.request.mode],
    ['Date range', dateRange(result.request)],
  ];
  if (result.ok) {
    if (result.records !== null) rows.push(['Count', recordCount(result.records)]);
    rows.push(['File', result.fileName], ['Size', formatBytes(result.bytes)]);
  }
  return (
    <dl className="mt-3 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1">
      {rows.map(([term, detail]) => (
        <div key={term} className="contents">
          <dt className="text-muted-foreground">{term}</dt>
          <dd className="wrap-anywhere">{detail}</dd>
        </div>
      ))}
    </dl>
  );
}

function logLine({ finishedAt, request, ...outcome }: ExportOutcome) {
  const parts = [finishedAt.toLocaleTimeString(), request.mode, dateRange(request)];
  if (!outcome.ok) parts.push(outcome.message);
  else if (outcome.records !== null) parts.push(recordCount(outcome.records));
  return parts.join(' · ');
}

export function ExportResults({
  exports,
  isPending,
}: {
  exports: ExportOutcome[];
  isPending: boolean;
}) {
  const latest = exports[0];
  // The last result disappears while a new export runs.
  const result = isPending ? undefined : latest;
  const status = statusText(result, isPending);

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <section aria-labelledby="result-heading">
        <Card>
          <h2 id="result-heading" className="mb-3 text-lg font-semibold">
            Result
          </h2>
          {/* Stays mounted, so screen readers announce each change of text. */}
          <StatusMessage
            tone={result?.ok ? 'success' : 'info'}
            className={status ? undefined : 'sr-only'}
          >
            {status}
          </StatusMessage>
          {result?.ok === false && <StatusMessage tone="error">{result.message}</StatusMessage>}
          {result && <ResultDetails result={result} />}
        </Card>
      </section>
      <section aria-labelledby="log-heading">
        <Card>
          <h2 id="log-heading" className="mb-3 text-lg font-semibold">
            Log (this visit)
          </h2>
          {exports.length === 0 ? (
            <p className="text-muted-foreground">No exports yet.</p>
          ) : (
            <ol className="flex flex-col gap-2">
              {exports.map((entry) => (
                <li key={entry.id} className="wrap-anywhere">
                  {logLine(entry)}
                </li>
              ))}
            </ol>
          )}
        </Card>
      </section>
    </div>
  );
}
