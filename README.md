# Personal Knowledge Base QA System
# 个人知识库智能问答系统

基于 **LangChain 1.3 + ChromaDB 1.5 + FastAPI** 构建的多模态RAG智能问答系统
> 前沿版本：LangChain 1.x + ChromaDB 1.x（Rust重制版），踩坑即面试经验

## 技术栈（前沿版）

- **后端框架**: FastAPI + Uvicorn
- **LLM框架**: LangChain 1.3.x (LCEL 表达式语言)
- **向量数据库**: ChromaDB 1.5.x (底层Rust重写)
- **Embedding**: BGE-M3 (中文开源SOTA)
- **Reranker**: BGE-Reranker-v2-m3
- **文档解析**: Unstructured + PyPDF
- **大模型网关**: LiteLLM / OpenAI兼容接口

## 面试踩坑点汇总（开发过程中积累）

### ChromaDB 1.x 升级坑
1. **API大变**：0.x直接`Chroma()`创建，1.x必须先`PersistentClient`再`get_or_create_collection`
2. **persist()废弃**：1.x自动持久化，调用`persist()`会静默失败
3. **Rust底层**：Windows下安装需要Rust工具链，编译失败率高

### LangChain 1.x 升级坑
1. **导入路径全变**：`langchain.vectorstores` → `langchain_chroma`独立包
2. **Chain全面LCEL化**：`RetrievalQA`废弃，改用`create_retrieval_chain`
3. **多轮对话重构**：`ConversationalRetrievalChain`拆成两步组合

## 项目结构

```
personal-kb-qa-system/
├── backend/
│   ├── main.py                    # FastAPI主入口
│   ├── api/                       # 接口层
│   │   ├── chat.py                # 对话问答
│   │   └── document.py            # 文档管理
│   ├── core/                      # 核心配置
│   │   ├── config.py              # Pydantic配置
│   │   ├── logger.py              # 日志
│   │   └── llm.py                 # LLM/Embedding初始化
│   ├── document_processor/        # 文档解析分块
│   ├── retriever/                 # 多路召回+重排
│   ├── chains/                    # LangChain Chains (LCEL)
│   ├── evaluator/                 # RAGAS评估
│   ├── vectorstore/               # Chroma向量库封装
│   └── cache/                     # 缓存
├── frontend/                      # Next.js前端
├── data/
│   ├── uploads/                   # 上传文件
│   └── chroma_db/                 # 向量库持久化
├── tests/                         # 测试
├── requirements.txt               # 依赖（前沿版本）
└── README.md
```

## 快速开始

### 1. 创建虚拟环境
```bash
python -m venv venv
venv\Scripts\activate
```

### 2. 安装依赖
```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 3. 配置环境变量
```bash
copy .env.example .env
# 填入API Key
```

### 4. 启动服务
```bash
cd backend
uvicorn main:app --reload --port 8000
```

### 5. 接口文档
http://localhost:8000/docs

## 核心功能路线图

- [x] Phase 0: 项目骨架 + 前沿版本依赖
- [ ] Phase 1: 文档解析 + 基础向量检索 + 问答
- [ ] Phase 2: BM25稀疏检索 + RRF融合
- [ ] Phase 3: Reranker重排序
- [ ] Phase 4: 多轮对话 + 流式输出
- [ ] Phase 5: 多模态检索 (ColQwen2)
- [ ] Phase 6: RAGAS评估体系
- [ ] Phase 7: 前端界面

## 开发进度追踪（面试素材）

记录每个功能开发中遇到的版本兼容问题和解决方案：
- ChromaDB 1.x Windows编译问题：xxx
- LangChain 1.x API迁移：xxx
- Embedding模型下载慢：xxx
