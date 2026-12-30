import { useState, type FormEvent } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { StatusMessage } from '@/components/ui/status-message';
import { Textarea } from '@/components/ui/textarea';

interface FixJsonResult {
  fixed_json: string;
}

async function fixJson(malformedJson: string): Promise<FixJsonResult> {
  const response = await fetch('/api/fix-json', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ malformed_json: malformedJson }),
  });

  if (!response.ok) {
    const errorData = await response.json().catch(() => ({
      error: `HTTP ${response.status}: ${response.statusText}`,
    }));
    throw new Error(errorData.error || `HTTP ${response.status}`);
  }

  return response.json();
}

export function FixJsonPanel() {
  const [isOpen, setIsOpen] = useState(false);
  const [input, setInput] = useState('');
  const fix = useMutation<FixJsonResult, Error, string>({ mutationFn: fixJson });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (fix.isPending || !input.trim()) return;
    fix.mutate(input);
  };

  return (
    <div className="flex flex-col items-start gap-3 border-t border-border pt-4">
      <Button variant="ghost" aria-expanded={isOpen} onClick={() => setIsOpen(!isOpen)}>
        <span aria-hidden="true">{isOpen ? '▼' : '▶'}</span>
        Debug: Fix Raw JSON
      </Button>

      {isOpen && (
        <form onSubmit={handleSubmit} className="flex w-full flex-col gap-3">
          <Field label="Paste malformed JSON:">
            <Textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Paste your malformed JSON here..."
              className="max-h-80 min-h-28 overflow-auto"
              rows={4}
            />
          </Field>
          <Button type="submit" variant="ghost" aria-disabled={fix.isPending}>
            {fix.isPending ? 'Fixing JSON…' : 'Fix JSON'}
          </Button>
          <p role="status" className="sr-only">
            {fix.isSuccess ? 'JSON fixed.' : ''}
          </p>
          {fix.isError && <StatusMessage tone="error">{fix.error.message}</StatusMessage>}
          {fix.data && (
            <>
              <Field label="Fixed JSON:">
                <Textarea
                  value={fix.data.fixed_json}
                  readOnly
                  className="max-h-80 min-h-44 overflow-auto font-mono"
                  rows={8}
                />
              </Field>
              <Button
                variant="ghost"
                onClick={() => void navigator.clipboard.writeText(fix.data.fixed_json)}
              >
                Copy to Clipboard
              </Button>
            </>
          )}
        </form>
      )}
    </div>
  );
}
