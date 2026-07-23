"""
项目启动入口
直接运行: python run.py
"""
import sys
import os

# ========== 国内镜像配置（必须在导入其他模块前设置） ==========
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

# 添加backend目录到Python路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

import uvicorn

if __name__ == "__main__":
    print("=" * 50)
    print("🚀 个人知识库智能问答系统启动中...")
    print("📖 接口文档: http://localhost:8000/docs")
    print("=" * 50)

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_dirs=["backend"]
    )
