import type { ComponentProps } from 'react';
import { cn } from '@/lib/utils';

function NativeSelect({ className, ...props }: ComponentProps<'select'>) {
  return (
    <select
      data-slot="native-select"
      className={cn(
        'min-h-11 w-full rounded-md border border-input bg-card px-3 text-[1rem] text-foreground placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive sm:text-base',
        className,
      )}
      {...props}
    />
  );
}

export { NativeSelect };
