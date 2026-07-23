"""
环境验证脚本
运行: python test_env.py
验证所有核心依赖是否正常
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

print("=" * 50)
print("🔍 开始验证环境...")
print("=" * 50)

errors = []

# 1. 测试基础框架
print("\n[1/5] 测试基础框架...")
try:
    import fastapi
    import uvicorn
    import pydantic
    print(f"  ✅ FastAPI: {fastapi.__version__}")
    print(f"  ✅ Pydantic: {pydantic.__version__}")
except Exception as e:
    errors.append(f"基础框架: {e}")
    print(f"  ❌ 错误: {e}")

# 2. 测试LangChain
print("\n[2/5] 测试LangChain...")
try:
    import langchain
    import langchain_core
    import langchain_community
    print(f"  ✅ LangChain: {langchain.__version__}")
    print(f"  ✅ LangChain-Core: {langchain_core.__version__}")
except Exception as e:
    errors.append(f"LangChain: {e}")
    print(f"  ❌ 错误: {e}")

# 3. 测试ChromaDB
print("\n[3/5] 测试ChromaDB...")
try:
    import chromadb
    from langchain_chroma import Chroma
    print(f"  ✅ ChromaDB: {chromadb.__version__}")
    print(f"  ✅ langchain-chroma: 导入成功")
except Exception as e:
    errors.append(f"ChromaDB: {e}")
    print(f"  ❌ 错误: {e}")

# 4. 测试文档解析
print("\n[4/5] 测试文档解析...")
try:
    import pypdf
    import docx
    print(f"  ✅ PyPDF: {pypdf.__version__}")
    print(f"  ✅ python-docx: 导入成功")
except Exception as e:
    errors.append(f"文档解析: {e}")
    print(f"  ❌ 错误: {e}")

# 5. 测试工具库
print("\n[5/5] 测试工具库...")
try:
    import numpy
    import pandas
    import jieba
    import tiktoken
    from loguru import logger
    print(f"  ✅ NumPy: {numpy.__version__}")
    print(f"  ✅ Pandas: {pandas.__version__}")
    print(f"  ✅ Jieba/Tiktoken/Loguru: 导入成功")
except Exception as e:
    errors.append(f"工具库: {e}")
    print(f"  ❌ 错误: {e}")

# 总结
print("\n" + "=" * 50)
if errors:
    print(f"❌ 发现 {len(errors)} 个问题:")
    for i, err in enumerate(errors, 1):
        print(f"  {i}. {err}")
else:
    print("✅ 所有依赖验证通过！")
    print("\n🚀 启动服务命令: python run.py")
    print("📖 接口文档: http://localhost:8000/docs")
print("=" * 50)
