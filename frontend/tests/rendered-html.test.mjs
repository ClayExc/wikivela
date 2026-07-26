import assert from "node:assert/strict";
import test from "node:test";

async function render(pathname = "/") {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", `${process.pid}-${Date.now()}`);
  const { default: worker } = await import(workerUrl.href);

  return worker.fetch(
    new Request(`http://localhost${pathname}`, {
      headers: { accept: "text/html" },
    }),
    {
      ASSETS: {
        fetch: async () => new Response("Not found", { status: 404 }),
      },
    },
    {
      waitUntil() {},
      passThroughOnException() {},
    },
  );
}

test("server-renders the knowledge chat workspace", async () => {
  const response = await render("/");
  assert.equal(response.status, 200);
  const html = await response.text();

  assert.match(html, /<title>知问 · 个人知识库工作台<\/title>/i);
  assert.match(html, /从资料中找到答案/);
  assert.match(html, /选择知识来源/);
  assert.match(html, /来源与检索/);
  assert.doesNotMatch(html, /codex-preview|Your site is taking shape/);
});

test("server-renders the document management route", async () => {
  const response = await render("/documents");
  assert.equal(response.status, 200);
  const html = await response.text();

  assert.match(html, /<title>文档管理 · 知问<\/title>/i);
  assert.match(html, /管理你的资料/);
  assert.match(html, /拖放文件到这里/);
  assert.match(html, /文档库/);
});
