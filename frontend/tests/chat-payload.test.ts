import { describe, expect, it } from "vitest";
import { buildChatPayload } from "../lib/chat-payload";

describe("buildChatPayload", () => {
  it("搜索全部资料时省略 filters 并让后端创建会话", () => {
    expect(
      buildChatPayload({
        query: "  如何构建 RAG？  ",
        sessionId: null,
        selectedDocIds: [],
        fileTypes: [],
        debugRetrieval: false,
      }),
    ).toEqual({
      query: "如何构建 RAG？",
      session_id: null,
      stream: false,
      debug_retrieval: false,
    });
  });

  it("只发送真实选择并稳定去重", () => {
    expect(
      buildChatPayload({
        query: "测试",
        sessionId: "session-1",
        selectedDocIds: ["doc-a", " doc-a ", "doc-b"],
        fileTypes: ["pdf", "pdf"],
        debugRetrieval: true,
      }),
    ).toMatchObject({
      session_id: "session-1",
      debug_retrieval: true,
      filters: {
        doc_ids: ["doc-a", "doc-b"],
        file_types: ["pdf"],
      },
    });
  });

  it("支持按 Office 文件类型缩小检索范围", () => {
    const payload = buildChatPayload({
      query: "汇总表格",
      sessionId: null,
      selectedDocIds: [],
      fileTypes: ["docx", "xlsx"],
      debugRetrieval: false,
    });

    expect(payload.filters).toEqual({
      doc_ids: [],
      file_types: ["docx", "xlsx"],
    });
  });
});
