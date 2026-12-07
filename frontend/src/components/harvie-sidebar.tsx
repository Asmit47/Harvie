'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { LogOut, Settings2 } from 'lucide-react';
import { SignOutButton, useUser } from '@clerk/nextjs';
import { api } from '@/lib/api';
import { SIDE_LINKS, type SideView } from '@/lib/side-navigation';

export interface HarvieSidebarProps {
  userId: string;
  activeView: SideView;
  onNavigate: (view: SideView) => void;
}

export function HarvieSidebar({ userId, activeView, onNavigate }: HarvieSidebarProps) {
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsRef = useRef<HTMLDivElement>(null);
  const settingsButton = useRef<HTMLButtonElement>(null);
  const { user, isLoaded } = useUser();

  const unreadQuery = useQuery({
    queryKey: ['feed-unread', userId],
    queryFn: () => api.getFeed(false),
    refetchInterval: 60_000,
    retry: 1,
  });
  const unreadCount = unreadQuery.data?.unread_count ?? 0;

  useEffect(() => {
    if (!settingsOpen) return;
    function dismiss(event: MouseEvent | KeyboardEvent) {
      if (event instanceof KeyboardEvent && event.key === 'Escape') {
        setSettingsOpen(false);
        settingsButton.current?.focus();
      } else if (event instanceof MouseEvent && settingsRef.current && !settingsRef.current.contains(event.target as Node)) {
        setSettingsOpen(false);
      }
    }
    document.addEventListener('mousedown', dismiss);
    document.addEventListener('keydown', dismiss);
    return () => {
      document.removeEventListener('mousedown', dismiss);
      document.removeEventListener('keydown', dismiss);
    };
  }, [settingsOpen]);

  const navigate = (view: SideView) => {
    setSettingsOpen(false);
    onNavigate(view);
  };
  const settingsActive = SIDE_LINKS.some((link) => link.id === activeView && link.placement === 'settings');
  const badge = <span className="grid min-w-4 place-items-center rounded-full bg-[#bed9a4] px-1 text-[9px] font-semibold leading-4 text-zinc-950">{unreadCount > 9 ? '9+' : unreadCount}</span>;

  return (
    <aside className="fixed inset-y-0 left-0 z-50 flex w-[60px] flex-col items-center border-r border-white/[0.07] bg-[#101210] py-5 select-none max-md:inset-x-3 max-md:top-3 max-md:bottom-auto max-md:h-14 max-md:w-auto max-md:flex-row max-md:rounded-xl max-md:border max-md:px-2 max-md:py-1" aria-label="Sidebar navigation">
      <nav className="mt-[22vh] flex w-full flex-col items-center gap-5 pt-1 max-md:mt-0 max-md:w-auto max-md:flex-row max-md:gap-1 max-md:pt-0" aria-label="Main navigation">
        {SIDE_LINKS.filter((link) => link.placement === 'rail').map(({ title, icon: Icon, id, unreadBadge }) => (
          <button
            key={id}
            type="button"
            onClick={() => navigate(id)}
            aria-label={unreadBadge && unreadCount ? `${title}, ${unreadCount} unread` : title}
            title={title}
            aria-current={activeView === id ? 'page' : undefined}
            className={`group relative grid size-11 place-items-center rounded-[16px] border transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#91ad77] ${activeView === id ? 'border-[#a5be8d]/20 bg-[#a5be8d]/10 text-[#d3e2c6]' : 'border-transparent text-zinc-400 hover:bg-white/[0.06] hover:text-zinc-100'}`}
          >
            <Icon size={21} strokeWidth={1.65} aria-hidden="true" />
            {unreadBadge && unreadCount > 0 && <span className="absolute top-0 right-0" aria-hidden="true">{badge}</span>}
            <span aria-hidden="true" className="pointer-events-none absolute left-[52px] z-[60] hidden rounded-md border border-white/10 bg-[#1b1e19] px-2.5 py-1.5 text-[11px] font-medium text-white opacity-0 shadow-xl transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100 md:block">
              {title}
            </span>
          </button>
        ))}
      </nav>

      <div ref={settingsRef} className="relative mt-auto max-md:ml-auto max-md:mt-0">
        <button
          ref={settingsButton}
          type="button"
          onClick={() => setSettingsOpen((open) => !open)}
          aria-label="Settings"
          aria-expanded={settingsOpen}
          aria-controls={settingsOpen ? 'workspace-settings' : undefined}
          title="Settings"
          className={`grid size-10 place-items-center rounded-xl transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#91ad77] ${settingsOpen || settingsActive ? 'bg-[#a5be8d]/10 text-[#d3e2c6]' : 'text-zinc-400 hover:bg-white/[0.07] hover:text-white'}`}
        >
          <Settings2 size={18} strokeWidth={1.7} aria-hidden="true" />
        </button>

        <AnimatePresence>
          {settingsOpen && (
            <motion.section
              id="workspace-settings"
              aria-label="Settings menu"
              initial={{ opacity: 0, x: -5, y: 5, scale: 0.98 }}
              animate={{ opacity: 1, x: 0, y: 0, scale: 1 }}
              exit={{ opacity: 0, x: -5, y: 5, scale: 0.98 }}
              transition={{ duration: 0.14 }}
              className="absolute bottom-0 left-[52px] z-[70] w-[260px] max-w-[calc(100vw-32px)] overflow-hidden rounded-xl border border-white/10 bg-[#171a16] p-2 text-white shadow-2xl shadow-black/50 max-md:top-[calc(100%+12px)] max-md:right-0 max-md:bottom-auto max-md:left-auto"
            >
              <div className="flex items-center gap-3 rounded-lg px-2.5 py-2.5">
                <div className="grid size-9 shrink-0 place-items-center overflow-hidden rounded-full border border-white/10 bg-white/[0.06] text-xs text-zinc-300">
                  {isLoaded && user?.imageUrl ? <img src={user.imageUrl} alt="" className="size-full object-cover" /> : (user?.firstName?.[0] ?? 'U').toUpperCase()}
                </div>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-medium text-zinc-100">{isLoaded ? (user?.fullName ?? user?.firstName ?? 'Your account') : 'Loading account…'}</p>
                  <p className="mt-0.5 truncate text-[11px] text-zinc-500">{user?.primaryEmailAddress?.emailAddress ?? ''}</p>
                </div>
              </div>
              <div className="my-1 border-t border-white/[0.07]" />
              <nav aria-label="Settings pages">
                {SIDE_LINKS.filter((link) => link.placement === 'settings').map(({ title, id, icon: Icon, unreadBadge }) => (
                  <button type="button" key={id} onClick={() => navigate(id)} aria-current={activeView === id ? 'page' : undefined}
                    className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2.5 text-left text-sm text-zinc-300 transition-colors hover:bg-white/[0.06] hover:text-white focus-visible:outline-[#91ad77] aria-[current=page]:bg-[#a5be8d]/10 aria-[current=page]:text-[#d3e2c6]">
                    <Icon size={16} strokeWidth={1.7} aria-hidden="true" /> {title}
                    {unreadBadge && unreadCount > 0 && <span className="ml-auto">{badge}<span className="sr-only"> unread</span></span>}
                  </button>
                ))}
              </nav>
              <div className="my-1 border-t border-white/[0.07]" />
              <SignOutButton>
                <button type="button" className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs text-zinc-400 transition-colors hover:bg-white/[0.06] hover:text-white">
                  <LogOut size={15} strokeWidth={1.7} /> Sign out
                </button>
              </SignOutButton>
            </motion.section>
          )}
        </AnimatePresence>
      </div>

    </aside>
  );
}
