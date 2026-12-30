import type { ComponentProps } from 'react';
import { cn } from '@/lib/utils';

function Card({ className, ...props }: ComponentProps<'div'>) {
  return (
    <div
      data-slot="card"
      className={cn(
        'min-w-0 rounded-lg border border-border bg-card p-4 wrap-anywhere text-card-foreground',
        className,
      )}
      {...props}
    />
  );
}

export { Card };
