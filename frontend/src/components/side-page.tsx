'use client';

import { ArrowLeft, type LucideIcon } from 'lucide-react';
import { useEffect, useRef, type ReactNode } from 'react';

export function SidePage({ title, description, area, icon: Icon, onBack, children }: {
  title: string;
  description: string;
  area: string;
  icon: LucideIcon;
  onBack: () => void;
  children: ReactNode;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, []);

  return (
    <section className="side-stage" aria-labelledby="side-title">
      <div className="side-column">
        <header className="side-header">
          <div className="flex items-center justify-between gap-3">
            <div className="side-breadcrumb"><Icon size={16} aria-hidden="true" /> {area}</div>
            <button type="button" className="side-button side-button-quiet" onClick={onBack}>
              <ArrowLeft size={15} aria-hidden="true" /> Workspace
            </button>
          </div>
          <h1 id="side-title" ref={heading} tabIndex={-1}>{title}</h1>
          <p>{description}</p>
        </header>
        {children}
      </div>
    </section>
  );
}

export function StatusPill({ children, tone = 'neutral' }: {
  children: ReactNode;
  tone?: 'neutral' | 'good' | 'warning' | 'error';
}) {
  return <span className="side-pill" data-tone={tone}>{children}</span>;
}

export function SideEmpty({ icon: Icon, title, description, action }: {
  icon: LucideIcon;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="side-surface side-empty">
      <span className="side-symbol"><Icon size={19} aria-hidden="true" /></span>
      <p className="text-sm font-medium text-zinc-100">{title}</p>
      <p className="max-w-sm text-sm leading-6 text-zinc-400">{description}</p>
      {action}
    </div>
  );
}

export function SideLoading({ label }: { label: string }) {
  return <p role="status" className="side-surface px-5 py-8 text-sm text-zinc-400">{label}</p>;
}

export function SideError({ children, onRetry }: { children: ReactNode; onRetry?: () => void }) {
  return (
    <div role="alert" className="side-surface flex flex-wrap items-center justify-between gap-3 px-5 py-4">
      <p className="text-sm text-rose-300">{children}</p>
      {onRetry && <button type="button" className="side-button" onClick={onRetry}>Try again</button>}
    </div>
  );
}
