import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ArrowRight,
  Compass,
  Cpu,
  Info,
  Search,
  Server,
  X,
} from 'lucide-react';
import { apiClient } from '@/services/apiClient';
import { API_ENDPOINTS } from '@/services/config';
import { fetchModelsCatalog } from '@/services/telemetryService';
import { NAV_ITEMS } from './navItems';
import { useAppState } from '@/hooks/useAppState';
import { cn } from '@/utils/cn';
import type {
  BackendUsageByProviderResponse,
  BackendUsageListResponse,
} from '@/services/telemetryService';

interface SearchResultItem {
  id: string;
  group: 'Pages' | 'Observed Models & Providers' | 'Recent Requests';
  title: string;
  subtitle: string;
  to: string;
  searchQuery?: string;
  badge?: string;
}

export function GlobalSearchBox({
  className,
  placeholder = 'Search pages, observed models, providers, request IDs…',
}: {
  className?: string;
  placeholder?: string;
}) {
  const navigate = useNavigate();
  const { globalSearch, setGlobalSearch, useMockData } = useAppState();
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const containerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Pull real configured models from GET /api/v1/models (zero invented models!)
  const modelsQuery = useQuery({
    queryKey: ['search', 'models', useMockData],
    queryFn: () => fetchModelsCatalog(),
    enabled: !useMockData,
    staleTime: 30_000,
    retry: 0,
  });

  // Pull real observed models/providers from GET /api/v1/usage/providers
  const providersQuery = useQuery({
    queryKey: ['search', 'providers', useMockData],
    queryFn: async () => {
      const res = await apiClient.get<BackendUsageByProviderResponse>(API_ENDPOINTS.usageProviders);
      return res.data;
    },
    enabled: !useMockData,
    staleTime: 30_000,
    retry: 0,
  });

  // Pull recent request IDs from GET /api/v1/usage
  const requestsQuery = useQuery({
    queryKey: ['search', 'requests', useMockData],
    queryFn: async () => {
      const res = await apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, {
        params: { page: 1, page_size: 25 },
      });
      return res.data;
    },
    enabled: !useMockData,
    staleTime: 30_000,
    retry: 0,
  });

  useEffect(() => {
    const onOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', onOutside);
    return () => document.removeEventListener('mousedown', onOutside);
  }, []);

  const results = useMemo<SearchResultItem[]>(() => {
    const q = globalSearch.trim().toLowerCase();
    const items: SearchResultItem[] = [];

    // 1. Navigation pages (always real & available)
    const matchedPages = NAV_ITEMS.filter(
      (n) =>
        !q ||
        n.label.toLowerCase().includes(q) ||
        n.subtitle.toLowerCase().includes(q) ||
        n.path.toLowerCase().includes(q),
    );
    for (const p of matchedPages.slice(0, q ? 6 : 4)) {
      items.push({
        id: `page:${p.path}`,
        group: 'Pages',
        title: p.label,
        subtitle: p.subtitle,
        to: p.path,
        badge: p.path,
      });
    }

    // 2. Real discovered models (GET /api/v1/models) & observed usage stats (GET /api/v1/usage/providers)
    const discovered = modelsQuery.data?.models ?? [];
    const observed = providersQuery.data?.providers ?? [];
    const seenKeys = new Set<string>();

    for (const m of discovered) {
      if (
        q &&
        !m.model.toLowerCase().includes(q) &&
        !m.provider.toLowerCase().includes(q) &&
        !m.id.toLowerCase().includes(q)
      ) {
        continue;
      }
      const key = `${m.provider}:${m.model}`;
      seenKeys.add(key);
      const usageMatch = observed.find((o) => o.provider === m.provider && o.model === m.model);
      items.push({
        id: `model:${key}`,
        group: 'Observed Models & Providers',
        title: m.model,
        subtitle: `${m.provider} • ${m.available ? 'Available' : 'Unavailable'}${usageMatch ? ` • ${usageMatch.request_count} req • ${usageMatch.total_tokens.toLocaleString('en-US')} tok` : ''}`,
        to: '/chat',
        badge: m.available ? m.provider : 'unavailable',
      });
    }

    const matchedObserved = observed.filter(
      (o) =>
        !seenKeys.has(`${o.provider}:${o.model}`) &&
        (!q ||
          o.model.toLowerCase().includes(q) ||
          o.provider.toLowerCase().includes(q)),
    );
    for (const o of matchedObserved) {
      items.push({
        id: `model:${o.provider}:${o.model}`,
        group: 'Observed Models & Providers',
        title: `${o.model}`,
        subtitle: `${o.provider} • ${o.request_count} request${o.request_count === 1 ? '' : 's'} • ${o.total_tokens.toLocaleString('en-US')} tokens${o.tokens_are_estimated ? ' (est.)' : ''}`,
        to: '/monitoring',
        searchQuery: o.model,
        badge: o.provider,
      });
    }

    // 3. Recent request IDs from backend usage logs (newest first)
    if (q) {
      const records = [...(requestsQuery.data?.records ?? [])].sort((a, b) => {
        const ta = new Date(a.started_at).getTime();
        const tb = new Date(b.started_at).getTime();
        if (!Number.isNaN(ta) && !Number.isNaN(tb)) return tb - ta;
        return b.started_at.localeCompare(a.started_at);
      });
      const matchedReqs = records.filter(
        (r) =>
          r.request_id.toLowerCase().includes(q) ||
          r.model.toLowerCase().includes(q) ||
          r.provider.toLowerCase().includes(q) ||
          r.status.toLowerCase().includes(q),
      );
      for (const r of matchedReqs.slice(0, 4)) {
        items.push({
          id: `req:${r.request_id}`,
          group: 'Recent Requests',
          title: r.request_id,
          subtitle: `${r.provider} / ${r.model} • ${r.total_tokens} tokens • ${r.status}`,
          to: '/monitoring',
          searchQuery: r.request_id,
          badge: r.status,
        });
      }
    }

    return items;
  }, [globalSearch, modelsQuery.data, providersQuery.data, requestsQuery.data]);

  useEffect(() => {
    setActiveIndex(0);
  }, [globalSearch, open]);

  const selectItem = (item: SearchResultItem) => {
    if (item.group === 'Pages') {
      setGlobalSearch('');
    } else if (item.searchQuery) {
      setGlobalSearch(item.searchQuery);
    }
    setOpen(false);
    inputRef.current?.blur();
    navigate(item.to);
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
      inputRef.current?.blur();
      return;
    }
    if (!open && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
      setOpen(true);
      return;
    }
    if (results.length === 0) return;

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % results.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((prev) => (prev - 1 + results.length) % results.length);
    } else if (e.key === 'Enter' && open) {
      e.preventDefault();
      const target = results[activeIndex];
      if (target) selectItem(target);
    }
  };

  const groups: SearchResultItem['group'][] = [
    'Pages',
    'Observed Models & Providers',
    'Recent Requests',
  ];

  const groupIcon = (g: SearchResultItem['group']) => {
    if (g === 'Pages') return Compass;
    if (g === 'Observed Models & Providers') return Cpu;
    return Activity;
  };

  let runningIdx = -1;

  return (
    <div ref={containerRef} className={cn('relative', className)}>
      <Search
        className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#A1A1AA]"
        aria-hidden="true"
      />
      <input
        ref={inputRef}
        type="text"
        value={globalSearch}
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setGlobalSearch(e.target.value);
          setOpen(true);
        }}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        aria-label="Global dashboard search"
        aria-expanded={open}
        aria-haspopup="listbox"
        role="combobox"
        aria-controls="tokenfuse-global-search-results"
        autoComplete="off"
        className="w-full rounded-xl border border-white/12 bg-white/[0.04] py-2 pl-9 pr-8 text-xs text-white placeholder:text-zinc-500 backdrop-blur-md transition focus:border-tf-primary/65 focus:bg-white/[0.07]"
      />
      {globalSearch && (
        <button
          type="button"
          onClick={() => {
            setGlobalSearch('');
            inputRef.current?.focus();
          }}
          aria-label="Clear search"
          className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#A1A1AA] hover:text-white"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}

      {open && (
        <div
          id="tokenfuse-global-search-results"
          role="listbox"
          className="absolute left-0 right-0 z-50 mt-2 max-h-[380px] overflow-y-auto rounded-2xl border border-tf-primary/40 bg-[#070B18] p-2 shadow-[0_24px_60px_-10px_rgba(0,0,0,0.98),0_0_30px_-10px_var(--tf-accent-glow)] backdrop-blur-2xl"
        >
          {/* Live model discovery source notice */}
          <div className="mb-2 flex items-start gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2 text-[10px] leading-relaxed text-[#A1A1AA]">
            <Info className="mt-0.5 h-3 w-3 shrink-0 text-tf-primary" />
            <span>
              {useMockData
                ? 'Demo mode active — showing navigation pages only. Switch to Live API mode to search real backend models.'
                : modelsQuery.isSuccess
                  ? `Model discovery connected (GET /api/v1/models): ${modelsQuery.data.available_count}/${modelsQuery.data.total} model(s) available.`
                  : providersQuery.isError
                    ? 'Backend unreachable — cannot query GET /api/v1/models.'
                    : 'Loading configured models from GET /api/v1/models…'}
            </span>
          </div>

          {results.length === 0 ? (
            <div className="px-4 py-6 text-center text-xs">
              <Server className="mx-auto mb-2 h-5 w-5 text-zinc-500" />
              <p className="font-medium text-white">No matches for &ldquo;{globalSearch}&rdquo;</p>
              <p className="mt-1 text-[11px] text-[#A1A1AA]">
                Try searching a page name (e.g. Budget, Chat, Settings) or an observed model/provider
                after sending a chat request.
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              {groups.map((groupName) => {
                const groupItems = results.filter((r) => r.group === groupName);
                if (groupItems.length === 0) return null;
                const Icon = groupIcon(groupName);
                return (
                  <div key={groupName}>
                    <p className="mb-1 flex items-center gap-1.5 px-2.5 text-[10px] font-semibold uppercase tracking-wider text-zinc-500">
                      <Icon className="h-3 w-3" />
                      {groupName}
                    </p>
                    <div className="space-y-0.5">
                      {groupItems.map((item) => {
                        runningIdx += 1;
                        const idx = runningIdx;
                        const active = idx === activeIndex;
                        return (
                          <button
                            key={item.id}
                            type="button"
                            role="option"
                            aria-selected={active}
                            onMouseEnter={() => setActiveIndex(idx)}
                            onClick={() => selectItem(item)}
                            className={cn(
                              'flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition',
                              active
                                ? 'bg-tf-primary/18 text-white ring-1 ring-tf-primary/40'
                                : 'text-[#A1A1AA] hover:bg-white/[0.06] hover:text-white',
                            )}
                          >
                            <div className="min-w-0">
                              <p className="truncate font-mono text-xs font-medium text-white">
                                {item.title}
                              </p>
                              <p className="truncate text-[10px] text-[#A1A1AA]">{item.subtitle}</p>
                            </div>
                            <div className="flex shrink-0 items-center gap-1.5">
                              {item.badge && (
                                <span className="rounded-md border border-white/10 bg-white/[0.04] px-1.5 py-0.5 font-mono text-[9px] text-tf-text">
                                  {item.badge}
                                </span>
                              )}
                              <ArrowRight className="h-3 w-3 text-tf-primary" />
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          <div className="mt-2 flex items-center justify-between border-t border-white/8 px-2.5 pt-2 text-[10px] text-zinc-500">
            <span>↑↓ Navigate • Enter Open • Esc Close</span>
            <span>{results.length} result{results.length === 1 ? '' : 's'}</span>
          </div>
        </div>
      )}
    </div>
  );
}
