import { ExportForm } from '@/components/export-form';
import { FixJsonPanel } from '@/components/fix-json-panel';
import { AppHeader } from '@/components/ui/app-header';
import { ColorModeToggle } from '@/components/ui/color-mode-toggle';
import { StatusMessage } from '@/components/ui/status-message';
import { useSqlExport } from '@/hooks/use-sql-export';

function App() {
  const { start, isPending, exports } = useSqlExport();
  // The last result disappears while a new export runs.
  const result = isPending ? undefined : exports[0];

  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-10 focus:inline-flex focus:min-h-11 focus:items-center focus:rounded-md focus:border focus:border-input focus:bg-card focus:px-4"
      >
        Skip to content
      </a>
      <AppHeader brand="ESRI Exporter">
        <ColorModeToggle />
      </AppHeader>
      <main id="main" tabIndex={-1} className="px-4 py-4 sm:px-8 sm:py-6">
        <h1 className="text-xl font-semibold">ESRI Exporter</h1>
        <p className="mt-1 text-muted-foreground">
          Fetch crash data from WSDOT and generate a SQL file for CrashMap import.
        </p>
        <div className="mt-5 grid gap-6 lg:grid-cols-[24rem_minmax(0,1fr)]">
          <div className="flex min-w-0 flex-col gap-6">
            <ExportForm onSubmit={start} isPending={isPending} />
            <FixJsonPanel />
          </div>
          <div className="flex min-w-0 flex-col gap-4">
            {result?.ok === false && <StatusMessage tone="error">{result.message}</StatusMessage>}
            {result?.ok && (
              <StatusMessage tone="success">SQL file downloaded successfully.</StatusMessage>
            )}
          </div>
        </div>
      </main>
    </>
  );
}

export default App;
