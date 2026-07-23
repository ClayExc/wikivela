# 多模态个人知识库智能问答系统 - 技术架构设计

> 版本：v3.0
> 日期：2026-07-23

---

## 第一部分：产品视角

### 一、产品定位

本系统是一款本地可部署的个人知识库智能问答工具，帮助用户将分散在PDF、Word、PPT、Markdown等各类文档中的知识进行统一管理，通过自然语言提问的方式快速获取文档中的信息，并自动标注答案来源，解决"文档太多找不到信息"的痛点。

### 二、核心功能

| 功能模块 | 功能描述 | 用户价值 |
|---------|---------|---------|
| 文档管理 | 支持多格式文档上传、自动解析、智能分块、增量更新 | 一键导入各类文档，无需手动整理 |
| 智能问答 | 自然语言提问，自动从知识库中检索相关内容并生成答案 | 不用逐页翻找，提问即得答案 |
| 引用溯源 | 每个答案都标注来源文件名和页码，可点击跳转验证 | 答案可信，可追溯，不担心AI胡说八道 |
| 多轮对话 | 支持上下文连续提问，自动理解指代词 | 像和人聊天一样追问细节 |
| 流式输出 | 答案逐字生成，首字响应快 | 不用等待完整答案生成，体验流畅 |
| 知识库管理 | 查看文档列表、删除文档、查看统计信息 | 清晰管理自己的知识库 |

### 三、用户使用流程

```
用户使用流程：
1. 上传文档 → 系统自动解析、分块、建立索引
2. 输入问题 → 系统自动检索相关内容
3. 生成答案 → 逐字流式输出，附带引用来源
4. 追问细节 → 结合上下文继续提问
5. 验证来源 → 点击引用跳转到原文档对应位置
```

### 四、产品特性

1. **本地部署**：所有数据和模型都在本地运行，数据不出本机，隐私安全
2. **开箱即用**：嵌入式数据库，无需额外部署Redis、ES等中间件
3. **多格式支持**：支持PDF、Word、PPT、Excel、Markdown、TXT等常见格式
4. **答案可信**：所有答案都来自上传的文档，标注来源，不编造内容
5. **中文优化**：针对中文语言特点优化分块、检索和生成效果

---

## 第二部分：程序员视角

### 五、技术栈选型与原理

#### 5.1 核心框架选型

| 组件 | 选型 | 版本 | 选型理由 |
|------|------|------|---------|
| Web框架 | FastAPI | 0.115.x | 原生异步支持，性能接近Go标准库；自动生成OpenAPI文档；Pydantic类型校验，减少运行时错误 |
| LLM框架 | LangChain | 1.3.x | 1.x版本全面转向LCEL表达式语言，Chain组合灵活；原生支持流式输出；生态最完善，组件丰富 |
| 向量数据库 | ChromaDB | 1.5.x | 1.x版本底层用Rust重写，性能比0.x提升3-5倍；嵌入式无需额外部署；支持元数据过滤、增量更新 |
| Embedding模型 | BAAI/bge-m3 | - | 智源开源中文SOTA模型，支持稠密+稀疏+多粒度三种向量；单模型支持8192长上下文；中文效果优于OpenAI text-embedding系列 |
| Rerank模型 | BAAI/bge-reranker-v2-m3 | - | 交叉编码器架构，比双塔Bi-Encoder准确率高15-25%；支持长文档；中文效果优于同级别其他模型 |
| 文档解析 | Unstructured + PyPDF | 0.24.x | Unstructured提供20+格式统一解析接口；PyPDF纯Python无依赖，解析速度快 |

#### 5.2 检索算法原理

##### 5.2.1 稠密向量检索（Dense Retrieval）
- **原理**：通过双塔神经网络将文本映射到1024维高维向量空间，计算向量间的余弦相似度衡量语义相关性
- **模型**：BGE-M3，使用对比学习在大规模中文语料上训练
- **优势**：能够理解同义表达、语义相关内容，不依赖精确关键词匹配
- **局限**：对精确数字、专有名词、缩写的匹配效果较差，存在向量空间偏移问题

##### 5.2.2 稀疏检索（BM25）
- **原理**：基于词频-逆文档频率（TF-IDF）改进的概率检索模型，是信息检索领域的经典算法
- **核心公式**：
  ```
  Score(Q,D) = Σ IDF(q_i) * (f(q_i,D) * (k1 + 1)) / (f(q_i,D) + k1 * (1 - b + b * |D|/avgdl))
  ```
  - `k1`：词频饱和度参数，控制词频对分数的影响，通常取1.2-2.0
  - `b`：文档长度归一化参数，通常取0.75
  - `avgdl`：集合中文档平均长度
- **优势**：精确关键词匹配能力强，对数字、专有名词、缩写匹配效果好
- **局限**：无法理解语义，同义词召回能力差

##### 5.2.3 RRF结果融合算法
- **为什么需要融合**：稠密检索和稀疏检索各有优劣，单独使用都有短板，融合可以优势互补
- **为什么不用分数加权**：不同检索器的分数分布差异极大——余弦相似度在[0,1]区间，BM25分数无上限，加权融合需要复杂的归一化，效果不稳定
- **RRF原理**：基于排名的融合算法，不依赖分数绝对值，只看文档在各个召回列表中的排名
- **核心公式**：
  ```
  RRF_score(d) = Σ 1/(k + rank_i(d))
  ```
  - `k`：平滑常数，通常取60，避免排名靠后的文档分数过低
  - `rank_i(d)`：文档d在第i个召回列表中的排名（从1开始）
- **算法优势**：实现简单，对异常分数不敏感，鲁棒性强，在大多数场景下效果优于复杂的分数融合方法

##### 5.2.4 Rerank精排
- **为什么需要精排**：粗排阶段为了速度使用双塔模型，Query和Document分别编码，没有交互，准确率有限；精排阶段可以用更重的模型提升准确率
- **Cross-Encoder原理**：将Query和Document拼接后一起输入Transformer，通过多层自注意力让两者充分交互，直接输出0-1之间的相关性分数
- **与Bi-Encoder的区别**：
  - Bi-Encoder：Query和Document分别独立编码，速度快（O(1)复杂度），适合粗排召回TopN
  - Cross-Encoder：Query和Document交互编码，速度慢（O(n)复杂度），但准确率高，适合对TopN结果精排
- **处理流程**：粗排召回Top20 → Cross-Encoder批量计算相关性分数 → 取Top5送入LLM
- **阈值过滤**：相关性分数低于0.3的文档直接丢弃，避免无关上下文干扰LLM生成

#### 5.3 分块策略原理

| 分块策略 | 原理 | 适用场景 | 推荐参数 |
|---------|------|---------|---------|
| 递归字符分块 | 按分隔符优先级递归切分（段落→句子→字符），优先在自然语义边界切分，保持语义完整性 | 通用场景、结构化文档 | chunk_size=512字符，overlap=50字符 |
| 语义分块 | 计算相邻句子的Embedding余弦相似度，当相似度低于阈值时进行切分 | 长文档、叙事性文本 | 相似度阈值=0.7 |
| 父子文档分块 | 存储两种粒度的块：父块（大，2048字符）用于检索保证上下文完整，子块（小，256字符）用于精确匹配，检索到子块时返回对应的父块给LLM | 需要精确匹配同时需要完整上下文的场景 | 父块2048，子块256 |

**分块大小选择原理**：
- 块太小：上下文不完整，语义丢失，检索到的内容无法回答问题
- 块太大：包含太多无关噪声，向量语义偏移，浪费LLM上下文窗口
- 经验值：中文512字符约等于128-150个Token，兼顾语义完整性和检索精度，是大多数场景的最优值
- 重叠（overlap）：块之间保留50-100字符重叠，避免句子被切断导致语义不连贯

---

### 六、分层架构设计

#### 6.1 架构总览

```
┌─────────────────────────────────────────────────────────────────┐
│                         接入层 (Access Layer)                    │
│  REST API  ·  SSE流式响应  ·  文件上传  ·  CORS跨域  ·  请求限流  │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                         接口层 (API Layer)                       │
│  参数校验  ·  请求解析  ·  响应封装  ·  异常处理  ·  版本控制      │
│  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐                 │
│  │ 对话接口│  │ 文档接口│  │ 知识库 │  │ 评估接口│                 │
│  └────────┘  └────────┘  └────────┘  └────────┘                 │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                        业务层 (Service Layer)                    │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │                    Query理解引擎                           │  │
│  │  指代消解  ·  Query改写  ·  HyDE假设文档生成  ·  意图分类    │  │
│  └───────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │                    检索融合引擎                           │  │
│  │  稠密检索  ·  BM25稀疏  ·  多模态检索  ·  RRF融合  · Rerank │  │
│  └───────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │                    文档处理引擎                           │  │
│  │  多格式解析  ·  智能分块  ·  元数据提取  ·  批量向量化      │  │
│  └───────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │                    问答生成引擎                           │  │
│  │  Prompt工程  ·  上下文压缩  ·  引用溯源  ·  幻觉检测  · 流式 │  │
│  └───────────────────────────────────────────────────────────┘  │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │                    效果评估引擎                           │  │
│  │  RAGAS指标计算  ·  测试集管理  ·  A/B对比  ·  错误分析      │  │
│  └───────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                        数据层 (Data Layer)                       │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐         │
│  │ ChromaDB │  │  SQLite  │  │  文件系统 │  │  多级缓存 │         │
│  │ 向量数据  │  │  元数据   │  │ 原始文档  │  │ L1内存/L2磁盘│      │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘         │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                      基础设施层 (Infra Layer)                    │
│  配置管理  ·  结构化日志  ·  异常体系  ·  LLM网关  ·  连接池管理   │
└─────────────────────────────────────────────────────────────────┘
```

#### 6.2 架构特性
- **无状态设计**：服务本身无状态，所有状态持久化到数据层，支持水平扩展
- **依赖倒置**：业务层依赖抽象接口，不依赖具体实现，核心组件可独立替换
- **并行处理**：多路检索并行执行，IO密集型操作异步化，降低端到端延迟
- **多级缓存**：热点查询缓存、Embedding缓存、文件解析缓存，提升响应速度

---

### 七、核心模块详细设计

#### 7.1 基础设施层

##### 7.1.1 配置管理模块 (core/config.py)
- **实现**：基于Pydantic Settings，类型安全的配置管理
- **配置源优先级**：环境变量 > .env文件 > 代码默认值
- **配置分类**：
  - 服务配置：监听地址、端口、跨域设置
  - LLM配置：模型名称、API地址、温度、超时时间
  - Embedding配置：模型名称、运行设备、向量维度
  - 向量库配置：持久化路径、集合名称、HNSW索引参数
  - 检索配置：粗排TopK、精排TopK、分块大小、重叠大小
  - 缓存配置：缓存开关、TTL过期时间、最大缓存条数

##### 7.1.2 LLM网关模块 (core/llm.py)
- **设计目标**：统一LLM和Embedding调用接口，屏蔽不同厂商API差异
- **支持模型**：通过OpenAI兼容接口支持豆包、通义千问、DeepSeek、Ollama本地模型
- **核心特性**：
  - 超时重试：指数退避策略，最多重试3次
  - 模型降级：主模型调用失败时自动切换到备用模型
  - Token统计：记录每次调用的Prompt Token和Completion Token
  - 调用日志：记录每次调用的耗时、Token数、调用状态

##### 7.1.3 日志模块 (core/logger.py)
- **实现**：Loguru日志库封装
- **日志格式**：`{time:YYYY-MM-DD HH:mm:ss} | {level} | {trace_id} | {module}:{function}:{line} - {message}`
- **日志分级**：
  - DEBUG：开发调试详细信息
  - INFO：关键流程节点（检索数量、LLM调用、处理耗时）
  - WARNING：慢查询、重试触发、降级处理
  - ERROR：异常堆栈、调用失败
- **日志轮转**：按天自动轮转，单文件最大100MB，保留最近7天日志
- **TraceID**：每个请求生成唯一8位trace_id，全链路日志携带，便于问题排查

##### 7.1.4 异常体系 (core/exceptions.py)
- **异常分类**：
  - 客户端异常（4xx）：参数错误、文件格式不支持、文件过大
  - 业务异常（4xx）：文档不存在、文档解析失败
  - 系统异常（5xx）：模型调用失败、向量库操作失败
- **全局异常处理**：统一捕获所有异常，转换为标准响应格式，生产环境不暴露堆栈信息

#### 7.2 数据层

##### 7.2.1 向量库模块 (vectorstore/chroma_store.py)
- **实现**：ChromaDB 1.x PersistentClient封装
- **HNSW索引参数**：
  - `M=16`：每个节点的邻居连接数，越大召回率越高，内存占用越大
  - `ef_construction=200`：索引构建时的搜索宽度，越大索引质量越高，构建速度越慢
  - `ef_search=100`：查询时的搜索宽度，越大召回率越高，查询速度越慢
  - 距离度量：余弦相似度（cosine）
- **核心方法**：
  - `add_documents(documents)`：批量添加文档，自动计算Embedding
  - `similarity_search(query, k)`：相似度检索，返回TopK文档
  - `similarity_search_with_score(query, k)`：带相似度分数的检索
  - `delete(ids)`：按ID删除指定文档
  - `get_stats()`：获取集合统计信息（文档总数、向量维度）

##### 7.2.2 元数据存储
- **选型**：SQLite，嵌入式关系型数据库，无需额外部署，事务支持
- **存储内容**：
  - 文档元数据表：doc_id、文件名、文件类型、文件大小、上传时间、分块数量、处理状态、MD5
  - 分块元数据表：chunk_id、doc_id、内容、页码、分块序号、扩展元数据
  - 会话表：session_id、创建时间、最后更新时间、消息数量
- **设计原因**：ChromaDB的元数据查询能力较弱，不支持复杂查询和事务，使用SQLite管理元数据更灵活高效。

##### 7.2.3 多级缓存模块 (cache/cache_manager.py)
- **L1内存缓存**：使用LRU淘汰策略缓存热点查询结果，TTL 1小时，最大缓存1000条
- **L2磁盘缓存**：缓存Embedding计算结果，避免重复计算相同文本的Embedding，TTL 7天
- **缓存Key设计**：`md5(query)_{top_k}_{model_version}`，包含模型版本避免模型升级后缓存失效
- **缓存更新策略**：文档新增/删除/更新时，主动失效相关缓存

#### 7.3 业务层

##### 7.3.1 文档处理引擎 (document_processor/)
**模块结构**：
```
document_processor/
├── processor.py           # 文档处理器主类
├── loaders/               # 各格式加载器
│   ├── pdf_loader.py      # PDF解析
│   ├── docx_loader.py     # Word解析
│   ├── pptx_loader.py     # PPT解析
│   ├── excel_loader.py    # Excel解析
│   └── markdown_loader.py # Markdown解析
└── splitters/             # 分块策略实现
    ├── recursive_splitter.py  # 递归字符分块
    ├── semantic_splitter.py   # 语义分块
    └── parent_child_splitter.py # 父子文档分块
```

**文档处理流程**：
1. 文件校验：格式白名单校验、文件大小限制、MD5计算去重
2. 文件存储：将原始文件保存到data/uploads目录
3. 文本提取：根据文件后缀选择对应Loader提取纯文本内容
4. 文本清洗：去除乱码、多余空白字符、页眉页脚、水印
5. 元数据提取：提取页码、标题层级、表格标记
6. 智能分块：根据配置的分块策略切分文本，块之间保留重叠
7. 批量向量化：按batch_size=32批量计算Embedding，充分利用GPU/CPU并行
8. 向量入库：批量写入ChromaDB
9. 元数据更新：更新文档状态为就绪，记录分块数量

**PDF解析细节**：
- 使用PyPDF2提取文本，纯Python实现无系统依赖，解析速度快
- 保留页码信息，用于后续引用溯源
- 表格特殊处理：识别表格区域，转换为Markdown表格格式保留结构信息

##### 7.3.2 检索融合引擎 (retriever/)
**模块结构**：
```
retriever/
├── hybrid_retriever.py    # 混合检索器主类
├── dense_retriever.py     # 稠密向量检索
├── bm25_retriever.py      # BM25稀疏检索
├── rrf_fuser.py           # RRF结果融合
└── reranker.py            # Rerank精排
```

**并行检索实现**：
```python
async def hybrid_search(self, query: str, top_k: int = 5):
    # 并行执行多路检索，IO密集型操作异步化
    dense_results, bm25_results = await asyncio.gather(
        self.dense_retriever.aretrieve(query, k=20),
        self.bm25_retriever.aretrieve(query, k=20)
    )
    
    # RRF算法融合结果
    fused_results = self.rrf_fuser.fuse([dense_results, bm25_results])
    
    # Rerank精排
    reranked_results = self.reranker.rerank(query, fused_results, top_k=top_k)
    
    return reranked_results
```

**BM25实现细节**：
- 使用rank_bm25库的BM25Okapi实现
- 中文分词使用jieba分词，加载自定义停用词表过滤无意义词
- BM25索引持久化到磁盘，服务启动时加载，文档更新时增量更新索引
- 支持元数据过滤，可以按文档ID、文件类型筛选检索范围

**Rerank实现细节**：
- 使用FlagEmbedding加载BGE-Reranker-v2-m3模型
- 输入格式：` <[BOS_never_used_51bce0c785ca2f68081bfa7d91973934]> {query} [SEP] {document} [SEP] `
- 输出0-1之间的相关性分数，分数越高越相关
- 批量推理：batch_size=32，充分利用GPU并行加速
- 阈值过滤：相关性分数低于0.3的文档直接丢弃，避免无关上下文干扰

##### 7.3.3 Query理解引擎
**核心功能**：
1. **多轮指代消解**：结合历史对话记录，将"它"、"这个"、"上面说的"等指代词替换为具体实体
2. **Query改写**：将口语化、不完整的用户提问改写为适合检索的书面语
3. **HyDE假设文档生成**：
   - 原理：先让LLM根据问题生成一个假设的答案文档，用假设文档的Embedding去检索
   - 作用：解决短Query语义稀疏问题，提升短查询的召回率
   - 适用场景：关键词查询、短句提问
4. **意图分类**：区分问答类、总结类、列举类问题，使用不同的Prompt模板生成答案

##### 7.3.4 问答生成引擎 (chains/qa_chain.py)
**基于LangChain 1.x LCEL表达式实现**：
```python
# LCEL管道组合
rag_chain = (
    {"context": retriever, "question": RunnablePassthrough()}
    | qa_prompt
    | llm
    | StrOutputParser()
)
```

**Prompt设计**：
```
你是一个专业的知识库问答助手。请严格根据提供的上下文回答用户问题。

回答规则：
1. 所有答案必须来自提供的上下文，禁止使用你的内部知识编造内容
2. 如果上下文中没有相关信息，请直接回答"根据现有资料无法回答该问题"
3. 回答要准确、简洁、有条理，复杂问题分点说明
4. 引用内容时，在句末标注来源，格式：[来源: 文件名, 第X页]
5. 如果上下文包含多个不同观点，分别列出并说明来源

上下文：
{context}

用户问题：{question}
```

**上下文压缩**：
- 当检索到的上下文总长度超过LLM窗口限制时，使用LLMLingua进行上下文压缩
- 原理：识别并移除上下文中的冗余信息，保留与问题相关的关键内容，压缩率可达3-5倍
- 作用：减少Token消耗，降低延迟，减少无关噪声对答案生成的干扰

**引用溯源实现**：
- 每个分块都携带元数据（文件名、页码）
- 答案生成后，通过字符串匹配结合LLM判断，定位答案中每句话来自哪个分块
- 在答案末尾自动整理引用来源列表，包含文件名和页码

**流式输出实现**：
- 使用SSE（Server-Sent Events）协议实现服务端推送
- LangChain 1.x原生支持`.astream()`异步流式方法
- 逐Token返回给前端，首Token延迟<1s
- 答案生成完成后，最后返回引用来源和元数据（耗时、Token用量）

##### 7.3.5 效果评估引擎 (evaluator/)
**基于RAGAS框架实现自动化评估**：
- **核心评估指标**：
  - **Context Precision**：检索到的上下文是否与问题相关，排名越靠前权重越高
  - **Context Recall**：回答问题需要的信息是否都被检索到
  - **Faithfulness**：生成的答案是否忠实于检索到的上下文，无幻觉编造
  - **Answer Relevancy**：生成的答案是否切题，不答非所问
- **评估流程**：
  1. 准备测试集（问题列表 + 参考答案）
  2. 运行RAG系统，得到每个问题的答案和检索到的上下文
  3. RAGAS自动计算各项评估指标
  4. 生成评估报告，识别Bad Case用于后续优化
- **A/B测试**：支持对比不同分块策略、不同检索参数、不同模型的效果差异，用数据驱动优化

#### 7.4 接口层 (api/)
**接口设计规范**：
- RESTful风格，统一版本前缀`/api/v1`
- 统一响应格式：
  ```python
  {
      "code": 0,          # 0表示成功，非0表示错误码
      "message": "success",
      "data": { ... },    # 业务数据
      "trace_id": "xxx"   # 请求追踪ID
  }
  ```
- 统一分页格式：`{"total": 100, "page": 1, "page_size": 20, "list": [...]}`

**核心接口列表**：

| 模块 | 方法 | 路径 | 功能 |
|------|------|------|------|
| 对话 | POST | `/api/v1/chat` | 问答接口（非流式） |
| 对话 | POST | `/api/v1/chat/stream` | 问答接口（流式SSE） |
| 对话 | GET | `/api/v1/chat/history/{session_id}` | 获取对话历史 |
| 文档 | POST | `/api/v1/document/upload` | 上传文档 |
| 文档 | GET | `/api/v1/document/list` | 获取文档列表 |
| 文档 | DELETE | `/api/v1/document/{doc_id}` | 删除指定文档 |
| 文档 | POST | `/api/v1/document/{doc_id}/reindex` | 重新索引文档 |
| 知识库 | GET | `/api/v1/kb/stats` | 获取知识库统计信息 |
| 知识库 | DELETE | `/api/v1/kb/clear` | 清空整个知识库 |
| 评估 | POST | `/api/v1/evaluate/run` | 运行效果评估 |
| 评估 | GET | `/api/v1/evaluate/report/{eval_id}` | 获取评估报告 |

---

### 八、核心流程设计

#### 8.1 文档上传入库流程

```
客户端上传文件
    ↓
[接口层] 校验文件格式、大小是否合法
    ↓
[文档服务] 计算文件MD5，判断是否重复上传
    ↓
[文档服务] 保存原始文件到data/uploads目录
    ↓
[文档服务] 根据文件后缀选择对应Loader
    ↓
[Loader] 提取文本内容，保留页码等元信息
    ↓
[文档服务] 文本清洗（去乱码、去空白、去页眉页脚）
    ↓
[分块器] 按配置策略分块，块之间保留重叠
    ↓
[元数据] 为每个chunk添加元数据（doc_id、页码、文件名）
    ↓
[向量库] 批量计算Embedding（batch_size=32）
    ↓
[向量库] 批量写入ChromaDB
    ↓
[元数据] 更新文档状态为就绪，记录分块数量
    ↓
返回：{doc_id, filename, chunk_count, status}
```

**性能优化**：
- 批量向量化：按batch处理，比单条计算快5-10倍
- 异步处理：大文件上传后返回任务ID，后台异步处理，避免请求超时
- 增量更新：支持单个文档重新索引，不需要重建整个知识库

#### 8.2 问答流程

```
用户提问 + session_id
    ↓
[接口层] 参数校验，生成trace_id
    ↓
[会话管理] 获取该会话的历史对话记录
    ↓
[Query理解] 多轮指代消解，改写用户Query
    ↓
[缓存检查] 查询缓存，命中则直接返回结果
    ↓
[检索引擎] 并行执行稠密向量检索 + BM25关键词检索
    ↓
[融合器] RRF算法融合两路结果，去重
    ↓
[Reranker] 精排，取Top5最相关文档
    ↓
[问答引擎] 构建Prompt，拼接上下文
    ↓
[LLM] 流式生成答案
    ↓
[引用溯源] 标注答案引用来源
    ↓
[缓存] 将结果写入缓存
    ↓
[会话管理] 将本次问答对保存到历史记录
    ↓
SSE流式返回：答案片段 → 引用来源 → 元数据（耗时、Token数）
```

**性能指标**：
- 首Token延迟：< 1s
- 端到端响应时间：< 3s
- 检索召回率Recall@5：> 90%
- 答案忠实度Faithfulness：> 90%

---

### 九、数据模型定义

```python
# 文档相关模型
class DocumentMeta(BaseModel):
    doc_id: str = Field(description="文档唯一ID")
    filename: str = Field(description="原始文件名")
    file_type: str = Field(description="文件类型")
    file_size: int = Field(description="文件大小，单位字节")
    upload_time: datetime = Field(description="上传时间")
    chunk_count: int = Field(description="分块数量")
    status: str = Field(description="处理状态：processing/ready/failed")
    md5: str = Field(description="文件MD5，用于去重")

class Chunk(BaseModel):
    chunk_id: str = Field(description="分块唯一ID")
    doc_id: str = Field(description="所属文档ID")
    content: str = Field(description="分块文本内容")
    page: Optional[int] = Field(description="页码", default=None)
    chunk_index: int = Field(description="分块序号")
    metadata: dict = Field(description="扩展元数据", default_factory=dict)

# 对话相关模型
class ChatRequest(BaseModel):
    query: str = Field(description="用户问题", min_length=1, max_length=2000)
    session_id: Optional[str] = Field(description="会话ID", default=None)
    stream: bool = Field(description="是否流式输出", default=False)

class ChatResponse(BaseModel):
    answer: str = Field(description="回答内容")
    sources: List[Source] = Field(description="引用来源列表")
    session_id: str = Field(description="会话ID")
    usage: Usage = Field(description="Token用量统计")
    elapsed: float = Field(description="处理耗时，单位秒")

class Source(BaseModel):
    filename: str = Field(description="来源文件名")
    page: Optional[int] = Field(description="来源页码")
    content: str = Field(description="引用的原文片段")
```

---

### 十、工程化规范

#### 10.1 代码规范
- 类型注解：所有函数参数、返回值必须有类型注解
- 命名规范：
  - 类名：大驼峰（PascalCase）
  - 函数/方法：小写下划线（snake_case）
  - 常量：全大写下划线
- 文档字符串：所有公共方法必须有docstring，说明功能、参数、返回值
- 异常处理：不捕获裸Exception，只捕获预期的具体异常类型

#### 10.2 依赖注入
- 核心组件通过构造函数注入依赖，便于单元测试和组件替换
- 示例：
  ```python
  class QAService:
      def __init__(
          self,
          llm: BaseLLM,
          retriever: BaseRetriever,
          vector_store: VectorStoreManager
      ):
          self.llm = llm
          self.retriever = retriever
          self.vector_store = vector_store
  ```

#### 10.3 测试规范
- 单元测试：覆盖核心工具类、算法实现
- 接口测试：使用FastAPI TestClient测试所有API接口
- 测试数据：使用fixture准备测试数据，不依赖外部环境
- 测试命令：`pytest tests/ -v --cov=backend`

---

### 十一、目录结构

```
personal-kb-qa-system/
├── backend/
│   ├── main.py                    # FastAPI入口
│   ├── api/                       # 接口层
│   │   ├── chat.py                # 对话接口
│   │   ├── document.py            # 文档管理接口
│   │   ├── knowledge_base.py      # 知识库接口
│   │   └── evaluate.py            # 评估接口
│   ├── core/                      # 基础设施层
│   │   ├── config.py              # 配置管理
│   │   ├── logger.py              # 日志
│   │   ├── exceptions.py          # 异常定义
│   │   ├── llm.py                 # LLM/Embedding初始化
│   │   └── response.py            # 统一响应封装
│   ├── services/                  # 业务服务层
│   │   ├── document_service.py    # 文档处理服务
│   │   ├── retriever_service.py   # 检索融合服务
│   │   ├── qa_service.py          # 问答服务
│   │   └── evaluate_service.py    # 评估服务
│   ├── document_processor/        # 文档处理
│   │   ├── processor.py           # 文档处理器主类
│   │   ├── loaders/               # 各格式加载器
│   │   └── splitters/             # 各分块策略
│   ├── retriever/                 # 检索引擎
│   │   ├── hybrid_retriever.py    # 混合检索器
│   │   ├── dense_retriever.py     # 稠密检索
│   │   ├── bm25_retriever.py      # BM25检索
│   │   ├── rrf_fuser.py           # RRF融合
│   │   └── reranker.py            # Rerank精排
│   ├── chains/                    # LangChain Chains
│   │   └── qa_chain.py            # 问答Chain
│   ├── vectorstore/               # 向量库
│   │   └── chroma_store.py        # Chroma封装
│   ├── cache/                     # 缓存
│   │   └── cache_manager.py       # 缓存管理器
│   ├── models/                    # Pydantic数据模型
│   │   ├── document.py            # 文档相关模型
│   │   └── chat.py                # 对话相关模型
│   └── utils/                     # 工具函数
│       └── text_utils.py          # 文本处理工具
├── data/
│   ├── uploads/                   # 上传文件存储
│   ├── chroma_db/                 # 向量库持久化
│   └── sqlite/                    # 元数据数据库
├── tests/                         # 测试用例
├── frontend/                      # 前端（后期待开发）
├── .env.example                   # 环境变量模板
├── requirements.txt               # 依赖清单
├── run.py                         # 启动入口
├── ARCHITECTURE.md                # 本文档
└── README.md
```

---

### 十二、开发路线图

#### Phase 1: 基础MVP
- 统一响应封装、全局异常处理、请求日志中间件
- PDF文档上传、解析、递归分块
- 稠密向量检索入库
- 基础RAG问答接口
- 文档列表、删除接口

#### Phase 2: 检索增强
- BM25稀疏检索实现
- RRF结果融合
- BGE Reranker精排
- 引用溯源功能

#### Phase 3: 体验优化
- 多轮对话支持
- SSE流式输出
- L1内存缓存
- 全链路日志和TraceID

#### Phase 4: 进阶功能
- 语义分块策略
- HyDE假设文档
- Word/PPT/Excel多格式支持
- 上下文压缩

#### Phase 5: 评估与多模态
- RAGAS评估集成
- 知识库统计接口
- 多模态检索支持
- Bad Case错误分析

#### Phase 6: 前端界面
- Next.js项目搭建
- 对话界面（流式输出、引用展示）
- 文档上传管理界面
- 知识库管理界面
