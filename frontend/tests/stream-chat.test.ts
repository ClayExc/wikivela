import { afterEach, describe, expect, it, vi } from "vitest";
import { streamChat, type ChatRequest } from "../lib/api";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("streamChat", () => {
  it("能够解析跨网络分片的 SSE 状态、增量和完成事件", async () => {
    const encoder = new TextEncoder();
    const chunks = [
      'event: meta\ndata: {"session_id":"session-1"}\n\nevent: sta',
      'tus\ndata: {"stage":"retrieving","message":"正在检索"}\n\n',
      'event: delta\ndata: {"content":"增量"}\n\n',
      'event: delta\ndata: {"content":"回答"}\n\n',
      'event: done\ndata: {"answer":"增量回答","sources":[],"session_id":"session-1","usage":{"prompt_tokens":1,"completion_tokens":2,"total_tokens":3},"elapsed":0.2}\n\n',
    ];
    const body = new ReadableStream({
      start(controller) {
        chunks.forEach((chunk) => controller.enqueue(encoder.encode(chunk)));
        controller.close();
      },
    });
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(body, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        }),
      ),
    );
    const statuses: string[] = [];
    const deltas: string[] = [];
    const payload: ChatRequest = {
      query: "测试",
      session_id: null,
      stream: false,
      debug_retrieval: false,
    };

    const result = await streamChat(payload, {
      onStatus: (status) => statuses.push(status.message),
      onDelta: ({ content }) => deltas.push(content),
    });

    expect(statuses).toEqual(["正在检索"]);
    expect(deltas.join("")).toBe("增量回答");
    expect(result.session_id).toBe("session-1");
    expect(result.usage.total_tokens).toBe(3);
  });
});
