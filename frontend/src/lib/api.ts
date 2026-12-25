import { FloatingCardItem, Integration, MemoryEntry } from '../types/harvie';
export type { Integration, MemoryEntry };

// Requests stay same-origin so Clerk identity is attached by the server-side proxy.
const API_BASE_URL = '/api/harvie';

export interface ChatApiResponse {
  answer: string;
  session_id: string;
  cards: FloatingCardItem[];
  has_tool_calls: boolean;
  connection_request?: ConnectionRequest | null;
  session: SessionDetail;
  profile: PersonaProfile;
  response_source: 'onboarding' | 'llm' | 'system';
  task_id?: string | null;
}

export type Toolkit =
  | 'gmail'
  | 'googlecalendar'
  | 'googledocs'
  | 'googledrive'
  | 'googletasks'
  | 'slack'
  | 'stripe';
export interface DirectoryApp {
  slug: string;
  name: string;
  description: string;
  category: string;
  category_label: string;
}

export interface DirectoryCategory {
  id: string;
  label: string;
  count: number;
}

export interface DirectoryResponse {
  apps: DirectoryApp[];
  categories: DirectoryCategory[];
  popular: string[];
}

export interface ConnectedApps {
  toolkits: string[];
  expired: string[];
}

export type KeyProbeStatus = 'valid' | 'invalid_key' | 'quota_exceeded' | 'error';
export type KeyStatus = KeyProbeStatus | 'untested' | 'app_default' | 'not_configured';

export interface ApiKeySummary {
  provider: string;
  masked_preview: string | null;
  updated_at: string | null;
  status: KeyStatus;
}

export interface KeyInput {
  key: string;
  model?: string;
  base_url?: string;
}

export interface ProviderOptions {
  providers: Record<string, string>;
  selected_provider: string | null;
  fallback_provider: string | null;
  primary_route?: string[];
  quick_route?: string[];
  personal_provider_blocks?: Record<string, string>;
  custom_base_urls: string[];
}

export type OnboardingStage = 'name' | 'connections' | 'complete';

export interface ConnectionCardData {
  toolkit: Toolkit;
  label: string;
  description: string;
  resume_message?: string | null;
}

export interface ConversationChoice {
  id: string;
  label: string;
  value: string;
  kind: 'onboarding' | 'message';
  stage?: OnboardingStage | null;
}

export interface MessageChoice {
  promptId: string;
  choiceId: string;
}

export interface WorkspaceResponse {
  profile: PersonaProfile;
  session: SessionDetail;
}

export interface ConnectionRequest {
  toolkit: string;
  label: string;
  authorization_url?: string | null;
}

export interface ConversationTurn {
  id?: string | null;
  role: 'assistant' | 'user' | string;
  content: string;
  source?: string | null;
  created_at?: string | null;
  reply_to?: string | null;
  prompt_id?: string | null;
  choice_id?: string | null;
  settings_view?: 'api-keys' | null;
  reveal_on_first_visit?: boolean;
  choices?: ConversationChoice[];
  connections?: ConnectionCardData[];
}

export interface SessionSummary {
  id: string;
  title: string;
  created_at?: string | null;
  updated_at?: string | null;
  message_count: number;
  preview?: string | null;
}

export interface SessionDetail extends SessionSummary {
  conversation_history: ConversationTurn[];
  current_task?: string | null;
  onboarding_stage?: OnboardingStage | null;
}

export interface MemoryApiResponse {
  memories: MemoryEntry[];
}

export interface OpenLoop {
  id: string;
  title: string;
  details?: string | null;
  type: string;
  priority: 'low' | 'medium' | 'high';
  status: string;
  due_at?: string | null;
}

export interface IntegrationsApiResponse {
  integrations: Integration[];
}

export interface GreetingResponse {
  period: string;
  greeting: string;
}

export interface FeedItem {
  id: string;
  kind: 'nudge' | 'briefing' | 'alert' | 'update' | 'task' | string;
  title: string;
  body: string;
  priority: 'low' | 'medium' | 'high' | string;
  data: Record<string, unknown>;
  open_loop_id?: string | null;
  task_id?: string | null;
  read: boolean;
  created_at: string;
}

export interface FeedResponse {
  items: FeedItem[];
  unread_count: number;
}

export interface PendingAction {
  version: string;
  account?: string | null;
  execution_status?: string | null;
  id: string;
  kind: string;
  app: string;
  tool: string;
  arguments: Record<string, unknown>;
  status: 'pending' | 'approved' | 'rejected' | 'expired' | string;
  source: string;
  task_id?: string | null;
  result?: string | null;
  created_at: string;
}

export interface WorkTask {
  id: string;
  title: string;
  objective: string;
  status: 'queued' | 'running' | 'waiting_approval' | 'completed' | 'failed' | 'cancelled' | string;
  progress: { step: string; at?: string }[];
  result_summary?: string | null;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
}

export interface PersonaProfile {
  name: string;
  assistant_name: string;
  fields: Record<string, PersonaField>;
  onboarding_complete: boolean;
  onboarding_step: number;
  updated_at?: string | null;
}

export interface PersonaField {
  value: string | string[] | null;
  status: 'unknown' | 'inferred' | 'confirmed' | string;
  source: string | null;
  confidence: number;
  updated_at: string | null;
}

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
    this.name = 'ApiError';
  }
}

async function readResponse<T>(res: Response, fallback: string): Promise<T> {
  if (!res.ok) {
    const error = await res.json().catch(() => null);
    const detail = typeof error?.detail === 'string' ? error.detail : `${fallback} (${res.status})`;
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

export const api = {
  async startChat(): Promise<WorkspaceResponse> {
    const res = await fetch(`${API_BASE_URL}/chat/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || null }),
    });
    return readResponse(res, 'Could not open your conversation');
  },

  async getGreeting(): Promise<GreetingResponse> {
    const res = await fetch(`${API_BASE_URL}/greeting`);

    if (!res.ok) {
      throw new Error(`Greeting API Error ${res.status}`);
    }

    return res.json();
  },

  async listSessions(): Promise<SessionSummary[]> {
    const res = await fetch(`${API_BASE_URL}/sessions`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
      },
    });

    if (!res.ok) {
      throw new Error(`Sessions API Error ${res.status}`);
    }

    return res.json();
  },

  async getSession(sessionId: string): Promise<SessionDetail> {
    const res = await fetch(`${API_BASE_URL}/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
      },
    });

    if (!res.ok) {
      throw new Error(`Session API Error ${res.status}`);
    }

    return res.json();
  },

  async createSession(title?: string): Promise<SessionDetail> {
    const res = await fetch(`${API_BASE_URL}/sessions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(title ? { title } : {}),
    });

    if (!res.ok) {
      throw new Error(`Create Session Error ${res.status}`);
    }

    return res.json();
  },

  async renameSession(sessionId: string, title: string): Promise<SessionDetail> {
    const res = await fetch(`${API_BASE_URL}/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ title }),
    });

    if (!res.ok) {
      throw new Error(`Rename Session Error ${res.status}`);
    }

    return res.json();
  },

  async deleteSession(sessionId: string): Promise<void> {
    const res = await fetch(`${API_BASE_URL}/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
    });

    if (!res.ok) {
      throw new Error(`Delete Session Error ${res.status}`);
    }
  },

  async sendMessage(message: string, sessionId: string, requestId: string, choice?: MessageChoice): Promise<ChatApiResponse> {
    const res = await fetch(`${API_BASE_URL}/chat`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        message,
        session_id: sessionId,
        request_id: requestId,
        prompt_id: choice?.promptId,
        choice_id: choice?.choiceId,
      }),
    });

    return readResponse(res, 'Could not send your message');
  },

  async getMemories(): Promise<MemoryApiResponse> {
    const res = await fetch(`${API_BASE_URL}/memory`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
      },
    });

    if (!res.ok) {
      throw new Error(`Memory API Error ${res.status}`);
    }

    return res.json();
  },

  async getOpenLoops(): Promise<{ open_loops: OpenLoop[] }> {
    const res = await fetch(`${API_BASE_URL}/open-loops`);
    return readResponse(res, 'Could not load follow-ups');
  },

  async completeOpenLoop(id: string): Promise<void> {
    const res = await fetch(`${API_BASE_URL}/open-loops/${encodeURIComponent(id)}/complete`, { method: 'POST' });
    if (!res.ok) throw new ApiError('Could not complete this follow-up', res.status);
  },

  async getFeed(includeRead = false): Promise<FeedResponse> {
    const res = await fetch(`${API_BASE_URL}/feed?include_read=${includeRead ? 'true' : 'false'}`);
    return readResponse(res, 'Could not load your feed');
  },

  async markFeedRead(id: string): Promise<void> {
    const res = await fetch(`${API_BASE_URL}/feed/${encodeURIComponent(id)}/read`, { method: 'POST' });
    if (!res.ok) throw new ApiError('Could not mark this read', res.status);
  },

  async markAllFeedRead(): Promise<{ marked_read: number }> {
    const res = await fetch(`${API_BASE_URL}/feed/read-all`, { method: 'POST' });
    return readResponse(res, 'Could not mark everything read');
  },

  async dismissNotice(id: string): Promise<void> {
    const res = await fetch(`${API_BASE_URL}/feed/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (!res.ok) throw new ApiError('Could not dismiss this notice', res.status);
  },

  async getPendingActions(): Promise<PendingAction[]> {
    const res = await fetch(`${API_BASE_URL}/pending-actions`);
    return readResponse(res, 'Could not load pending actions');
  },

  async approvePendingAction(id: string, version: string): Promise<PendingAction> {
    const res = await fetch(`${API_BASE_URL}/pending-actions/${encodeURIComponent(id)}/approve`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version }),
    });
    return readResponse(res, 'Could not approve this action');
  },

  async rejectPendingAction(id: string, version: string): Promise<PendingAction> {
    const res = await fetch(`${API_BASE_URL}/pending-actions/${encodeURIComponent(id)}/reject`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version }),
    });
    return readResponse(res, 'Could not reject this action');
  },

  async editPendingAction(id: string, version: string, args: Record<string, unknown>): Promise<PendingAction> {
    const res = await fetch(`${API_BASE_URL}/pending-actions/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ version, arguments: args }),
    });
    return readResponse(res, 'Could not update this action');
  },

  async getTasks(includeAll = false): Promise<WorkTask[]> {
    const res = await fetch(`${API_BASE_URL}/tasks?include_all=${includeAll ? 'true' : 'false'}`);
    return readResponse(res, 'Could not load background tasks');
  },

  async cancelTask(id: string): Promise<WorkTask> {
    const res = await fetch(`${API_BASE_URL}/tasks/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
    return readResponse(res, 'Could not cancel this task');
  },

  async getIntegrations(): Promise<IntegrationsApiResponse> {
    const res = await fetch(`${API_BASE_URL}/integrations`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
      },
    });

    if (!res.ok) {
      throw new Error(`Integrations API Error ${res.status}`);
    }

    return res.json();
  },

  async getDirectory(): Promise<DirectoryResponse> {
    const res = await fetch(`${API_BASE_URL}/integrations/directory`);
    return readResponse(res, 'Could not load apps');
  },

  async getConnectedApps(): Promise<ConnectedApps> {
    const res = await fetch(`${API_BASE_URL}/integrations/connected`);
    return readResponse(res, 'Could not load your connections');
  },

  async getIntegrationStatus(toolkit: string): Promise<{ toolkit: string; connected: boolean }> {
    const res = await fetch(`${API_BASE_URL}/integrations/${toolkit}/status`);
    return readResponse(res, 'Could not check this connection');
  },

  async completeConnection(sessionId: string, toolkit: Toolkit): Promise<WorkspaceResponse> {
    const res = await fetch(`${API_BASE_URL}/chat/connections/complete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, toolkit }),
    });
    return readResponse(res, 'Could not confirm this connection');
  },

  async connectIntegration(toolkit: string): Promise<{ connected: boolean; authorization_url?: string | null }> {
    const res = await fetch(`${API_BASE_URL}/integrations/connect`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ toolkit }),
    });
    return readResponse(res, 'Could not start this connection');
  },

  async getApiKeys(): Promise<ApiKeySummary[]> {
    return readResponse(await fetch(`${API_BASE_URL}/settings/api-keys`, { cache: 'no-store' }), 'Could not load API keys');
  },

  async getProviderOptions(): Promise<ProviderOptions> {
    return readResponse(await fetch(`${API_BASE_URL}/settings/llm`, { cache: 'no-store' }), 'Could not load model providers');
  },

  async selectProvider(provider: string | null): Promise<{ provider: string | null }> {
    const res = await fetch(`${API_BASE_URL}/settings/llm`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider }),
    });
    return readResponse(res, 'Could not update your model provider');
  },

  async saveApiKey(provider: string, input: KeyInput): Promise<ApiKeySummary> {
    const res = await fetch(`${API_BASE_URL}/settings/api-keys/${encodeURIComponent(provider)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    });
    return readResponse(res, 'Could not save your API key');
  },

  async removeApiKey(provider: string): Promise<ApiKeySummary> {
    const res = await fetch(`${API_BASE_URL}/settings/api-keys/${encodeURIComponent(provider)}`, { method: 'DELETE' });
    return readResponse(res, 'Could not remove your API key');
  },

  async testApiKey(provider: string, input?: KeyInput): Promise<{ provider: string; status: KeyProbeStatus }> {
    const res = await fetch(`${API_BASE_URL}/settings/api-keys/${encodeURIComponent(provider)}/test`, {
      method: 'POST',
      ...(input && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }),
    });
    return readResponse(res, 'Could not test your API key');
  },

  async closeSession(sessionId: string): Promise<{ status: string; summary?: string }> {
    const res = await fetch(`${API_BASE_URL}/session/close`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        session_id: sessionId,
      }),
    });

    if (!res.ok) {
      throw new Error(`Session Close Error ${res.status}`);
    }

    return res.json();
  },
};
