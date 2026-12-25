'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, Eye, EyeOff, KeyRound, LockKeyhole, Radio } from 'lucide-react';
import { useId, useState, type FormEvent } from 'react';
import { SideError, SideLoading, StatusPill } from '@/components/side-page';
import { api, type ApiKeySummary, type KeyInput, type KeyProbeStatus } from '@/lib/api';

const probeFeedback: Record<KeyProbeStatus, string> = {
  valid: 'Connection verified.',
  invalid_key: 'The provider rejected this key. Check that it’s current and has model access.',
  quota_exceeded: 'The provider reported a quota or rate limit. Check your billing or try again later.',
  error: 'The provider couldn’t complete the test. Check model access and try again.',
};

const savedStatus = {
  untested: 'Not tested',
  valid: 'Verified',
  invalid_key: 'Invalid key',
  quota_exceeded: 'Quota exceeded',
  error: 'Connection error',
  app_default: '',
  not_configured: '',
};

export function ApiKeysPanel({ userId }: { userId: string }) {
  const [picked, setPicked] = useState<string>();
  const client = useQueryClient();
  const queryKey = ['model-settings', userId];
  const query = useQuery({
    queryKey,
    queryFn: async () => {
      const [keys, options] = await Promise.all([api.getApiKeys(), api.getProviderOptions()]);
      return { keys, options };
    },
    retry: 1,
  });

  if (query.isPending) return <SideLoading label="Loading model providers…" />;
  if (query.isError && !query.data) return <SideError onRetry={() => void query.refetch()}>Couldn’t load your API keys.</SideError>;
  const { keys, options } = query.data!;
  const legacyRoute = options.fallback_provider ? ['groq', options.fallback_provider] : ['groq'];
  const primaryRoute = options.primary_route ?? legacyRoute;
  const quickRoute = options.quick_route ?? legacyRoute;
  const [primary] = primaryRoute;
  const [quick] = quickRoute;
  const provider = picked ?? options.selected_provider ?? primary ?? quick ?? Object.keys(options.providers)[0];
  const record = keys.find((entry) => entry.provider === provider);
  const label = options.providers[provider];
  const selected = options.selected_provider;
  const routes = [
    { label: 'Chat and work', providers: primaryRoute },
    { label: 'Quick tasks', providers: quickRoute },
  ].filter((route) => route.providers.length);
  const refresh = () => client.invalidateQueries({ queryKey });

  return (
    <div className="space-y-5">
      <div className="side-surface flex items-start gap-3 p-4 sm:items-center sm:px-5">
        <span className="side-symbol"><Radio size={17} aria-hidden="true" /></span>
        <div className="min-w-0">
          <p className="side-section-title">{selected ? `Using ${options.providers[selected]}` : 'Automatic routing'}</p>
          {selected ? (
            <p className="mt-1 text-xs leading-5 text-zinc-400">Harvie uses your key for model replies and background work.</p>
          ) : routes.map((route) => (
            <p key={route.label} className="mt-1 text-xs leading-5 text-zinc-400">{route.label} · {route.providers.map((id) => options.providers[id]).join(' → ')}</p>
          ))}
        </div>
        {selected && <div className="ml-auto"><StatusPill tone="good">Your key</StatusPill></div>}
      </div>
      {query.isError && <SideError onRetry={() => void query.refetch()}>Couldn’t refresh your key status.</SideError>}
      <div className="grid items-start gap-4 md:grid-cols-[195px_minmax(0,1fr)]">
        <label className="grid gap-2 text-sm text-zinc-300 md:hidden">
          Model provider
          <select className="side-field" value={provider} onChange={(event) => setPicked(event.target.value)}>
            {Object.entries(options.providers).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        <div role="group" aria-label="Model provider" className="side-surface hidden p-1.5 md:grid">
          {Object.entries(options.providers).map(([id, name]) => (
            <button type="button" className={`side-button min-h-10 justify-start! ${id === provider ? 'side-button-primary' : 'side-button-quiet'}`} key={id} onClick={() => setPicked(id)} aria-pressed={id === provider}>
              {name}
              {id === provider && <ArrowRight size={13} className="ml-auto" aria-hidden="true" />}
            </button>
          ))}
        </div>
        {record && <KeyForm key={provider} record={record} label={label} selected={selected}
          routingRole={provider === primary ? 'Chat and work' : provider === quick ? 'Quick tasks'
            : [...primaryRoute, ...quickRoute].includes(provider) ? 'Automatic fallback' : null}
          blockedReason={options.personal_provider_blocks?.[provider]} customBaseUrls={options.custom_base_urls} refresh={refresh} />}
      </div>
      <p className="flex items-start gap-2 text-xs leading-5 text-zinc-400">
        <LockKeyhole size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
        Keys are encrypted before storage. Only a masked preview is shown after saving.
      </p>
    </div>
  );
}

function KeyForm({ record, label, selected, routingRole, blockedReason, customBaseUrls, refresh }: {
  record: ApiKeySummary;
  label: string;
  selected: string | null;
  routingRole: string | null;
  blockedReason?: string;
  customBaseUrls: string[];
  refresh: () => Promise<void>;
}) {
  const { provider } = record;
  const keyId = useId();
  const hasSaved = record.masked_preview !== null;
  const custom = provider === 'custom';
  const [key, setKey] = useState('');
  const [reveal, setReveal] = useState(false);
  const [model, setModel] = useState('');
  const [baseUrl, setBaseUrl] = useState(customBaseUrls[0] ?? '');
  const [pending, setPending] = useState<'save' | 'test' | 'remove' | 'select' | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const hasDraft = Boolean(key.trim());
  const ready = hasDraft && (!custom || Boolean(model.trim() && baseUrl && customBaseUrls.includes(baseUrl)));
  const updated = record.updated_at ? new Date(record.updated_at) : null;

  const getInput = (): KeyInput => ({ key, ...(custom && { model, base_url: baseUrl }) });
  const run = async (action: NonNullable<typeof pending>) => {
    if (pending) return;
    setPending(action);
    setFeedback(undefined);
    try {
      if (action === 'save') {
        await api.saveApiKey(provider, getInput());
        setKey('');
        setReveal(false);
        setFeedback({ text: 'API key saved.' });
      } else if (action === 'test') {
        setReveal(false);
        const { status } = await api.testApiKey(provider, ready ? getInput() : undefined);
        setFeedback({ text: probeFeedback[status], error: status !== 'valid' });
        if (ready) return; // A draft test never changes the saved key’s status.
      } else if (action === 'remove') {
        await api.removeApiKey(provider);
        setKey('');
        setReveal(false);
        setFeedback({ text: 'API key removed.' });
      } else {
        await api.selectProvider(selected === provider ? null : provider);
        setFeedback({ text: selected === provider ? 'Restored automatic routing.' : `Harvie is now using ${label}.` });
      }
      await refresh();
    } catch (error) {
      setFeedback({ text: error instanceof Error ? error.message : 'Something went wrong. Try again.', error: true });
    } finally {
      setPending(null);
    }
  };
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (ready) void run('save');
  };

  return (
    <section className="side-surface p-4 sm:p-5" aria-labelledby="provider-title">
      <div className="flex flex-wrap items-start gap-3">
        <span className="side-symbol"><KeyRound size={17} aria-hidden="true" /></span>
        <div className="min-w-0 flex-1">
          <h2 id="provider-title" className="side-section-title">{label}</h2>
          <p className="mt-1 text-xs leading-5 text-zinc-400">
            {blockedReason ?? (selected === provider ? 'Selected for chat' : routingRole ?? 'Available when selected for chat')}
          </p>
        </div>
        <StatusPill tone={hasSaved ? 'good' : 'neutral'}>
          {hasSaved ? 'Your key' : record.status === 'app_default' ? 'App default' : 'Not configured'}
        </StatusPill>
      </div>
      {hasSaved && (
        <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 border-y border-white/[0.08] py-3 text-xs text-zinc-400">
          <span className="font-[ui-monospace,monospace] text-zinc-200" aria-label={`Saved key preview ${record.masked_preview}`}>{record.masked_preview}</span>
          <StatusPill tone={record.status === 'valid' ? 'good' : record.status === 'quota_exceeded' ? 'warning' : ['invalid_key', 'error'].includes(record.status) ? 'error' : 'neutral'}>
            {savedStatus[record.status]}
          </StatusPill>
          {updated && <time dateTime={record.updated_at ?? undefined}>Updated {updated.toLocaleDateString()}</time>}
        </div>
      )}
      <form className="mt-4 grid gap-3" onSubmit={submit} autoComplete="off">
        {custom && customBaseUrls.length === 0 && (
          <p className="text-sm leading-6 text-zinc-400">Custom providers require an administrator-approved OpenAI-compatible HTTPS endpoint.</p>
        )}
        {custom && customBaseUrls.length > 0 && (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="grid min-w-0 gap-1.5 text-xs text-zinc-300">
              Base URL
              <select className="side-field" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} disabled={Boolean(pending)}>
                {customBaseUrls.map((url) => <option key={url} value={url}>{url}</option>)}
              </select>
            </label>
            <label className="grid min-w-0 gap-1.5 text-xs text-zinc-300">
              Model ID
              <input className="side-field" value={model} placeholder="e.g. vendor/model" onChange={(event) => setModel(event.target.value)} disabled={Boolean(pending)} maxLength={200} spellCheck={false} />
            </label>
          </div>
        )}
        <div className="grid gap-1.5 text-xs text-zinc-300">
          <label htmlFor={keyId}>{hasSaved ? 'Replacement API key' : 'API key'}</label>
          <div className="flex min-w-0 gap-2">
            <input
              id={keyId} className="side-field" type={reveal ? 'text' : 'password'} value={key}
              autoComplete="new-password" spellCheck={false} autoCapitalize="none" maxLength={2048}
              placeholder={hasSaved ? 'Enter a new key to replace the saved one' : 'Paste a provider API key'}
              onChange={(event) => { setKey(event.target.value); setFeedback(undefined); if (!event.target.value) setReveal(false); }}
              disabled={Boolean(pending) || (custom && !customBaseUrls.length)}
            />
            <button type="button" className="side-button" aria-label={reveal ? 'Hide API key' : 'Show API key'} onClick={() => setReveal(!reveal)} disabled={!hasDraft || Boolean(pending)}>
              {reveal ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
            </button>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" className="side-button side-button-primary" disabled={!ready || Boolean(pending)}>{pending === 'save' ? 'Saving…' : 'Save'}</button>
          <button type="button" className="side-button" disabled={Boolean(pending) || !(hasDraft ? ready : hasSaved)} onClick={() => void run('test')}>
            {pending === 'test' ? 'Testing…' : 'Test connection'}
          </button>
          {hasSaved && <button type="button" className="side-button side-button-quiet" disabled={Boolean(pending)} onClick={() => void run('remove')}>{pending === 'remove' ? 'Removing…' : 'Remove'}</button>}
        </div>
      </form>
      {hasSaved && (
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-white/[0.08] pt-3">
          <button type="button" className="side-button" onClick={() => void run('select')} disabled={Boolean(pending) || (Boolean(blockedReason) && selected !== provider)}>
            {pending === 'select' ? 'Updating…' : selected === provider ? 'Restore automatic routing' : 'Use for chat'}
          </button>
        </div>
      )}
      {feedback && <p role={feedback.error ? 'alert' : 'status'} className={`mt-3 text-sm leading-5 ${feedback.error ? 'text-rose-300' : 'text-[#c1d9a8]'}`}>{feedback.text}</p>}
    </section>
  );
}
