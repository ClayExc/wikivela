"""单独验证 LangChain LLM 网关。

脚本不会输出 API Key。配置缺失或调用失败时返回非零退出码，便于在 CI 或部署检查中
正确识别失败。
"""

from __future__ import annotations

import os
import sys


sys.path.insert(0, os.path.join(os.path.dirname(__file__), "backend"))


def main() -> int:
    try:
        from core.config import settings
        from core.llm import get_llm

        print(f"Base URL: {settings.llm_base_url}")
        print(f"Model: {settings.llm_model}")
        print("正在调用 LLM...")
        response = get_llm().invoke("你好，请用一句话介绍你自己")
        print(f"调用成功：{str(response.content)[:300]}")
        return 0
    except Exception as exc:
        print(f"调用失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
