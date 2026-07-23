# Personal Knowledge Base QA System

多模态个人知识库智能问答系统，基于 LangChain 1.x + ChromaDB 1.x + FastAPI 构建。

## 技术栈

- **后端**: FastAPI + Uvicorn
- **LLM框架**: LangChain 1.3.x (LCEL)
- **向量数据库**: ChromaDB 1.5.x (Rust重写版)
- **Embedding**: BGE-M3
- **Rerank**: BGE-Reranker-v2-m3
- **文档解析**: PyPDF + Unstructured

## 功能

- ✅ 多格式文档上传与解析 (PDF/Word/PPT/Excel/Markdown)
- ✅ 多路混合检索 (稠密向量 + BM25 + RRF融合)
- ✅ Rerank精排
- ✅ 多轮对话 + 流式输出
- ✅ 引用溯源
- ✅ RAGAS效果评估

## 快速开始

### 1. 环境准备
```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 2. 配置环境变量
```bash
copy .env.example .env
# 编辑 .env，填入 LLM_API_KEY
```

### 3. 启动服务
```bash
python run.py
```

访问 http://localhost:8000/docs 查看接口文档。

## 项目结构

```
├── backend/
│   ├── api/            # 接口层
│   ├── core/           # 配置、日志、异常、LLM
│   ├── services/       # 业务服务
│   ├── document_processor/  # 文档解析分块
│   ├── retriever/      # 检索融合
│   ├── chains/         # LangChain Chains
│   ├── vectorstore/    # 向量库
│   ├── cache/          # 缓存
│   └── models/         # 数据模型
├── data/
│   ├── uploads/        # 上传文件
│   └── chroma_db/      # 向量库持久化
├── tests/              # 测试
├── run.py              # 启动入口
└── ARCHITECTURE.md     # 详细架构设计
```

## 开发进度

- [x] Phase 0: 项目骨架 + 环境搭建
- [ ] Phase 1: 基础MVP (文档上传 + 基础问答)
- [ ] Phase 2: 检索增强 (BM25 + RRF + Rerank)
- [ ] Phase 3: 体验优化 (多轮对话 + 流式 + 缓存)
- [ ] Phase 4: 进阶功能 (语义分块 + 多格式)
- [ ] Phase 5: 评估体系
- [ ] Phase 6: 前端界面
