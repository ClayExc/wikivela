"""OpenAI Chat Completions 协议接入点与推荐模型预设（含 DeepSeek-V4-Flash 与 Qwen3-Reranker）。"""
from typing import Any, Literal

Provider = Literal["custom", "openai", "deepseek", "qwen", "zhipu", "hunyuan",
                   "gemini", "minimax", "nvidia", "litellm", "ollama"]

BASE_URLS: dict[Provider, str] = {
    "custom": "",
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "hunyuan": "https://api.hunyuan.cloud.tencent.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "minimax": "https://api.minimax.cn/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "litellm": "http://127.0.0.1:4000/v1",
    "ollama": "http://127.0.0.1:11434/v1",
}

RECOMMENDED_CHAT_MODELS: dict[str, dict[str, str]] = {
    "deepseek-v4-flash": {
        "provider": "deepseek",
        "model": "deepseek-v4-flash",
        "base_url": BASE_URLS["deepseek"],
        "role": "chat_and_extraction",
        "note": "默认推荐金融研报结构化抽取与低延迟问答模型（需自行配置密钥）",
    },
    "qwen-plus": {
        "provider": "qwen",
        "model": "qwen-plus",
        "base_url": BASE_URLS["qwen"],
        "role": "chat",
        "note": "通义千问中文长文档总结与问答备选",
    },
}

RERANKER_PRESETS: dict[str, dict[str, Any]] = {
    "qwen3-reranker": {
        "provider": "qwen",
        "model": "Qwen3-Reranker-8B",
        "base_url": "https://dashscope.aliyuncs.com/compatible-api/v1/reranks",
        "top_n": 12,
        "timeout_seconds": 8.0,
        "note": "推荐中文/金融精排模型，支持标准 /rerank 协议及超时自动回退 RRF",
    },
    "bge-reranker-v2-m3": {
        "provider": "openai_compatible",
        "model": "BAAI/bge-reranker-v2-m3",
        "base_url": "",
        "top_n": 12,
        "timeout_seconds": 8.0,
        "note": "开源自部署精排备选",
    },
}


def get_model_presets() -> dict[str, Any]:
    return {
        "chat_presets": RECOMMENDED_CHAT_MODELS,
        "reranker_presets": RERANKER_PRESETS,
    }
