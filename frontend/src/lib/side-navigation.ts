import { Bell, Brain, Clock3, Home, KeyRound, Workflow } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { ComponentType } from 'react';
import { ApiKeysPanel } from '@/components/api-keys-panel';
import { ConnectionsPanel } from '@/components/connections-panel';
import { FeedPanel } from '@/components/feed-panel';
import { FollowupsPanel } from '@/components/followups-panel';
import { MemoryPanel } from '@/components/memory-panel';

type SideEntry = {
  id: string;
  title: string;
  icon: LucideIcon;
  placement: 'rail' | 'settings';
  description?: string;
  page?: ComponentType<{ userId: string }>;
  unreadBadge?: boolean;
};

// Order here sets navigation order. Change placement to move an entry.
export const SIDE_NAVIGATION = [
  { id: 'chat', title: 'Home', icon: Home, placement: 'rail' },
  { id: 'followups', title: 'Tasks', icon: Clock3, placement: 'rail', page: FollowupsPanel, description: 'Keep track of work in progress and the things you want to follow up on.' },
  { id: 'feed', title: 'Notices', icon: Bell, placement: 'rail', page: FeedPanel, unreadBadge: true, description: 'A quiet feed of briefings, reminders, and updates worth your attention.' },
  { id: 'connections', title: 'Connections', icon: Workflow, placement: 'rail', page: ConnectionsPanel, description: 'Connect the apps Harvie can work with on your behalf.' },
  { id: 'api-keys', title: 'API Keys', icon: KeyRound, placement: 'settings', page: ApiKeysPanel, description: 'Bring your own model provider key and choose how Harvie uses it.' },
  { id: 'memory', title: 'Memory', icon: Brain, placement: 'settings', page: MemoryPanel, description: 'Review the facts and preferences Harvie remembers about you.' },
] as const satisfies readonly SideEntry[];

export type SideView = typeof SIDE_NAVIGATION[number]['id'];
export const SIDE_LINKS: readonly (SideEntry & { id: SideView })[] = SIDE_NAVIGATION;
