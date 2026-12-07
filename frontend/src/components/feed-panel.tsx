'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bell, Check, X } from 'lucide-react';
import { SideEmpty, SideError, SideLoading, StatusPill } from '@/components/side-page';
import { api, type FeedItem } from '@/lib/api';

export function FeedPanel({ userId }: { userId: string }) {
  const queryClient = useQueryClient();
  const feedKey = ['feed', userId];

  const feedQuery = useQuery({
    queryKey: feedKey,
    queryFn: () => api.getFeed(true),
    refetchInterval: 60_000,
  });
  const invalidate = () => Promise.all([
    queryClient.invalidateQueries({ queryKey: feedKey }),
    queryClient.invalidateQueries({ queryKey: ['feed-unread', userId] }),
  ]);
  const mutation = useMutation({
    mutationFn: (action: { kind: 'read' | 'dismiss'; id: string } | { kind: 'all' }) => {
      if (action.kind === 'all') return api.markAllFeedRead().then(() => undefined);
      return action.kind === 'read' ? api.markFeedRead(action.id) : api.dismissNotice(action.id);
    },
    onSuccess: invalidate,
  });

  const items = feedQuery.data?.items ?? [];
  const unread = feedQuery.data?.unread_count ?? 0;

  if (feedQuery.isPending) return <SideLoading label="Loading notices…" />;
  if (feedQuery.isError) return <SideError onRetry={() => void feedQuery.refetch()}>Couldn’t load your notices.</SideError>;

  return (
    <section aria-labelledby="notices-recent" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-3">
          <h2 id="notices-recent" className="side-section-title">Recent activity</h2>
          <StatusPill tone={unread ? 'good' : 'neutral'}>{unread ? `${unread} unread` : 'Caught up'}</StatusPill>
        </div>
        {unread > 0 && (
          <button type="button" className="side-button side-button-quiet" onClick={() => mutation.mutate({ kind: 'all' })} disabled={mutation.isPending}>
            <Check size={14} aria-hidden="true" /> Mark all read
          </button>
        )}
      </div>
      {mutation.isError && <SideError>That change didn’t go through. Try again.</SideError>}
      {items.length ? (
        <ul className="side-surface side-divider">
          {items.map((item) => (
            <FeedRow
              key={item.id}
              item={item}
              busy={mutation.isPending}
              onRead={() => mutation.mutate({ kind: 'read', id: item.id })}
              onDismiss={() => mutation.mutate({ kind: 'dismiss', id: item.id })}
            />
          ))}
        </ul>
      ) : <SideEmpty icon={Bell} title="All quiet" description="Briefings, useful nudges, and updates from Harvie will appear here." />}
    </section>
  );
}

const KIND_LABELS: Record<string, string> = {
  nudge: 'Noticed',
  briefing: 'Briefing',
  alert: 'Needs you',
  update: 'Update',
  task: 'Background work',
};

function FeedRow({ item, busy, onRead, onDismiss }: {
  item: FeedItem; busy: boolean; onRead: () => void; onDismiss: () => void;
}) {
  const when = item.created_at ? new Date(item.created_at) : null;
  const whenLabel = when && !Number.isNaN(when.getTime())
    ? when.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
    : '';
  return (
    <li className="grid grid-cols-[7px_minmax(0,1fr)] items-start gap-x-3 gap-y-2 rounded-[inherit] px-4 py-4 transition-colors hover:bg-white/[0.025] sm:grid-cols-[7px_minmax(0,1fr)_auto] sm:px-5">
      <span className={`mt-1.5 size-[6px] rounded-full ${item.read ? 'bg-zinc-700' : 'bg-[#bed9a4]'}`} aria-hidden="true" />
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-zinc-400">
          {KIND_LABELS[item.kind] ?? item.kind}
          {!item.read && <span className="sr-only">Unread</span>}
          {whenLabel && <time dateTime={item.created_at} className="before:mr-2 before:content-['·']">{whenLabel}</time>}
          {item.priority === 'high' && <span className="text-amber-200/85">High priority</span>}
        </p>
        <p className={`mt-1 text-sm font-medium wrap-break-word ${item.read ? 'text-zinc-300' : 'text-zinc-100'}`}>{item.title}</p>
        {item.body && <p className="mt-1 text-sm leading-6 wrap-break-word whitespace-pre-line text-zinc-400">{item.body}</p>}
      </div>
      <div className="col-start-2 flex flex-wrap gap-1 sm:col-start-auto">
        {!item.read && (
          <button type="button" className="side-button side-button-quiet" title="Mark read" aria-label={`Mark ${item.title} read`} onClick={onRead} disabled={busy}>
            <Check size={15} aria-hidden="true" /><span className="sm:sr-only">Mark read</span>
          </button>
        )}
        <button type="button" className="side-button side-button-quiet" title="Dismiss" aria-label={`Dismiss ${item.title}`} onClick={onDismiss} disabled={busy}>
          <X size={15} aria-hidden="true" /><span className="sm:sr-only">Dismiss</span>
        </button>
      </div>
    </li>
  );
}
