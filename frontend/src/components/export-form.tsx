import { useState, type FormEvent } from 'react';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { NativeSelect } from '@/components/ui/native-select';
import { MODES, type ExportRequest, type Mode } from '@/lib/sql-export';

const today = new Date().toISOString().slice(0, 10);
const startOfYear = `${new Date().getFullYear()}-01-01`;

export function ExportForm({
  onSubmit,
  isPending,
}: {
  onSubmit: (request: ExportRequest) => void;
  isPending: boolean;
}) {
  const [mode, setMode] = useState<Mode>('Pedestrian');
  const [startDate, setStartDate] = useState(startOfYear);
  const [endDate, setEndDate] = useState(today);
  const [dateError, setDateError] = useState('');

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    // The button stays focusable while an export runs, so ignore presses here.
    if (isPending) return;
    setDateError('');
    if (startDate > endDate) {
      setDateError('Start date must be before end date.');
      return;
    }
    onSubmit({ mode, startDate, endDate });
  };

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-4">
      <Field label="Mode">
        <NativeSelect id="mode" value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
          {MODES.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </NativeSelect>
      </Field>
      <div className="grid grid-cols-1 items-start gap-3 min-[360px]:grid-cols-2">
        <Field label="Start Date">
          <Input
            id="startDate"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            required
          />
        </Field>
        <Field label="End Date" error={dateError || undefined}>
          <Input
            id="endDate"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            required
          />
        </Field>
      </div>
      <Button type="submit" aria-disabled={isPending}>
        {isPending ? 'Fetching from WSDOT…' : 'Fetch from WSDOT & Download SQL'}
      </Button>
    </form>
  );
}
