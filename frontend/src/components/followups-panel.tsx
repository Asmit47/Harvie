'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Clock3, X } from 'lucide-react';
import { SideEmpty, SideError, SideLoading, StatusPill } from '@/components/side-page';
import { api, type OpenLoop, type WorkTask } from '@/lib/api';

export function FollowupsPanel({ userId }: { userId: string }) {
  const queryClient = useQueryClient();
  const queryKey = ['open-loops', userId];
  const taskKey = ['tasks', userId];
  const loopsQuery = useQuery({ queryKey, queryFn: api.getOpenLoops });
  const tasksQuery = useQuery({ queryKey: taskKey, queryFn: () => api.getTasks(true), refetchInterval: 30_000 });
  const completeMutation = useMutation({
    mutationFn: api.completeOpenLoop,
    onSuccess: () => queryClient.invalidateQueries({ queryKey }),
  });
  const cancelMutation = useMutation({
    mutationFn: api.cancelTask,
    onSuccess: () => Promise.all([
      queryClient.invalidateQueries({ queryKey: taskKey }),
      queryClient.invalidateQueries({ queryKey: ['feed', userId] }),
      queryClient.invalidateQueries({ queryKey: ['feed-unread', userId] }),
    ]),
  });
  const loops = loopsQuery.data?.open_loops ?? [];
  const tasks = tasksQuery.data ?? [];
  const active = tasks.filter((task) => ['queued', 'running', 'waiting_approval'].includes(task.status));

  return (
    <div className="space-y-8">
      <section aria-labelledby="background-title" className="space-y-3">
        <div className="flex items-center gap-3">
          <h2 id="background-title" className="side-section-title">Background work</h2>
          {tasksQuery.isSuccess && <StatusPill tone={active.length ? 'good' : 'neutral'}>{active.length} active</StatusPill>}
        </div>
        {cancelMutation.isError && <SideError>Couldn’t cancel that task. Try again.</SideError>}
        {tasksQuery.isPending ? <SideLoading label="Loading tasks…" />
          : tasksQuery.isError ? <SideError onRetry={() => void tasksQuery.refetch()}>Couldn’t load your tasks.</SideError>
            : tasks.length ? (
              <ul className="side-surface side-divider">
                {[...active, ...tasks.filter((task) => !active.includes(task))].map((task) => (
                  <TaskRow key={task.id} task={task} busy={cancelMutation.isPending} onCancel={() => cancelMutation.mutate(task.id)} />
                ))}
              </ul>
            ) : <SideEmpty icon={Clock3} title="Nothing in flight" description="Work you hand off to Harvie will appear here, along with its progress." />}
      </section>
      <section aria-labelledby="followups-title" className="space-y-3">
        <h2 id="followups-title" className="side-section-title">Follow-ups</h2>
        {completeMutation.isError && <SideError>Couldn’t complete that follow-up. Try again.</SideError>}
        {loopsQuery.isPending ? <SideLoading label="Loading follow-ups…" />
          : loopsQuery.isError ? <SideError onRetry={() => void loopsQuery.refetch()}>Couldn’t load your follow-ups.</SideError>
            : loops.length ? <ul className="side-surface side-divider">{loops.map((loop) => <FollowupRow key={loop.id} loop={loop} busy={completeMutation.isPending} onComplete={() => completeMutation.mutate(loop.id)} />)}</ul>
              : <SideEmpty icon={Check} title="You’re all caught up" description="When something needs a follow-up, it’ll show up here." />}
      </section>
    </div>
  );
}

function FollowupRow({ loop, busy, onComplete }: { loop: OpenLoop; busy: boolean; onComplete: () => void }) {
  const due = loop.due_at ? new Date(loop.due_at) : null;
  const dueLabel = due && !Number.isNaN(due.getTime()) ? due.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : null;
  return (
    <li className="flex flex-wrap items-start gap-x-3 gap-y-2 px-4 py-4 sm:px-5">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium wrap-break-word text-zinc-200">{loop.title}</p>
        {loop.details && <p className="mt-1 text-sm leading-5 wrap-break-word text-zinc-400">{loop.details}</p>}
        <p className="mt-2 flex flex-wrap items-center gap-2 text-xs text-zinc-400">
          <span className="capitalize">{loop.type.replaceAll('_', ' ')}</span>
          {dueLabel && <time dateTime={loop.due_at ?? undefined}>· Due {dueLabel}</time>}
          {loop.status === 'snoozed' && <span>· Snoozed</span>}
          {loop.priority === 'high' && <span className="text-amber-200/85">· High priority</span>}
        </p>
      </div>
      <button type="button" className="side-button side-button-quiet" onClick={onComplete} disabled={busy || loop.status === 'snoozed'} aria-label={`Complete ${loop.title}`}>
        <Check size={15} aria-hidden="true" /> Complete
      </button>
    </li>
  );
}

const TASK_LABELS: Record<string, string> = {
  queued: 'Queued', running: 'Working', waiting_approval: 'Awaiting approval',
  completed: 'Done', failed: 'Stopped', cancelled: 'Cancelled',
};

function TaskRow({ task, busy, onCancel }: { task: WorkTask; busy: boolean; onCancel: () => void }) {
  const canCancel = task.status === 'queued' || task.status === 'running';
  const detail = task.result_summary || task.progress?.at(-1)?.step;
  return (
    <li className="flex flex-wrap items-start gap-x-3 gap-y-2 px-4 py-4 sm:px-5">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <p className="min-w-0 text-sm font-medium wrap-break-word text-zinc-200">{task.title}</p>
          <StatusPill tone={task.status === 'waiting_approval' ? 'warning' : task.status === 'failed' ? 'error' : canCancel ? 'good' : 'neutral'}>
            {TASK_LABELS[task.status] ?? task.status}
          </StatusPill>
        </div>
        {detail && <p className="mt-1 text-sm leading-6 wrap-break-word whitespace-pre-line text-zinc-400">{detail}</p>}
      </div>
      {canCancel && <button type="button" className="side-button side-button-quiet" disabled={busy} onClick={onCancel} aria-label={`Cancel ${task.title}`}><X size={14} aria-hidden="true" /> Cancel</button>}
    </li>
  );
}
