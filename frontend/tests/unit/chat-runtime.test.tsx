import React from "react";
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useChatStore } from "@/stores/chat";
import { useAuthStore } from "@/stores/auth";
import { sessionsApi, streamChat } from "@/services/api/chat";

vi.mock("@/services/api/chat", () => ({
  sessionsApi: { create: vi.fn(async () => ({id:"s1",title:"Question"})), list: vi.fn(async () => [{id:"s1",title:"Question"}]), messages: vi.fn(async () => ({messages: [], nextBefore: null})) },
  streamChat: vi.fn(),
}));
afterEach(() => { useChatStore.getState().reset(); useAuthStore.getState().setTokens(null); vi.clearAllMocks(); });

function View() {
  const { busy, messages } = useChatStore();
  return <div>{busy ? "running" : "idle"}{messages.map(m => m.content).join("|")}</div>;
}

describe("route-independent chat runtime", () => {
  it("prepends one page, ignores duplicate requests, and discards a page after switching conversations", async () => {
    const recent = { id: "m3", role: "assistant" as const, content: "Latest answer" };
    const earlier = { id: "m2", role: "user" as const, content: "Earlier question" };
    vi.mocked(sessionsApi.messages).mockResolvedValueOnce({ messages: [recent], nextBefore: "m3" });
    await useChatStore.getState().select("s1");
    let finish!: (page: Awaited<ReturnType<typeof sessionsApi.messages>>) => void;
    vi.mocked(sessionsApi.messages).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const anchor = vi.fn();
    const first = useChatStore.getState().loadOlder(anchor);
    await useChatStore.getState().loadOlder(anchor);
    expect(sessionsApi.messages).toHaveBeenCalledTimes(2);
    finish({ messages: [earlier, recent], nextBefore: "m2" });
    await first;
    expect(anchor).toHaveBeenCalledTimes(1);
    expect(useChatStore.getState().messages).toEqual([earlier, recent]);

    vi.mocked(sessionsApi.messages).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const pending = useChatStore.getState().loadOlder(anchor);
    await useChatStore.getState().select("s2");
    finish({ messages: [earlier], nextBefore: null });
    await pending;
    expect(anchor).toHaveBeenCalledTimes(1);
    expect(useChatStore.getState()).toMatchObject({ sessionId: "s2", messages: [], loadingOlder: false, nextBefore: null });
  });

  it("keeps the cursor for retry after a history request fails", async () => {
    const latest = { id: "m2", role: "assistant" as const, content: "Latest answer" };
    vi.mocked(sessionsApi.messages).mockResolvedValueOnce({ messages: [latest], nextBefore: "m2" });
    await useChatStore.getState().select("s1");
    vi.mocked(sessionsApi.messages).mockRejectedValueOnce(new Error("fixture offline"));
    await useChatStore.getState().loadOlder(() => {});
    expect(useChatStore.getState()).toMatchObject({ olderError: true, nextBefore: "m2", messages: [latest] });
    vi.mocked(sessionsApi.messages).mockResolvedValueOnce({ messages: [{ id: "m1", role: "user", content: "Earlier question" }], nextBefore: null });
    await useChatStore.getState().loadOlder(() => {});
    expect(useChatStore.getState().messages.map(message => message.id)).toEqual(["m1", "m2"]);
    expect(useChatStore.getState().olderError).toBe(false);
  });

  it("moves a continued conversation first while running and keeps server order after refresh", async () => {
    const old = {id:"old",title:"Earlier",status:"active",created_at:"2026-01-01T00:00:00Z",updated_at:"2026-01-01T00:00:00Z"};
    const newer = {...old,id:"newer",title:"Later",created_at:"2026-01-02T00:00:00Z",updated_at:"2026-01-02T00:00:00Z"};
    useChatStore.setState({sessions:[newer, old],sessionId:"newer"});
    await useChatStore.getState().select("old");
    expect(useChatStore.getState().sessions.map(s => s.id)).toEqual(["newer","old"]);
    let finish!: () => void;
    vi.mocked(streamChat).mockImplementation(async (_, id, emit) => {
      expect(id).toBe("old");
      await new Promise<void>(resolve => { finish = resolve; });
      emit("run_finished", {run_id:"r1",session_id:"old",status:"completed"});
    });
    vi.mocked(sessionsApi.list).mockResolvedValueOnce([old, newer]);
    const execution = useChatStore.getState().send("Follow-up", "quick");
    expect(useChatStore.getState().busy).toBe(true);
    expect(useChatStore.getState().sessions.map(s => s.id)).toEqual(["old","newer"]);
    finish(); await execution;
    await Promise.resolve();
    expect(useChatStore.getState().sessions.map(s => s.id)).toEqual(["old","newer"]);
    expect(useChatStore.getState().sessionId).toBe("old");
  });

  it("keeps a stable error code and the old conversation after model timeout", async () => {
    useChatStore.setState({ sessionId: "old-session", messages: [{role:"assistant",content:"old answer"}] });
    vi.mocked(streamChat).mockImplementation(async (_, sessionId, emit) => {
      expect(sessionId).toBe("old-session");
      emit("error", {code:"MODEL_TIMEOUT", message:"PRIVATE_DIAGNOSTIC"});
    });
    await useChatStore.getState().send("follow-up", "deep");
    expect(useChatStore.getState().error).toBe("MODEL_TIMEOUT");
    expect(useChatStore.getState().busy).toBe(false);
    expect(useChatStore.getState().notice).toBe("");
    expect(useChatStore.getState().messages[0].content).toBe("old answer");
    expect(useChatStore.getState().sessionId).toBe("old-session");
    vi.mocked(streamChat).mockImplementation(async (_, __, emit) => {
      emit("answer_delta", {delta:"recovered"});
      emit("run_finished", {run_id:"r2", session_id:"old-session", status:"completed"});
    });
    await useChatStore.getState().send("retry", "deep");
    expect(useChatStore.getState().error).toBeNull();
    expect(useChatStore.getState().messages.at(-1)?.content).toBe("recovered");
  });

  it("continues after the page unmounts and restores the answer on return", async () => {
    let emit!: Parameters<typeof streamChat>[2], finish!: () => void;
    let signal!: AbortSignal;
    vi.mocked(streamChat).mockImplementation(async (_,__,callback,options) => {
      emit = callback; signal = options!.signal!;
      await new Promise<void>(resolve => { finish = resolve; });
    });
    const view = render(<View/>);
    let execution!: Promise<void>;
    await act(async () => { execution = useChatStore.getState().send("Question", "deep"); });
    expect(screen.getByText(/running/)).toBeInTheDocument();
    view.unmount();
    expect(signal.aborted).toBe(false);
    emit("answer_delta", {delta:"completed off-page"});
    emit("run_finished", {run_id:"r1",session_id:"s1",status:"completed"});
    finish(); await execution;
    render(<View/>);
    expect(screen.getByText(/completed off-page/)).toBeInTheDocument();
    expect(useChatStore.getState().busy).toBe(false);
    expect(useChatStore.getState().mode).toBe("deep");
  });

  it("still cancels when Stop is explicitly requested", async () => {
    vi.mocked(streamChat).mockImplementation(async (_,__,___,options) => {
      await new Promise<void>((_,reject) => options!.signal!.addEventListener("abort", () => reject(new DOMException("Stopped","AbortError")), {once:true}));
    });
    const execution = useChatStore.getState().send("Question", "quick");
    await Promise.resolve();
    useChatStore.getState().stop();
    await execution;
    expect(useChatStore.getState().busy).toBe(false);
    expect(useChatStore.getState().notice).toBe("stopped");
  });

  it("cancels and clears state on identity changes; ignores late callbacks", async () => {
    let emit!: Parameters<typeof streamChat>[2];
    vi.mocked(streamChat).mockImplementation(async (_,__,callback,options) => {
      emit = callback;
      await new Promise<void>((_,reject) => options!.signal!.addEventListener("abort", () => reject(new DOMException("Stopped","AbortError")), {once:true}));
    });
    const execution = useChatStore.getState().send("private question", "deep");
    await Promise.resolve();
    useAuthStore.getState().setTokens({access_token:"other-user",refresh_token:"other",token_type:"bearer",expires_in:60});
    emit("answer_delta", {delta:"must not leak"});
    await execution;
    expect(useChatStore.getState().messages).toEqual([]);
    expect(useChatStore.getState().busy).toBe(false);
  });
});
