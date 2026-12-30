"""用一条固定提示检查当前流式对话配置，不读取知识库。"""
import argparse
import sys

import httpx

from backend.core.config import Settings
from backend.core.providers import BASE_URLS
from backend.qa.llm_client import OpenAICompatibleLLMClient


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="仅列出预设，不发送请求")
    args = parser.parse_args()
    if args.list:
        for name, url in BASE_URLS.items():
            print(name, url or "自定义")
        return 0
    cfg = Settings()
    client = OpenAICompatibleLLMClient(cfg)
    if not client.configured:
        parser.error("缺少对话配置，请检查服务商、地址、模型及密钥")
    try:
        response = "".join(client.stream_chat(
            system_prompt="这是连接测试，请简短作答。", user_prompt="请只回复 OK"
        ))
    except httpx.HTTPStatusError as exc:
        print(f"请求失败 HTTP {exc.response.status_code}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        print(f"未收到完整回答 ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(f"{cfg.llm_provider} 已收到完整流式正文，共 {len(response)} 个字符")
    return 0


if __name__ == "__main__":
    sys.exit(main())
