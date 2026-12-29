import { useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import {
  AlertTriangle,
  Bot,
  Info,
  KeyRound,
  Loader2,
  Send,
  ShieldAlert,
  Trash2,
  User,
} from 'lucide-react';
import { Badge } from '@/components/cards/Badge';
import { sendGatewayChat } from '@/services/gatewayService';
import { getApiBaseUrl, hasSessionApiToken, setSessionApiToken } from '@/services/apiClient';
import { API_ENDPOINTS } from '@/services/config';
import { formatCurrency, formatLatency } from '@/utils/format';
import type { ChatGatewayMessage, GatewayMeteringMeta } from '@/types/api';

interface ConversationEntry {
  id: string;
  role: 'user' | 'assistant' | 'error';
  content: string;
  timestamp: string;
  meta?: GatewayMeteringMeta;
  httpStatus?: number;
  roundTripMs?: number;
}

const MODEL_PRESETS = ['mock-v1'];

export function AiChatPage() {
  const [messages, setMessages] = useState<ConversationEntry[]>([]);
  const [input, setInput] = useState('');
  const [model, setModel] = useState('mock-v1');
  const [provider, setProvider] = useState('');
  const [apiKeyDraft, setApiKeyDraft] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  const scrollToEnd = () => {
    setTimeout(() => endRef.current?.scrollIntoView({ behavior: 'smooth' }), 40);
  };

  const applySessionKey = (val: string) => {
    setApiKeyDraft(val);
    setSessionApiToken(val);
  };

  const sendMessage = async (e?: FormEvent) => {
    e?.preventDefault();
    const text = input.trim();
    if (!text || isSending) return;

    setErrorBanner(null);
    const userEntry: ConversationEntry = {
      id: `usr_${Date.now()}`,
      role: 'user',
      content: text,
      timestamp: new Date().toISOString(),
    };

    const nextHistory = [...messages, userEntry];
    setMessages(nextHistory);
    setInput('');
    setIsSending(true);
    scrollToEnd();

    const apiMessages: ChatGatewayMessage[] = nextHistory
      .filter((m) => m.role === 'user' || m.role === 'assistant')
      .map((m) => ({
        role: m.role === 'user' ? 'user' : 'assistant',
        content: m.content,
      }));

    try {
      const response = await sendGatewayChat(
        {
          model: model.trim() || 'mock-v1',
          messages: apiMessages,
          ...(provider.trim() ? { provider: provider.trim() } : {}),
        },
        { apiKey: apiKeyDraft || undefined },
      );

      setMessages((prev) => [
        ...prev,
        {
          id: response.tokenfuse?.requestId || `ast_${Date.now()}`,
          role: 'assistant',
          content: response.replyText,
          timestamp: new Date().toISOString(),
          meta: response.tokenfuse,
          httpStatus: response.httpStatus,
          roundTripMs: response.clientLatencyMs,
        },
      ]);
      scrollToEnd();
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : 'Unable to reach POST /v1/chat/completions.';
      setErrorBanner(msg);
      setMessages((prev) => [
        ...prev,
        {
          id: `err_${Date.now()}`,
          role: 'error',
          content: msg,
          timestamp: new Date().toISOString(),
        },
      ]);
      scrollToEnd();
    } finally {
      setIsSending(false);
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void sendMessage();
    }
  };

  const totalSessionTokens = messages.reduce((sum, m) => sum + (m.meta?.totalTokens ?? 0), 0);
  const totalSessionCost = messages.reduce((sum, m) => sum + (m.meta?.costUsd ?? 0), 0);

  return (
    <div className="space-y-5">
      {/* Contract alignment notice */}
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-[#00A3FE]/30 bg-[#00A3FE]/8 px-4 py-3 text-xs text-[#7DD3FC]">
        <div className="flex items-start gap-2.5">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#00A3FE]" />
          <div className="space-y-0.5">
            <p>
              <strong>Verified Backend Endpoint:</strong> Sending messages to{' '}
              <code className="rounded bg-[#0A0A0A] px-1.5 py-0.5 font-mono text-[11px] text-white">
                POST {getApiBaseUrl()}
                {API_ENDPOINTS.chatCompletions}
              </code>
              .
            </p>
          <p className="text-[11px] text-[#A1A1AA]">
            Use logical model <code>mock-v1</code> for the local shared backend.
          </p>
          </div>
        </div>
        <div className="flex items-center gap-2 font-mono text-[11px]">
          <Badge tone="cyan">Tokens: {totalSessionTokens.toLocaleString('en-US')}</Badge>
          <Badge tone="green">Cost: {formatCurrency(totalSessionCost, 'USD', 6)}</Badge>
        </div>
      </div>

      {/* Model & session auth bar */}
      <div className="tf-surface grid grid-cols-1 gap-3 rounded-2xl p-4 sm:grid-cols-2 lg:grid-cols-4">
        <label className="block space-y-1 text-xs">
          <span className="font-medium text-[#A1A1AA]">Model</span>
          <input
            list="ai-chat-models"
            type="text"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            className="w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 py-2 font-mono text-xs text-white focus:border-[#00A3FE]"
          />
          <datalist id="ai-chat-models">
            {MODEL_PRESETS.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </label>

        <label className="block space-y-1 text-xs">
          <span className="font-medium text-[#A1A1AA]">Provider (optional)</span>
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            className="w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 py-2 text-xs text-white focus:border-[#00A3FE]"
          >
            <option value="">Auto-route by model</option>
            <option value="openai">OpenAI</option>
            <option value="anthropic">Anthropic</option>
            <option value="google">Google</option>
            <option value="groq">Groq</option>
            <option value="mistral">Mistral</option>
            <option value="bedrock">Amazon Bedrock</option>
            <option value="mock">Backend Mock Provider (dev)</option>
          </select>
        </label>

        <label className="block space-y-1 text-xs">
          <span className="flex items-center gap-1 font-medium text-[#A1A1AA]">
            <KeyRound className="h-3 w-3" />
            Session API Key (memory only)
          </span>
          <input
            type="password"
            autoComplete="off"
            value={apiKeyDraft}
            onChange={(e) => applySessionKey(e.target.value)}
            placeholder={hasSessionApiToken() ? 'Key loaded in memory' : 'Required if AUTH_ENABLED=true'}
            className="w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 py-2 font-mono text-xs text-white placeholder:text-zinc-600 focus:border-[#00A3FE]"
          />
        </label>

        <div className="flex items-end">
          <button
            type="button"
            onClick={() => {
              setMessages([]);
              setErrorBanner(null);
            }}
            disabled={messages.length === 0 && !errorBanner}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-[#FF2E88]/35 bg-[#FF2E88]/10 px-3 py-2 text-xs font-medium text-[#FF6EB0] transition hover:bg-[#FF2E88]/20 disabled:opacity-40"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear Conversation
          </button>
        </div>
      </div>

      {/* Chat thread */}
      <div className="tf-surface flex min-h-[420px] flex-col rounded-2xl">
        <div className="flex-1 space-y-4 overflow-y-auto p-5 max-h-[540px]">
          {messages.length === 0 && (
            <div className="flex h-full min-h-[260px] flex-col items-center justify-center text-center">
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-[#00A3FE]/35 bg-[#00A3FE]/10 text-[#00A3FE]">
                <Bot className="h-6 w-6" />
              </div>
              <h2 className="text-sm font-semibold text-white">Start a real AI Gateway session</h2>
              <p className="mt-1 max-w-md text-xs text-[#A1A1AA]">
                Messages are sent directly to your FastAPI backend. Each reply displays the real
                Request ID, token consumption, cost, provider, model, and loop status returned by
                TOKENFUSE.
              </p>
            </div>
          )}

          {messages.map((m) => (
            <div
              key={m.id}
              className={`flex gap-3 ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              {m.role !== 'user' && (
                <div
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border ${
                    m.role === 'error'
                      ? 'border-[#FF2E88]/40 bg-[#FF2E88]/15 text-[#FF2E88]'
                      : 'border-[#00A3FE]/40 bg-[#00A3FE]/15 text-[#00A3FE]'
                  }`}
                >
                  {m.role === 'error' ? (
                    <AlertTriangle className="h-4 w-4" />
                  ) : (
                    <Bot className="h-4 w-4" />
                  )}
                </div>
              )}

              <div
                className={`max-w-[82%] space-y-2 rounded-2xl border px-4 py-3 text-xs leading-relaxed ${
                  m.role === 'user'
                    ? 'border-[#00A3FE]/40 bg-[#00A3FE]/15 text-white'
                    : m.role === 'error'
                      ? 'border-[#FF2E88]/40 bg-[#FF2E88]/12 text-[#FF9AC8]'
                      : 'border-white/10 bg-[#111111] text-white'
                }`}
              >
                <p className="whitespace-pre-wrap">{m.content}</p>

                {m.meta && (
                  <div className="flex flex-wrap items-center gap-1.5 border-t border-white/10 pt-2 font-mono text-[10px]">
                    <Badge tone="cyan">{m.meta.requestId}</Badge>
                    <Badge tone="slate">
                      {m.meta.provider} / {m.meta.model}
                    </Badge>
                    <Badge tone="purple">
                      In {m.meta.inputTokens} • Out {m.meta.outputTokens} • Total {m.meta.totalTokens}
                    </Badge>
                    <Badge tone="green">
                      {formatCurrency(m.meta.costUsd, m.meta.currency || 'USD', 6)}
                    </Badge>
                    <Badge tone="slate">{formatLatency(m.meta.latencyMs)}</Badge>
                    {m.meta.loopDetected && (
                      <Badge tone="red" dot>
                        <ShieldAlert className="mr-0.5 h-3 w-3" />
                        Loop Flagged
                      </Badge>
                    )}
                  </div>
                )}

                {!m.meta && m.httpStatus && (
                  <p className="border-t border-white/10 pt-1.5 font-mono text-[10px] text-[#A1A1AA]">
                    HTTP {m.httpStatus} • {formatLatency(m.roundTripMs ?? 0)}
                  </p>
                )}
              </div>

              {m.role === 'user' && (
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-[#171717] text-white">
                  <User className="h-4 w-4" />
                </div>
              )}
            </div>
          ))}

          {isSending && (
            <div className="flex items-center gap-3 text-xs text-[#A1A1AA]">
              <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-[#00A3FE]/35 bg-[#00A3FE]/10 text-[#00A3FE]">
                <Loader2 className="h-4 w-4 animate-spin" />
              </div>
              <span>Awaiting response from {API_ENDPOINTS.chatCompletions}…</span>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {/* Input bar */}
        <form onSubmit={(e) => void sendMessage(e)} className="border-t border-white/10 p-4">
          {errorBanner && (
            <p role="alert" className="mb-2.5 text-[11px] text-[#FF6EB0]">
              Last error: {errorBanner}
            </p>
          )}
          <div className="flex items-end gap-3">
            <textarea
              rows={2}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="Type your message… (Enter to send, Shift+Enter for newline)"
              className="flex-1 resize-none rounded-xl border border-white/12 bg-[#0A0A0A] px-3.5 py-2.5 text-xs text-white placeholder:text-zinc-500 focus:border-[#00A3FE]"
            />
            <button
              type="submit"
              disabled={isSending || !input.trim()}
              className="tf-btn-primary inline-flex h-[42px] shrink-0 items-center gap-2 rounded-xl px-5 text-xs font-semibold disabled:opacity-45"
            >
              {isSending ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Send className="h-4 w-4" />
              )}
              Send
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
