import { Fragment } from "react";

export function AnswerText({
  content,
  streaming = false,
  citationCount = 0,
}: {
  content: string;
  streaming?: boolean;
  citationCount?: number;
}) {
  const parts = content.split(/(\[\d+\])/g);
  return (
    <p className="message-text">
      {parts.map((part, index) =>
        /^\[\d+\]$/.test(part) ? (
          Number(part.slice(1, -1)) >= 1 &&
          Number(part.slice(1, -1)) <= citationCount ? (
            <span className="citation-mark" key={`${part}-${index}`}>
              {part.slice(1, -1)}
            </span>
          ) : null
        ) : (
          <Fragment key={index}>{part}</Fragment>
        ),
      )}
      {streaming ? <span className="streaming-cursor" /> : null}
    </p>
  );
}

