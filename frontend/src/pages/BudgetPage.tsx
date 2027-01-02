import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { AlertTriangle, Coins, Info, ShieldCheck, Wallet } from 'lucide-react';
import { MetricCard } from '@/components/cards/MetricCard';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { Badge } from '@/components/cards/Badge';
import { EmptyState, ErrorState, KpiSkeletonGrid } from '@/components/cards/StateViews';
import {
  fetchBudgetHistory,
  fetchRawBudget,
  updateBudgetConfig,
  type BackendBudgetScopeStatus,
} from '@/services/telemetryService';
import { useAppState } from '@/hooks/useAppState';
import { formatCompactNumber, formatPercent, formatTimestamp } from '@/utils/format';

function warningTone(level: string): 'green' | 'orange' | 'red' | 'slate' {
  if (level === 'exhausted') return 'red';
  if (level === 'strong_warning' || level === 'warning') return 'orange';
  if (level === 'normal') return 'green';
  return 'slate';
}

function ScopeRow({ scope }: { scope: BackendBudgetScopeStatus }) {
  return (
    <div className="rounded-xl border border-white/10 bg-[#0A0A0A] p-4 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-mono text-xs font-semibold text-white">{scope.scope}</p>
          <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">{scope.scope_kind}</p>
        </div>
        <Badge tone={warningTone(scope.warning_level)} dot>
          {scope.warning_level}
        </Badge>
      </div>
      <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4 font-mono">
        <div>
          <span className="block text-[10px] text-[#A1A1AA]">Limit</span>
          <span className="text-white">{formatCompactNumber(scope.configured_budget_tokens)} tok</span>
        </div>
        <div>
          <span className="block text-[10px] text-[#A1A1AA]">Consumed</span>
          <span className="text-white">{formatCompactNumber(scope.consumed_tokens)} tok</span>
        </div>
        <div>
          <span className="block text-[10px] text-[#A1A1AA]">Remaining</span>
          <span className="text-[#4ADE80]">{formatCompactNumber(scope.remaining_tokens)} tok</span>
        </div>
        <div>
          <span className="block text-[10px] text-[#A1A1AA]">Blocked</span>
          <span className="text-tf-secondary-text">{scope.blocked_request_count}</span>
        </div>
      </div>
      {scope.recommendation && (
        <p className="rounded-lg border border-[#F59E0B]/30 bg-[#F59E0B]/8 px-3 py-1.5 text-[11px] text-[#FCD34D]">
          {scope.recommendation}
        </p>
      )}
    </div>
  );
}

export function BudgetPage() {
  const { useMockData, themePalette } = useAppState();
  const queryClient = useQueryClient();
  const budgetQuery = useQuery({
    queryKey: ['telemetry', 'budget', useMockData],
    queryFn: fetchRawBudget,
    enabled: !useMockData,
  });
  const historyQuery = useQuery({
    queryKey: ['telemetry', 'budgetHistory', useMockData],
    queryFn: fetchBudgetHistory,
    enabled: !useMockData,
  });

  const [reqLimit, setReqLimit] = useState('');
  const [taskLimit, setTaskLimit] = useState('');
  const [agentLimit, setAgentLimit] = useState('');
  const [globalLimit, setGlobalLimit] = useState('');
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (budgetQuery.data) {
      setGlobalLimit(String(budgetQuery.data.global_budget.configured_budget_tokens));
      setReqLimit(String(budgetQuery.data.request_token_limit));
      setTaskLimit(String(budgetQuery.data.tasks[0]?.configured_budget_tokens ?? 100000));
      setAgentLimit(String(budgetQuery.data.agents[0]?.configured_budget_tokens ?? 250000));
    }
  }, [budgetQuery.data]);

  const handleSaveLimits = async () => {
    setSaveMsg(null);
    const g = Number(globalLimit);
    const a = Number(agentLimit);
    const t = Number(taskLimit);
    const r = Number(reqLimit);
    if ([g, a, t, r].some((v) => !Number.isInteger(v) || v < 1)) {
      setSaveMsg('All limits must be positive integers.');
      return;
    }
    setSaving(true);
    try {
      await updateBudgetConfig({
        global_token_limit: g,
        agent_token_limit: a,
        task_token_limit: t,
        request_token_limit: r,
      });
      setSaveMsg('Budget limits saved & persisted to backend database.');
      void queryClient.invalidateQueries({ queryKey: ['telemetry'] });
      void historyQuery.refetch();
    } catch (err) {
      setSaveMsg(err instanceof Error ? err.message : 'Failed to save budget limits.');
    } finally {
      setSaving(false);
    }
  };

  if (useMockData) {
    return (
      <div className="rounded-2xl border border-[#F59E0B]/35 bg-[#F59E0B]/10 p-6 text-xs text-[#FCD34D]">
        <p className="font-semibold">Demo Mode is active.</p>
        <p className="mt-1">
          Switch to Live API mode in Settings to read the real <code>GET /api/v1/budget</code>{' '}
          Token Budget Guardian state from the shared FastAPI backend.
        </p>
      </div>
    );
  }

  if (budgetQuery.isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
      </div>
    );
  }

  if (budgetQuery.isError || !budgetQuery.data) {
    return (
      <ErrorState
        title="Data unavailable – backend integration pending."
        message={
          budgetQuery.error instanceof Error
            ? `${budgetQuery.error.message} (GET /api/v1/budget)`
            : 'Unable to fetch token budget state from backend.'
        }
        onRetry={() => void budgetQuery.refetch()}
      />
    );
  }

  const { global_budget: g, tasks, agents, request_token_limit } = budgetQuery.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-[#22C55E]/30 bg-[#22C55E]/8 px-4 py-3 text-xs text-[#86EFAC]">
        <div className="flex items-start gap-2.5">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#4ADE80]" />
          <p>
            <strong>Persistent Token Budget Guardian:</strong> Live accounting data from{' '}
            <code>GET /api/v1/budget</code>. Per-request limit:{' '}
            <strong>{formatCompactNumber(request_token_limit)} tokens</strong>. Changes saved below
            persist in the backend database across restarts without resetting consumption.
          </p>
        </div>
        <Badge tone={warningTone(g.warning_level)} dot>
          {g.warning_level}
        </Badge>
      </div>

      {/* Persistent Budget Limit Controls */}
      <SurfaceCard
        title="Configure Token Budget Limits"
        subtitle="Persisted via POST /api/v1/budget/config (never resets consumed tokens)"
      >
        <div className="flex flex-wrap items-end gap-3 text-xs">
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Global Limit</span>
            <input type="number" min={1} value={globalLimit} onChange={(e) => setGlobalLimit(e.target.value)} className="w-36 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Agent Limit</span>
            <input type="number" min={1} value={agentLimit} onChange={(e) => setAgentLimit(e.target.value)} className="w-36 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Task Limit</span>
            <input type="number" min={1} value={taskLimit} onChange={(e) => setTaskLimit(e.target.value)} className="w-36 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Per-Request Limit</span>
            <input type="number" min={1} value={reqLimit} onChange={(e) => setReqLimit(e.target.value)} className="w-36 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
          </label>
          <button
            type="button"
            disabled={saving}
            onClick={() => void handleSaveLimits()}
            className="tf-btn-primary rounded-lg px-4 py-1.5 text-xs font-medium disabled:opacity-50"
          >
            {saving ? 'Saving…' : 'Save Limits'}
          </button>
          {saveMsg && <span className="text-[11px] text-tf-text">{saveMsg}</span>}
        </div>
      </SurfaceCard>

      {/* Historical Budget Events */}
      <SurfaceCard
        title="Budget History"
        subtitle="Persisted configuration changes, threshold warnings, and blocked requests"
      >
        {(historyQuery.data?.events ?? []).length === 0 ? (
          <EmptyState
            title="No budget history events yet"
            description="Saving limits or hitting budget thresholds records historical events here."
          />
        ) : (
          <div className="space-y-2 text-xs">
            {(historyQuery.data?.events ?? []).slice(0, 10).map((ev) => (
              <div key={ev.event_id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-[#0A0A0A] px-3 py-2">
                <div>
                  <span className="font-mono text-[10px] uppercase text-tf-primary">{ev.event_type}</span>
                  <p className="text-[#E2E8F0]">{ev.detail}</p>
                </div>
                <span className="font-mono text-[10px] text-[#A1A1AA]">{formatTimestamp(ev.created_at)}</span>
              </div>
            ))}
          </div>
        )}
      </SurfaceCard>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Global Budget"
          value={`${formatCompactNumber(g.configured_budget_tokens)} tok`}
          icon={Wallet}
          accent="cyan"
          footer={`Per-request cap: ${formatCompactNumber(request_token_limit)} tok`}
        />
        <MetricCard
          title="Consumed Tokens"
          value={`${formatCompactNumber(g.consumed_tokens)} tok`}
          icon={Coins}
          accent="purple"
          footer={`Reserved in-flight: ${formatCompactNumber(g.reserved_tokens)} tok`}
        />
        <MetricCard
          title="Remaining Tokens"
          value={`${formatCompactNumber(g.remaining_tokens)} tok`}
          icon={ShieldCheck}
          accent="green"
          footer={`Blocked requests: ${g.blocked_request_count}`}
        />
        <MetricCard
          title="Usage Percentage"
          value={formatPercent(g.utilization_pct)}
          icon={AlertTriangle}
          accent={g.utilization_pct >= 75 ? 'red' : 'cyan'}
          footer={`Warning level: ${g.warning_level}`}
        />
      </div>

      <SurfaceCard
        title="Global Utilization"
        subtitle="Monitoring begins at 50% token budget utilization"
        accentTop
        action={<Badge tone={warningTone(g.warning_level)} dot>{g.warning_level}</Badge>}
      >
        <div className="space-y-3">
          <div className="flex flex-wrap justify-between text-xs font-mono">
            <span className="text-white">
              {formatCompactNumber(g.consumed_tokens)} / {formatCompactNumber(g.configured_budget_tokens)} tokens
            </span>
            <span className="text-[#A1A1AA]">{formatPercent(g.utilization_pct)}</span>
          </div>
          <div className="relative h-3.5 overflow-hidden rounded-full bg-[#171717]">
            <div
              className="h-full rounded-full transition-all duration-500"
              style={{
                width: `${Math.min(100, g.utilization_pct)}%`,
                background:
                  g.utilization_pct >= 90
                    ? themePalette.secondary
                    : g.utilization_pct >= 50
                      ? `linear-gradient(90deg, #F59E0B, ${themePalette.secondary})`
                      : `linear-gradient(90deg, ${themePalette.primary}, #22C55E)`,
              }}
            />
          </div>
          {g.recommendation && (
            <p className="text-xs text-[#FCD34D]">{g.recommendation}</p>
          )}
        </div>
      </SurfaceCard>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <SurfaceCard title="Agent Scopes" subtitle="Token accounting per tracked agent">
          {agents.length === 0 ? (
            <EmptyState
              title="No agent scopes recorded"
              description="Agent budgets appear once agent-tagged requests hit the gateway."
            />
          ) : (
            <div className="space-y-3">
              {agents.map((a) => (
                <ScopeRow key={a.scope} scope={a} />
              ))}
            </div>
          )}
        </SurfaceCard>

        <SurfaceCard title="Task Scopes" subtitle="Token accounting per tracked task">
          {tasks.length === 0 ? (
            <EmptyState
              title="No task scopes recorded"
              description="Task budgets appear once task-tagged requests hit the gateway."
            />
          ) : (
            <div className="space-y-3">
              {tasks.map((t) => (
                <ScopeRow key={t.scope} scope={t} />
              ))}
            </div>
          )}
        </SurfaceCard>
      </div>
    </div>
  );
}
