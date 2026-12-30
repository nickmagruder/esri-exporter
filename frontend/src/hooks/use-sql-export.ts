import { useRef, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import {
  downloadFile,
  readRecordCount,
  requestSqlFile,
  sqlFileName,
  type ExportRequest,
} from '@/lib/sql-export';

export type ExportOutcome = { id: number; finishedAt: Date; request: ExportRequest } & (
  | { ok: true; fileName: string; bytes: number; records: number | null }
  | { ok: false; message: string }
);

interface SqlExport {
  /** Does nothing while an export is running. */
  start: (request: ExportRequest) => void;
  isPending: boolean;
  /** Newest first, in memory only. */
  exports: ExportOutcome[];
}

export function useSqlExport(): SqlExport {
  const [exports, setExports] = useState<ExportOutcome[]>([]);
  // isPending changes only on the next render, so it can't stop a second submit
  // in the same tick.
  const isRunning = useRef(false);

  const { mutate, isPending } = useMutation({
    mutationFn: async (request: ExportRequest) => {
      const file = await requestSqlFile(request);
      const fileName = sqlFileName(request);
      // Download first, so reading the count can't hold it up.
      downloadFile(file, fileName);
      return { fileName, bytes: file.size, records: await readRecordCount(file) };
    },
    onSuccess: (result, request) => {
      const finishedAt = new Date();
      setExports((previous) => [
        { id: previous.length + 1, finishedAt, request, ok: true, ...result },
        ...previous,
      ]);
    },
    onError: (error, request) => {
      const finishedAt = new Date();
      setExports((previous) => [
        { id: previous.length + 1, finishedAt, request, ok: false, message: error.message },
        ...previous,
      ]);
    },
    onSettled: () => {
      isRunning.current = false;
    },
  });

  const start = (request: ExportRequest) => {
    if (isRunning.current) return;
    isRunning.current = true;
    mutate(request);
  };

  return { start, isPending, exports };
}
