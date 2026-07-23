"""
直接测试豆包API连通性，不依赖LangChain
"""
import requests
import os
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("LLM_API_KEY")
base_url = os.getenv("LLM_BASE_URL")
model = os.getenv("LLM_MODEL")

print(f"Base URL: {base_url}")
print(f"Model: {model}")
print(f"API Key: {api_key[:10]}...{api_key[-10:]}")
print()

url = f"{base_url}/chat/completions"
headers = {
    "Authorization": f"Bearer {api_key}",
    "Content-Type": "application/json"
}
data = {
    "model": model,
    "messages": [{"role": "user", "content": "你好，请用一句话介绍你自己"}],
    "temperature": 0.1
}

print("正在调用API...")
try:
    response = requests.post(url, headers=headers, json=data, timeout=30)
    print(f"状态码: {response.status_code}")
    if response.status_code == 200:
        result = response.json()
        answer = result["choices"][0]["message"]["content"]
        print(f"✅ 调用成功！")
        print(f"回答: {answer}")
    else:
        print(f"❌ 调用失败")
        print(f"错误信息: {response.text}")
except Exception as e:
    print(f"❌ 连接错误: {e}")
    print("\n可能的原因:")
    print("1. 模型名不是接入点ID（必须是ep-开头的）")
    print("2. 网络问题，需要开代理")
    print("3. API Key错误")
