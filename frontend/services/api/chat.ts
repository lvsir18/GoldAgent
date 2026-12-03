import { authenticatedFetch, apiClient, apiEnvelope } from "./client";
import type { Session } from "@/types/api";

type SavedMessage = { id: string; role: "user" | "assistant"; content: string };

export const sessionsApi = {
  list: () => apiClient<Session[]>("/sessions"),
  create: (title = "新会话") => apiClient<Session>("/sessions", { method: "POST", body: JSON.stringify({ title }) }),
  messages: async (id: string, before?: string) => {
    const params = new URLSearchParams({ limit: "10" });
    if (before) params.set("before", before);
    const { data, meta } = await apiEnvelope<SavedMessage[], { next_before?: string | null }>(`/sessions/${id}/messages?${params}`);
    return { messages: data, nextBefore: meta?.next_before ?? null };
  },
  rename: (id: string, title: string) => apiClient<Session>(`/sessions/${id}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  remove: (id: string) => apiClient<{ deleted: boolean }>(`/sessions/${id}`, { method: "DELETE" }),
};

export async function streamChat(message: string, sessionId: string | null, onEvent: (event: string, payload: Record<string, unknown>) => void, options?: { signal?: AbortSignal; mode?: string }) {
  const response = await authenticatedFetch("/chat/stream", { method: "POST", signal: options?.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message, session_id: sessionId, mode: options?.mode ?? "quick" }) });
  if (!response.ok || !response.body) throw new Error(`Chat stream failed: HTTP ${response.status}`);
  const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
  const parse = (block: string) => { let event = "message"; const data: string[] = []; for (const line of block.split(/\r?\n/)) { if (line.startsWith("event:")) event = line.slice(6).trim(); if (line.startsWith("data:")) data.push(line.slice(5).trim()); } if (!data.length) return; let payload; try { payload = JSON.parse(data.join("\n")); } catch { onEvent("error", { message: "Invalid SSE payload" }); return; } onEvent(event, payload); };
  try {
    while (true) { const { value, done } = await reader.read(); if (done) break; buffer += decoder.decode(value, { stream: true }); const parts = buffer.split(/\r?\n\r?\n/); buffer = parts.pop() ?? ""; parts.forEach(parse); }
    buffer += decoder.decode();
    if (buffer.trim()) parse(buffer);
  } finally { await reader.cancel().catch(() => undefined); reader.releaseLock(); }
}
