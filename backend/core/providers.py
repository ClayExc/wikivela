"""OpenAI Chat Completions 协议接入点。模型名由部署者选择。"""
from typing import Literal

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
