import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AnswerText } from "../components/answer-text";

describe("AnswerText", () => {
  it("只展示存在对应来源的引用编号", () => {
    const { container } = render(
      <AnswerText
        content="有效来源[1]，另一个有效来源[3]，不存在的来源[4]。"
        citationCount={3}
      />,
    );

    expect(screen.getByText("1")).toHaveClass("citation-mark");
    expect(screen.getByText("3")).toHaveClass("citation-mark");
    expect(container).not.toHaveTextContent("[4]");
    expect(container.querySelectorAll(".citation-mark")).toHaveLength(2);
  });

  it("历史记录没有来源映射时不展示孤立引用", () => {
    const { container } = render(
      <AnswerText content="旧回答[1][9]" citationCount={0} />,
    );

    expect(container).toHaveTextContent("旧回答");
    expect(container.querySelectorAll(".citation-mark")).toHaveLength(0);
    expect(container).not.toHaveTextContent("[1]");
    expect(container).not.toHaveTextContent("[9]");
  });
});
