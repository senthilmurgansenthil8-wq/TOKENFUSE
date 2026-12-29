import { useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Code2,
  Info,
  KeyRound,
  Loader2,
  Send,
  ShieldAlert,
} from 'lucide-react';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { Badge } from '@/components/cards/Badge';
import { sendGatewayChat } from '@/services/gatewayService';
import { getApiBaseUrl } from '@/services/apiClient';
import { API_ENDPOINTS } from '@/services/config';
import { formatCurrency, formatLatency } from '@/utils/format';
import type { ChatGatewayResponse } from '@/types/api';

const MODEL_PRESETS = ['mock-v1'];

export function ChatTesterPanel() {
  const queryClient = useQueryClient();
  const [prompt, setPrompt] = useState('Explain in two sentences how TOKENFUSE prevents runaway AI agent loops.');
  const [model, setModel] = useState('mock-v1');
  const [maxTokens, setMaxTokens] = useState('256');
  // Session-only memory state — never persisted to localStorage or URL.
  const [apiKey, setApiKey] = useState('');
  const [showRaw, setShowRaw] = useState(false);

  const [isSending, setIsSending] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [result, setResult] = useState<ChatGatewayResponse | null>(null);

  const targetUrl = `${getApiBaseUrl()}${API_ENDPOINTS.chat}`;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmedPrompt = prompt.trim();
    if (!trimmedPrompt) {
      setErrorMsg('Please enter a prompt message before sending.');
      return;
    }
    const parsedMax = maxTokens.trim() === '' ? undefined : Number(maxTokens);
    if (parsedMax !== undefined && (!Number.isInteger(parsedMax) || parsedMax < 1 || parsedMax > 4096)) {
      setErrorMsg('Max tokens must be a whole number between 1 and 4,096 (backend ChatRequest limit).');
      return;
    }

    setErrorMsg(null);
    setResult(null);
    setIsSending(true);
    try {
      const response = await sendGatewayChat(
        {
          model: model.trim() || 'mock-v1',
          messages: [{ role: 'user', content: trimmedPrompt }],
          ...(parsedMax !== undefined ? { max_tokens: parsedMax } : {}),
        },
        { apiKey },
      );
      setResult(response);
      void queryClient.invalidateQueries({ queryKey: ['telemetry'] });
      void queryClient.invalidateQueries({ queryKey: ['search'] });
    } catch (err) {
      setErrorMsg(
        err instanceof Error
          ? err.message
          : 'Unable to contact backend chat endpoint.',
      );
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Schema alignment notice */}
      <div className="flex items-start gap-2.5 rounded-xl border border-tf-primary/30 bg-tf-primary/8 px-4 py-3 text-xs text-tf-text">
        <Info className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="space-y-1">
          <p>
            <strong>Real Backend Endpoint:</strong> This tester sends real HTTP requests to{' '}
            <code className="rounded bg-[#0A0A0A] px-1.5 py-0.5 font-mono text-[11px] text-[#FFFFFF]">
              POST {targetUrl}
            </code>{' '}
            using the strict <code>ChatRequest</code> schema verified in{' '}
            <code>backend/app/models.py</code> (logical model: <code>mock-v1</code>).
          </p>
          <p className="text-[11px] text-tf-text/80">
            Schema: <code>model</code> (<code>mock-v1</code>), <code>messages</code>, <code>max_tokens</code> (1–4,096).
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        {/* Request composer */}
        <SurfaceCard
          title="Gateway Chat Request Tester"
          subtitle="Send a live request through the TOKENFUSE FastAPI gateway"
          action={<Badge tone="cyan">LIVE HTTP</Badge>}
        >
          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
            <label className="block space-y-1.5 text-xs">
              <span className="font-medium text-[#A1A1AA]">User Prompt</span>
              <textarea
                rows={4}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Enter a test message to send to POST /api/v1/chat…"
                className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] p-3 text-xs text-[#FFFFFF] placeholder:text-slate-600 focus:border-tf-primary/60"
              />
            </label>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1.5 text-xs">
                <span className="font-medium text-[#A1A1AA]">Model</span>
                <input
                  list="tokenfuse-model-presets"
                  type="text"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 font-mono text-xs text-[#FFFFFF]"
                />
                <datalist id="tokenfuse-model-presets">
                  {MODEL_PRESETS.map((m) => (
                    <option key={m} value={m} />
                  ))}
                </datalist>
              </label>

              <label className="block space-y-1.5 text-xs">
                <span className="font-medium text-[#A1A1AA]">Max Tokens (1–4,096)</span>
                <input
                  type="number"
                  min={1}
                  max={4096}
                  value={maxTokens}
                  onChange={(e) => setMaxTokens(e.target.value)}
                  className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 font-mono text-xs text-[#FFFFFF]"
                />
              </label>
            </div>

            <label className="block space-y-1.5 text-xs">
              <span className="flex items-center gap-1.5 font-medium text-[#A1A1AA]">
                <KeyRound className="h-3.5 w-3.5" />
                API Key (session memory only — optional if backend auth is disabled)
              </span>
              <input
                type="password"
                autoComplete="off"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="tf_dev_… (never saved to localStorage)"
                className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 font-mono text-xs text-[#FFFFFF] placeholder:text-slate-600"
              />
            </label>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <button
                type="submit"
                disabled={isSending}
                className="tf-btn-gradient inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold text-white disabled:opacity-60"
              >
                {isSending ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Sending Request…
                  </>
                ) : (
                  <>
                    <Send className="h-3.5 w-3.5" />
                    Send to Backend
                  </>
                )}
              </button>

              {apiKey && (
                <button
                  type="button"
                  onClick={() => setApiKey('')}
                  className="text-[11px] text-[#A1A1AA] hover:text-tf-secondary-text"
                >
                  Clear key from memory
                </button>
              )}
            </div>
          </form>
        </SurfaceCard>

        {/* Response inspector */}
        <SurfaceCard
          title="Backend Response & Metering"
          subtitle="Real HTTP output and TOKENFUSE interception metadata"
          action={
            result && (
              <button
                type="button"
                onClick={() => setShowRaw((p) => !p)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1 text-[11px] text-[#A1A1AA] hover:text-[#FFFFFF]"
              >
                <Code2 className="h-3.5 w-3.5" />
                {showRaw ? 'Formatted' : 'Raw JSON'}
              </button>
            )
          }
        >
          {errorMsg && (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-xl border border-tf-secondary/35 bg-tf-secondary/10 p-4 text-xs text-tf-secondary-text"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="space-y-1">
                <p className="font-semibold">Request Failed</p>
                <p className="leading-relaxed">{errorMsg}</p>
                <p className="text-[11px] text-tf-secondary-text/80">
                  Ensure the FastAPI backend is running at <code>{getApiBaseUrl()}</code> (configurable in Settings).
                </p>
              </div>
            </div>
          )}

          {!isSending && !errorMsg && !result && (
            <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-700/60 bg-[#0A0A0A]/60 px-6 py-12 text-center text-xs">
              <Send className="mb-2.5 h-6 w-6 text-slate-500" />
              <p className="font-medium text-[#FFFFFF]">No live request sent yet</p>
              <p className="mt-1 max-w-xs text-[#A1A1AA]">
                Submit a prompt on the left to test real connectivity and metering headers from your backend.
              </p>
            </div>
          )}

          {isSending && (
            <div className="flex flex-col items-center justify-center gap-2 py-14 text-xs text-[#A1A1AA]">
              <Loader2 className="h-6 w-6 animate-spin text-tf-primary" />
              <span>Awaiting response from {API_ENDPOINTS.chat}…</span>
            </div>
          )}

          {result && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge tone="green" dot>
                  <CheckCircle2 className="mr-0.5 h-3 w-3" />
                  HTTP {result.httpStatus}
                </Badge>
                <Badge tone="cyan">{formatLatency(result.clientLatencyMs)} round-trip</Badge>
                {result.tokenfuse?.loopDetected && (
                  <Badge tone="red" dot>
                    <ShieldAlert className="mr-0.5 h-3 w-3" />
                    Loop Flagged
                  </Badge>
                )}
              </div>

              {showRaw ? (
                <pre className="max-h-72 overflow-auto rounded-xl border border-slate-700/50 bg-[#000000] p-3.5 font-mono text-[11px] text-[#E2E8F0]">
                  {JSON.stringify(result.raw, null, 2)}
                </pre>
              ) : (
                <div className="rounded-xl border border-slate-700/45 bg-[#0A0A0A]/90 p-4 text-xs leading-relaxed text-[#FFFFFF] whitespace-pre-wrap">
                  {result.replyText}
                </div>
              )}

              {result.tokenfuse && (
                <div className="grid grid-cols-2 gap-2.5 text-xs sm:grid-cols-3">
                  {[
                    ['Request ID', result.tokenfuse.requestId],
                    ['Provider', result.tokenfuse.provider],
                    ['Storage Source', result.tokenfuse.storageSource],
                    ['Input Tokens', result.tokenfuse.inputTokens.toLocaleString('en-US')],
                    ['Output Tokens', result.tokenfuse.outputTokens.toLocaleString('en-US')],
                    ['Total Tokens', result.tokenfuse.totalTokens.toLocaleString('en-US')],
                    ['Cost (USD)', formatCurrency(result.tokenfuse.costUsd, result.tokenfuse.currency || 'USD', 6)],
                    ['Gateway Latency', formatLatency(result.tokenfuse.latencyMs)],
                    ['Pricing Version', result.tokenfuse.pricingVersion],
                  ].map(([label, val]) => (
                    <div
                      key={label}
                      className="rounded-lg border border-slate-700/40 bg-[#111111]/80 p-2.5"
                    >
                      <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">{label}</p>
                      <p className="mt-0.5 truncate font-mono text-[11px] font-medium text-[#FFFFFF]">
                        {val}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </SurfaceCard>
      </div>
    </div>
  );
}
