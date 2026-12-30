import { expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AnswerRenderer } from "../components/AnswerRenderer";
import type { CitationItem } from "../types";

it("渲染标题、列表和表格，只让正文有效引用可点击", async () => {
  const open = vi.fn();
  const source = { citation_index: 1, doc_title: "指南", section_path: "首页" } as CitationItem;
  const text = [
    "## 使用说明", "", "- **要点 [1]**", "- 示意 [99]", "",
    "| 项目 | 结果 |","| --- | --- |","| 示例 | 原文 [1] |","",
    "`arr[1]`", "", "```js","let x = a[1];", "```", "",
    "<script>alert(0)</script>", "", "![image](https://example.invalid/x)", "[link](javascript:alert)"
  ].join("\n");
  const {container} = render(<AnswerRenderer text={text} citations={[source]} onOpenCitation={open}/>);
  expect(screen.getByRole("heading")).toHaveTextContent("使用说明");
  expect(screen.getByRole("table")).toBeInTheDocument();
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  expect(container.querySelector("pre code")).toHaveTextContent("a[1]");
  expect(container.querySelector("img,script,a[href]")).toBeNull();
  const buttons = screen.getAllByRole("button");
  expect(buttons).toHaveLength(2);
  await userEvent.click(buttons[1]);
  expect(open).toHaveBeenCalledWith(source);
});
