"""答案引用编号校验与流式过滤。

复用并精简自本人原项目 ``personal-kb-qa-system/backend/chains/citations.py``：
确保模型或回答拼装产生的 ``[N]`` 引用严格落在 ``1..source_count`` 范围内，
跨分片流式输出时也不会放行越界编号。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


_CITATION_PATTERN = re.compile(r"`+|~{3,}|\[(\d+)\]")
_PARTIAL_CITATION_PATTERN = re.compile(r"(?:\[\d*|[`]+|~+)\Z")


@dataclass(frozen=True)
class CitationValidation:
    answer: str
    total: int
    valid: int
    removed_numbers: list[int] = field(default_factory=list)

    @property
    def invalid(self) -> int:
        return self.total - self.valid


def validate_citations(answer: str, source_count: int | set[int]) -> CitationValidation:
    stream = CitationStreamFilter(source_count)
    stream.feed(answer)
    return stream.finish()[1]


class CitationStreamFilter:
    """在引用编号跨流式分片时安全过滤越界引用。"""

    def __init__(self, source_count: int | set[int]):
        self.source_count = source_count
        self._pending = ""
        self._code = ""
        self._total = 0
        self._valid = 0
        self._removed: list[int] = []
        self._answer_parts: list[str] = []

    def _replace(self, match: re.Match[str]) -> str:
        raw = match.group(0)
        if match.group(1) is None:
            if not self._code:
                self._code = raw
            elif raw == self._code or (len(self._code) >= 3 and raw.startswith(self._code)):
                self._code = ""
            return raw
        if self._code:
            return raw
        self._total += 1
        number = int(match.group(1))
        allowed = self.source_count
        if (number in allowed if isinstance(allowed, set) else 1 <= number <= allowed):
            self._valid += 1
            return match.group(0)
        self._removed.append(number)
        return ""

    def feed(self, chunk: str) -> str:
        combined = self._pending + chunk
        self._pending = ""
        partial = _PARTIAL_CITATION_PATTERN.search(combined)
        if partial is not None:
            self._pending = partial.group(0)
            combined = combined[: partial.start()]
        output = _CITATION_PATTERN.sub(self._replace, combined)
        if output:
            self._answer_parts.append(output)
        return output

    def finish(self) -> tuple[str, CitationValidation]:
        tail = self._pending
        self._pending = ""
        if tail:
            self._answer_parts.append(tail)
        return tail, CitationValidation(
            answer="".join(self._answer_parts),
            total=self._total,
            valid=self._valid,
            removed_numbers=list(self._removed),
        )
