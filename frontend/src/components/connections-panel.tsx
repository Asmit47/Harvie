'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useDeferredValue, useMemo, useRef, useState } from 'react';
import { Search, Workflow, X } from 'lucide-react';
import { ConnectionTile } from '@/components/connection-tile';
import { SideEmpty, SideError, SideLoading, StatusPill } from '@/components/side-page';
import { api, type ConnectedApps, type DirectoryApp } from '@/lib/api';

type View = 'popular' | 'connected' | 'all' | (string & {});

function rank(app: DirectoryApp, term: string): number {
  const name = app.name.toLowerCase();
  if (name === term) return 0;
  if (name.startsWith(term)) return 1;
  if (name.includes(term) || app.slug.includes(term)) return 2;
  if (app.description.toLowerCase().includes(term) || app.category_label.toLowerCase().includes(term)) return 3;
  return -1;
}

export function ConnectionsPanel({ userId }: { userId: string }) {
  const queryClient = useQueryClient();
  const searchRef = useRef<HTMLInputElement>(null);
  const [view, setView] = useState<View>('popular');
  const [search, setSearch] = useState('');
  const deferredSearch = useDeferredValue(search.trim());
  const term = deferredSearch.toLowerCase();

  const directory = useQuery({ queryKey: ['integration-directory'], queryFn: api.getDirectory, staleTime: 60 * 60 * 1000, retry: 1 });
  const connectedKey = ['integrations-connected', userId];
  const connectedQuery = useQuery({ queryKey: connectedKey, queryFn: api.getConnectedApps, staleTime: 15000, retry: 1 });

  const connected = useMemo(() => new Set(connectedQuery.data?.toolkits ?? []), [connectedQuery.data]);
  const expired = useMemo(() => new Set(connectedQuery.data?.expired ?? []), [connectedQuery.data]);
  const apps = useMemo(() => directory.data?.apps ?? [], [directory.data]);
  const bySlug = useMemo(() => new Map(apps.map((app) => [app.slug, app])), [apps]);

  const markConnected = useCallback((slug: string) => {
    queryClient.setQueryData<ConnectedApps>(['integrations-connected', userId], (old) => ({
      toolkits: Array.from(new Set([...(old?.toolkits ?? []), slug])),
      expired: (old?.expired ?? []).filter((entry) => entry !== slug),
    }));
    void queryClient.invalidateQueries({ queryKey: ['integrations-connected', userId] });
  }, [queryClient, userId]);

  const connectedApps = useMemo<DirectoryApp[]>(
    () => Array.from(new Set([...connected, ...expired])).map((slug) => bySlug.get(slug) ?? {
      slug,
      name: slug.replace(/_/g, ' ').replace(/\b\w/g, (letter) => letter.toUpperCase()),
      description: 'Manage this connection to Harvie.',
      category: 'other',
      category_label: 'Other',
    }),
    [connected, expired, bySlug],
  );

  const searching = term.length > 0;
  const { title, items } = useMemo(() => {
    if (searching) {
      const matches = apps
        .map((app) => ({ app, score: rank(app, term) }))
        .filter((entry) => entry.score >= 0)
        .sort((a, b) => a.score - b.score);
      return { title: `Results for “${deferredSearch}”`, items: matches.map((entry) => entry.app) };
    }
    if (view === 'connected') return { title: 'Your apps', items: connectedApps };
    if (view === 'all') return { title: 'All apps', items: apps };
    if (view === 'popular') {
      return { title: 'Popular', items: (directory.data?.popular ?? []).map((slug) => bySlug.get(slug)).filter((app): app is DirectoryApp => Boolean(app)) };
    }
    const category = directory.data?.categories.find((entry) => entry.id === view);
    return { title: category?.label ?? 'Apps', items: apps.filter((app) => app.category === view) };
  }, [searching, term, deferredSearch, view, apps, connectedApps, directory.data, bySlug]);

  const filterButton = (id: View, label: string) => (
    <button
      key={id}
      type="button"
      className={`side-button ${!searching && view === id ? 'side-button-primary' : 'side-button-quiet'}`}
      aria-pressed={!searching && view === id}
      onClick={() => { setSearch(''); setView(id); }}
    >
      {label}
    </button>
  );

  return (
    <section className="space-y-4" aria-labelledby="directory-title">
      <div className="flex flex-wrap gap-2">
        <div className="relative min-w-0 flex-[1_1_260px]">
          <Search size={16} className="pointer-events-none absolute top-3 left-3 text-zinc-400" aria-hidden="true" />
          <input
            ref={searchRef}
            type="search"
            value={search}
            className="side-field side-field-search [&::-webkit-search-cancel-button]:hidden"
            aria-label="Search apps"
            onChange={(event) => setSearch(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Escape') setSearch(''); }}
            placeholder="Search apps"
            autoComplete="off"
            spellCheck={false}
          />
          {search && (
            <button type="button" className="side-button side-button-quiet absolute top-0.5 right-0.5" aria-label="Clear search" onClick={() => { setSearch(''); searchRef.current?.focus(); }}>
              <X size={14} />
            </button>
          )}
        </div>
        <select
          aria-label="App category"
          className="side-field flex-[1_1_155px] sm:flex-[0_1_196px]"
          value={searching || ['popular', 'all', 'connected'].includes(view) ? '' : view}
          onChange={(event) => { setSearch(''); setView(event.target.value || 'popular'); }}
        >
          <option value="">All categories</option>
          {(directory.data?.categories ?? []).map((category) => <option key={category.id} value={category.id}>{category.label}</option>)}
        </select>
      </div>
      <div role="group" aria-label="Filter apps" className="flex flex-wrap items-center gap-1">
        {filterButton('popular', 'Popular')}
        {filterButton('connected', 'Your apps')}
        {filterButton('all', 'All apps')}
      </div>
      {connectedQuery.isError && <SideError onRetry={() => void connectedQuery.refetch()}>Couldn’t check your connection statuses.</SideError>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="directory-title" className="side-section-title min-w-0 wrap-break-word">{title}</h2>
        {directory.data && <StatusPill>{items.length} {items.length === 1 ? 'app' : 'apps'}</StatusPill>}
      </div>
      {directory.isError && <SideError onRetry={() => void directory.refetch()}>Couldn’t load the app directory.</SideError>}
      {(directory.isPending || (view === 'connected' && !searching && connectedQuery.isPending)) ? <SideLoading label="Loading apps…" />
        : items.length ? (
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((app) => (
              <ConnectionTile
                key={app.slug}
                app={app}
                userId={userId}
                connection={connected.has(app.slug) ? 'connected' : expired.has(app.slug) ? 'expired' : connectedQuery.isSuccess ? 'idle' : 'unknown'}
                onConnected={markConnected}
              />
            ))}
          </ul>
        ) : !directory.isError && !(view === 'connected' && !searching && connectedQuery.isError) && (
          <SideEmpty
            icon={Workflow}
            title={searching ? 'No matching apps' : 'No apps here yet'}
            description={searching ? 'Try searching by app name or category.' : 'Browse popular apps to find something to connect.'}
            action={<button type="button" className="side-button" onClick={() => { setSearch(''); setView('popular'); }}>{searching ? 'Clear search' : 'Browse popular apps'}</button>}
          />
        )}
    </section>
  );
}
