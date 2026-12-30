export const MODES = ['Pedestrian', 'Bicyclist'] as const;
export type Mode = (typeof MODES)[number];

export interface ExportRequest {
  mode: Mode;
  /** YYYY-MM-DD */
  startDate: string;
  /** YYYY-MM-DD */
  endDate: string;
}

/** The API takes dates as YYYYMMDD, and file names use the same form. */
const compactDate = (date: string) => date.replace(/-/g, '');

export function sqlFileName({ mode, startDate, endDate }: ExportRequest): string {
  return `crashmap_${mode.toLowerCase()}_${compactDate(startDate)}_${compactDate(endDate)}.sql`;
}

/** Asks the API for the SQL file. Throws with the message to show when it fails. */
export async function requestSqlFile({ mode, startDate, endDate }: ExportRequest): Promise<Blob> {
  const response = await fetch('/api/fetch-and-generate-sql', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      mode,
      start_date: compactDate(startDate),
      end_date: compactDate(endDate),
    }),
  });

  if (!response.ok) {
    const errorData = await response.json().catch(() => ({
      error: `HTTP ${response.status}: ${response.statusText}`,
    }));
    throw new Error(errorData.error || `HTTP ${response.status}`);
  }

  return response.blob();
}

export function formatBytes(bytes: number): string {
  if (bytes < 1_000) return `${bytes} B`;
  if (bytes < 1_000_000) return `${(bytes / 1_000).toFixed(1)} KB`;
  return `${(bytes / 1_000_000).toFixed(1)} MB`;
}

export function downloadFile(file: Blob, fileName: string): void {
  const url = URL.createObjectURL(file);
  const a = document.createElement('a');
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/**
 * Reads the count from the `-- Records:` line in the file's header, because the
 * API returns only the file. The header fits in the first 1 KB. Gives null when
 * the count is missing or the file can't be read.
 */
export async function readRecordCount(file: Blob): Promise<number | null> {
  try {
    const header = await file.slice(0, 1024).text();
    const count = /^-- Records: (\d+)\r?$/m.exec(header)?.[1];
    return count === undefined ? null : Number(count);
  } catch {
    return null;
  }
}
