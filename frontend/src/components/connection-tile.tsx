'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Loader2, Plus, RotateCw } from 'lucide-react';
import { StatusPill } from '@/components/side-page';
import { api, type DirectoryApp } from '@/lib/api';

interface ConnectionTileProps {
  app: Pick<DirectoryApp, 'slug' | 'name' | 'description'>;
  userId: string;
  connection: 'connected' | 'expired' | 'idle' | 'unknown';
  onConnected: (slug: string) => void;
}

const WAIT_LIMIT_MS = 120000;

/** One compact app: name, one sentence, and a single add control. */
export function ConnectionTile({ app, userId, connection, onConnected }: ConnectionTileProps) {
  const connected = connection === 'connected';
  const [opening, setOpening] = useState(false);
  const [waitingSince, setWaitingSince] = useState<number | null>(null);
  const [authorizationUrl, setAuthorizationUrl] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Only the tile being approved polls; the rest of the page uses one shared query.
  const status = useQuery({
    queryKey: ['integration-status', userId, app.slug],
    queryFn: () => api.getIntegrationStatus(app.slug),
    enabled: waitingSince !== null && !connected,
    refetchInterval: 2500,
    retry: 1,
  });

  useEffect(() => {
    if (waitingSince === null || (!connected && (!status.data?.connected || status.dataUpdatedAt < waitingSince))) return;
    setWaitingSince(null);
    setAuthorizationUrl(null);
    setNotice(`${app.name} is connected.`);
    if (!connected) onConnected(app.slug);
  }, [waitingSince, connected, status.data, status.dataUpdatedAt, app.slug, app.name, onConnected]);

  useEffect(() => {
    if (waitingSince === null) return;
    const timeout = window.setTimeout(() => {
      setWaitingSince(null);
      setNotice('Still waiting. Finish in the other tab, then try again.');
    }, WAIT_LIMIT_MS);
    return () => window.clearTimeout(timeout);
  }, [waitingSince]);

  async function connect() {
    setOpening(true);
    setError(null);
    setNotice(null);
    setAuthorizationUrl(null);
    const popup = window.open('about:blank', '_blank');
    if (popup) popup.opener = null;
    try {
      const flow = await api.connectIntegration(app.slug);
      if (flow.connected) {
        popup?.close();
        setNotice(`${app.name} is connected.`);
        onConnected(app.slug);
      } else if (flow.authorization_url) {
        setAuthorizationUrl(flow.authorization_url);
        if (popup) popup.location.href = flow.authorization_url;
        else setNotice('Open the link to finish connecting.');
        setWaitingSince(Date.now());
      } else {
        popup?.close();
        setError('No authorization link came back. Try again.');
      }
    } catch (connectError) {
      popup?.close();
      setError(connectError instanceof Error ? connectError.message : 'Could not start this connection.');
    } finally {
      setOpening(false);
    }
  }

  const busy = opening || waitingSince !== null;
  const action = connection === 'expired' ? 'Reconnect' : 'Connect';
  const statusLabel = { connected: 'Connected', expired: 'Expired', idle: 'Not connected', unknown: 'Status unavailable' }[connection];

  return (
    <li className="side-surface flex min-w-0 flex-col gap-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="min-w-0 text-sm font-medium wrap-break-word text-zinc-100">{app.name}</h3>
        <StatusPill tone={connected ? 'good' : connection === 'expired' ? 'warning' : 'neutral'}>{statusLabel}</StatusPill>
      </div>
      <p className="mb-auto text-sm leading-5 text-zinc-400">{app.description}</p>
      {(notice || error || (waitingSince !== null && authorizationUrl)) && (
        <p className={`text-xs leading-5 ${error ? 'text-rose-300' : 'text-zinc-300'}`} role={error ? 'alert' : 'status'}>
          {error ?? notice ?? 'Finish approving in the other tab.'}
          {authorizationUrl && !connected && (
            <> <a className="underline" href={authorizationUrl} target="_blank" rel="noopener noreferrer">Open link</a></>
          )}
        </p>
      )}
      {!connected && (
        <button type="button" className="side-button self-start" aria-label={`${action} ${app.name}`} disabled={busy} onClick={() => void connect()}>
          {busy ? <Loader2 size={14} className="motion-safe:animate-spin" aria-hidden="true" />
            : connection === 'expired' ? <RotateCw size={14} aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}
          {opening ? 'Opening…' : waitingSince !== null ? 'Waiting for approval' : action}
        </button>
      )}
    </li>
  );
}
