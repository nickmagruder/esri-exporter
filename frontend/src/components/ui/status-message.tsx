import type { ComponentProps } from 'react';
import { cn } from '@/lib/utils';

const tones = {
  info: { box: 'border-input', path: 'M8 7v4.5M8 4.5v.5' },
  success: { box: 'border-primary', path: 'M4 8.5l2.8 2.8L12 5.5' },
  error: { box: 'border-destructive text-destructive', path: 'M8 4v5M8 11v.5' },
};

/**
 * A polite status, or an alert when `tone` is "error". Screen readers may miss a
 * status that mounts with its text: keep it mounted and change its children.
 */
function StatusMessage({
  className,
  tone = 'info',
  children,
  ...props
}: ComponentProps<'div'> & { tone?: keyof typeof tones }) {
  return (
    <div
      data-slot="status-message"
      role={tone === 'error' ? 'alert' : 'status'}
      className={cn(
        'flex items-start gap-2 rounded-lg border bg-card px-3 py-2 text-base',
        tones[tone].box,
        className,
      )}
      {...props}
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 16 16"
        className="mt-1 size-4 shrink-0 fill-none stroke-current stroke-2"
      >
        <path d={tones[tone].path} />
      </svg>
      <div className="min-w-0 wrap-anywhere">{children}</div>
    </div>
  );
}

export { StatusMessage };
