import assert from 'node:assert/strict';
import test from 'node:test';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderToStaticMarkup } from 'react-dom/server';
import { ApiKeysPanel } from '@/components/api-keys-panel';
import { ConnectionsPanel } from '@/components/connections-panel';
import { FeedPanel } from '@/components/feed-panel';
import { api, ApiError } from '@/lib/api';
import { SIDE_LINKS } from '@/lib/side-navigation';

const userId = 'test-user';

function renderPage(element: React.ReactNode, data: [string[], unknown][]) {
  const client = new QueryClient();
  for (const [key, value] of data) client.setQueryData(key, value);
  return renderToStaticMarkup(<QueryClientProvider client={client}>{element}</QueryClientProvider>);
}

test('registry has unique pages with accessible titles and descriptions', () => {
  assert.equal(new Set(SIDE_LINKS.map((link) => link.id)).size, SIDE_LINKS.length);
  assert.equal(SIDE_LINKS.find((link) => link.id === 'api-keys')?.placement, 'settings');
  for (const { id, title, description, page } of SIDE_LINKS) {
    assert.ok(title);
    if (id !== 'chat') assert.ok(description && page);
  }
});

test('API Keys shows a saved preview, verification and an empty password input', () => {
  const panel = renderPage(<ApiKeysPanel userId={userId} />, [[['model-settings', userId], {
    keys: [{ provider: 'groq', masked_preview: 'gsk_…a001', status: 'valid', updated_at: '2026-01-01T10:00:00Z' }],
    options: { providers: { groq: 'Groq', custom: 'Custom provider' }, selected_provider: 'groq', fallback_provider: null, primary_route: ['groq'], quick_route: ['groq'], custom_base_urls: [] },
  }]]);
  assert.match(panel, /Your key/);
  assert.match(panel, /gsk_…a001/);
  assert.match(panel, /Verified/);
  assert.match(panel, /type="password"[^>]+value=""/);
  assert.match(panel, /Test connection/);
  assert.match(panel, /Restore automatic routing/);
});

test('automatic routing shows the configured fallback provider', () => {
  const panel = renderPage(<ApiKeysPanel userId={userId} />, [[['model-settings', userId], {
    keys: [],
    options: {
      providers: { cloudflare: 'Cloudflare', groq: 'Groq', openrouter: 'OpenRouter' }, selected_provider: null,
      fallback_provider: 'openrouter', primary_route: ['cloudflare', 'groq', 'openrouter'], quick_route: ['groq', 'openrouter'], custom_base_urls: [],
    },
  }]]);
  assert.match(panel, /Chat and work · Cloudflare → Groq → OpenRouter/);
  assert.match(panel, /Quick tasks · Groq → OpenRouter/);
});

test('Notices exposes unread and dismissal controls and a timestamp', () => {
  const panel = renderPage(<FeedPanel userId={userId} />, [[['feed', userId], {
    items: [{ id: 'notice-1', title: 'Calendar digest', kind: 'briefing', created_at: '2026-01-02T10:00:00Z', read: false }],
    unread_count: 1,
  }]]);
  assert.match(panel, /1 unread/);
  assert.match(panel, /Mark all read/);
  assert.match(panel, /aria-label="Mark Calendar digest read"/);
  assert.match(panel, /aria-label="Dismiss Calendar digest"/);
  assert.match(panel, /dateTime="2026-01-02T10:00:00Z"/i);
});

test('Connections distinguishes expired accounts from never-connected apps', () => {
  const apps = ['Gmail', 'Calendar', 'Slack'].map((name) => ({
    name, slug: name.toLowerCase(), description: name, category: 'work', category_label: 'Work',
  }));
  const panel = renderPage(<ConnectionsPanel userId={userId} />, [
    [['integration-directory'], { apps, popular: apps.map((app) => app.slug), categories: [] }],
    [['integrations-connected', userId], { toolkits: ['gmail'], expired: ['calendar'] }],
  ]);
  assert.match(panel, />Connected</);
  assert.match(panel, />Expired</);
  assert.match(panel, />Not connected</);
  assert.match(panel, /aria-label="Reconnect Calendar"/);
  assert.match(panel, /aria-label="Connect Slack"/);
});

test('key probes send credentials only in the authenticated request body', async (t) => {
  const calls: { url: string; init?: RequestInit }[] = [];
  t.mock.method(globalThis, 'fetch', async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return Response.json({ provider: 'groq', status: 'quota_exceeded' });
  });
  const draft = { key: 'dummy-key-for-tests' };
  assert.equal((await api.testApiKey('groq', draft)).status, 'quota_exceeded');
  await api.testApiKey('groq');
  assert.equal(calls[0].url, '/api/harvie/settings/api-keys/groq/test');
  assert.equal(calls[0].init?.method, 'POST');
  assert.equal(calls[0].init?.body, JSON.stringify(draft));
  assert.equal(calls[1].init?.body, undefined);
});

test('API key save exposes actionable backend errors', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({
    detail: 'Configure HARVIE_ENCRYPTION_KEY on the backend.',
  }, { status: 503 }));
  await assert.rejects(api.saveApiKey('groq', { key: 'dummy-key-for-tests' }), (error) => (
    error instanceof ApiError && error.status === 503 && error.message.includes('HARVIE_ENCRYPTION_KEY')
  ));
});

test('Notices displays the reviewed operation and its exact arguments', () => {
  const panel = renderPage(<FeedPanel userId={userId} />, [
    [['feed', userId], { items: [], unread_count: 0 }],
    [['pending-actions', userId], [{
      id: 'action-1',
      version: 'revision-1',
      status: 'pending',
      kind: 'Send email',
      app: 'gmail',
      tool: 'GMAIL_SEND_EMAIL',
      account: 'test-account',
      arguments: { subject: 'Reviewed subject' },
    }]],
  ]);
  assert.match(panel, /Review Send email/);
  assert.match(panel, /Reviewed subject/);
  assert.match(panel, /test-account/);
  assert.match(panel, /Approve and run/);
  assert.match(panel, /Reject/);
});
