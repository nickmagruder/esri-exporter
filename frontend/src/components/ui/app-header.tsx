import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/** Plain anchors, so it works with any router or none. */
function AppHeader({
  brand,
  links = [],
  children,
  className,
}: {
  brand: ReactNode;
  links?: { label: string; href: string; current?: boolean }[];
  children?: ReactNode;
  className?: string;
}) {
  return (
    <header
      data-slot="app-header"
      className={cn(
        'flex min-w-0 flex-wrap items-center gap-x-6 gap-y-2 border-b border-border px-4 py-2 sm:px-8',
        className,
      )}
    >
      <div className="min-w-0 font-semibold wrap-anywhere">{brand}</div>
      {links.length > 0 && (
        <nav aria-label="Main" className="min-w-0">
          <ul className="flex flex-wrap gap-x-4">
            {links.map((link) => (
              <li key={link.href} className="min-w-0">
                <a
                  href={link.href}
                  aria-current={link.current ? 'page' : undefined}
                  className="inline-flex min-h-11 items-center wrap-anywhere text-muted-foreground hover:text-foreground aria-[current=page]:text-primary aria-[current=page]:underline aria-[current=page]:underline-offset-4"
                >
                  {link.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
      )}
      {children && <div className="ml-auto flex items-center gap-2">{children}</div>}
    </header>
  );
}

export { AppHeader };
