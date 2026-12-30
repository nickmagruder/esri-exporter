import type { ComponentProps } from 'react';
import { cn } from '@/lib/utils';

function Textarea({ className, ...props }: ComponentProps<'textarea'>) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        'min-h-11 py-2 field-sizing-content w-full rounded-md border border-input bg-card px-3 text-[1rem] text-foreground placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive sm:text-base',
        className,
      )}
      {...props}
    />
  );
}

export { Textarea };
