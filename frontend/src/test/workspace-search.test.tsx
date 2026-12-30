import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, it, expect, vi } from "vitest";
import { WorkspaceSearch } from "../components/WorkspaceSearch";
import { api } from "../lib/api";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("忽略迟到的旧结果，按方向键和 Enter 打开当前命中，Esc 关闭", async () => {
  const user = userEvent.setup();
  vi.spyOn(api, "recentDocuments").mockResolvedValue([]);
  const select = vi.fn(), close = vi.fn();
  const row = { kb_id:"a", kb_name:"设计", doc_id:"1", version_id:"v", updated_at:"", title:"目录" };
  let finish!: (rows: typeof row[]) => void;
  const search = vi.spyOn(api, "searchDocuments")
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce([row, {...row, doc_id:"2",title:"操作手册"}]);
  render(<WorkspaceSearch open onSelect={select} onClose={close} />);
  const input = screen.getByRole("combobox");
  await user.type(input, "甲");
  await waitFor(() => expect(search).toHaveBeenCalledTimes(1));
  await user.type(input, "乙");
  await screen.findByText("操作手册");
  expect(search.mock.calls[0][1]?.aborted).toBe(true);
  finish([{...row, title:"过期文档"}]);
  await user.keyboard("{ArrowDown}{Enter}");
  expect(select).toHaveBeenCalledWith(expect.objectContaining({doc_id:"2"}));
  expect(screen.queryByText("过期文档")).toBeNull();
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledTimes(2);
});
