'use client';

import { useQuery } from '@tanstack/react-query';
import { Brain, Info } from 'lucide-react';
import { SideEmpty, SideError, SideLoading } from '@/components/side-page';
import { api } from '@/lib/api';

export function MemoryPanel({ userId }: { userId: string }) {
  const query = useQuery({ queryKey: ['memory', userId], queryFn: api.getMemories });
  if (query.isPending) return <SideLoading label="Loading memory…" />;
  if (query.isError) return <SideError onRetry={() => void query.refetch()}>Couldn’t load your memory.</SideError>;

  return (
    <section aria-labelledby="memory-facts" className="space-y-3">
      <h2 id="memory-facts" className="side-section-title">Saved facts</h2>
      {query.data.memories.length ? (
        <ul className="side-surface side-divider">
          {query.data.memories.map((entry) => (
            <li key={entry.id} className="px-4 py-4 sm:px-5">
              <p className="text-xs capitalize text-zinc-400">{entry.category}</p>
              <p className="mt-1 text-sm leading-6 wrap-break-word text-zinc-200">{entry.fact}</p>
            </li>
          ))}
        </ul>
      ) : <SideEmpty icon={Brain} title="Nothing saved yet" description="As Harvie learns your preferences, they’ll appear here." />}
      <p className="flex items-start gap-2 text-xs leading-5 text-zinc-400">
        <Info size={14} className="mt-0.5 shrink-0" aria-hidden="true" /> Ask Harvie to update or forget a saved fact at any time.
      </p>
    </section>
  );
}
