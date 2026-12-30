<p align="center">
  <img src="./frontend/public/wikivela.svg" width="100%" alt="WikiVela 维拉 · 企业知识库与智能问答平台">
</p>

<p align="center">
  <a href="#项目介绍">项目介绍</a>　·　<a href="#快速开始">快速开始</a>　·　<a href="#使用知识库">使用知识库</a>　·　<a href="#接入模型">接入模型</a>　·　<a href="#开发与评测">开发与评测</a>
</p>

## 项目介绍

**WikiVela（维拉）** 是一款面向团队的智能知识库。把散落在文档里的经验汇集起来，让每位成员都能用自己的话提问，从团队已有的资料中找到答案。

- **查资料**　按 <kbd>Ctrl</kbd> + <kbd>K</kbd>（Mac 使用 <kbd>⌘</kbd> + <kbd>K</kbd>），从有权访问的知识库中查找标题、文件名或正文。用方向键选择结果，按回车打开原文。
- **提问**　可以跨库提问，也可以在输入框上方点「指定文档」，只查选中的几份资料。重开对话时保留选择，点「恢复全库」即可取消限制。
- **看原文**　展开引用，查看来源文档、版本和对应段落。几份资料说法不同时，可以逐一核对。
- **与团队共享**　把资料开放给团队，或只邀请指定成员。成员可以阅读和提问，管理者可以维护资料、调整访问范围。

不配置大模型也能使用。维拉会先显示检索到的原文摘录，方便你检查资料是否齐全。接入对话模型后，可以根据这些资料生成带引用的回答。

![维拉工作台，展示最近更新和团队知识库](./docs/workspace-images/desktop.png)

<details>
<summary>查看跨库搜索、原文预览与移动端界面</summary>

![在不同知识库中查找正文](./docs/workspace-images/search.png)
![直接打开命中段落](./docs/workspace-images/preview.png)

<img src="./docs/workspace-images/mobile.png" alt="手机上的知识库首页" width="320">

以上界面使用本地示例资料。首页按内容更新时间列出最近五份可用文档。

</details>

## 快速开始

准备 Python 3.11、Node.js 22 或更高版本和 [uv](https://docs.astral.sh/uv/)。以下命令使用 PowerShell，在项目根目录运行。

### 1. 启动后端

先安装依赖。如果已经有项目虚拟环境，可以跳过第一行。

```powershell
uv venv --python 3.11 .venv
uv pip install --python .\.venv\Scripts\python.exe -r requirements-dev.txt
```

**想先体验一下？** 用独立目录加载示例账号和知识库。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/demo"
.\.venv\Scripts\python.exe -m scripts.seed_demo
.\.venv\Scripts\python.exe run.py
```

<details>
<summary>从空库开始，使用自己的资料</summary>

如果你不需要示例数据，安装依赖后直接运行下面的命令。首次创建管理员时，按提示输入密码。已有账号的库可以跳过第二行。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/team"
.\.venv\Scripts\python.exe -m scripts.bootstrap_admin --username owner
.\.venv\Scripts\python.exe run.py
```

</details>

之后启动时，在同一个终端设置相同的数据目录，再运行 `run.py` 即可。可以通过 [健康检查](http://127.0.0.1:8100/health) 确认服务状态。

### 2. 启动前端

另开一个终端，在项目根目录运行以下命令。

```powershell
Set-Location frontend
npm ci
npm run dev
```

打开 [WikiVela 工作台](http://127.0.0.1:3100)，输入自己的账号和密码。如果加载了示例数据，使用[演示账号](./scripts/seed_demo.py#L25-L52)登录。管理员可以创建知识库、添加资料和管理成员。切换为普通成员，可以查看团队共享给你的内容。

> 演示账号使用公开的示例凭据，只适合本机体验。请勿将演示环境暴露到公网或导入真实内部资料。

## 使用知识库

| 想做什么 | 从哪里开始 |
| --- | --- |
| 导入第一份资料 | 进入知识库，上传一份有标题和正文的 Markdown 文件。普通文档可以直接上传，无需填写额外字段。 |
| 在资料中找答案 | 选中要查询的知识库，输入问题。点击引用编号查看原文，继续提问时可以保留当前范围。 |
| 更新已有内容 | 查看文档版本和处理状态。如果解析失败，先查看原因，修正文件后重试。 |
| 限定共享范围 | 创建受限知识库，添加成员并指定角色。撤销权限后，依赖受限文档的历史回答会隐藏。 |

**格式支持**　可导入 Markdown、UTF-8 纯文本、文字型 PDF 和 Word（DOCX）。纯图片扫描件需要先转成可检索的文字。

<details>
<summary>如何重新加载演示资料？</summary>

以下操作会删除演示目录中的现有内容并重新初始化，包括你在演示库中新增的文档和对话。先停止后端，确认目录只用于演示。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/demo"
.\.venv\Scripts\python.exe -m scripts.reset_demo_data
```

</details>

## 接入模型

默认检索在本地运行，结合 BM25 关键词检索和字符向量匹配。需要生成回答时，在项目根目录的本地 `.env` 文件中设置兼容 OpenAI Chat Completions 的服务，重启后端。

```dotenv
WIKIVELA_LLM_BASE_URL=https://api.openai.com/v1
WIKIVELA_LLM_MODEL=your-model-name
WIKIVELA_LLM_API_KEY=your-api-key
```

使用远程模型时，问题和相关资料片段会发送至配置的服务。请先确认资料可以在该服务上处理，并妥善保管密钥。

<details>
<summary>使用本地语义向量模型</summary>

安装可选依赖后，在 `.env` 中配置模型。

```powershell
uv pip install --python .\.venv\Scripts\python.exe -r requirements-optional.txt
```

```dotenv
WIKIVELA_EMBEDDING_BACKEND=sentence_transformers
WIKIVELA_EMBEDDING_MODEL=BAAI/bge-m3
```

首次运行可能需要下载模型。切换向量模型后，请在新库里重新导入资料，确保文档和问题使用同一套向量表示。

</details>

## 开发与评测

前端采用 React 和 TypeScript，后端采用 FastAPI 和 SQLite。查看 [系统架构](./docs/ARCHITECTURE.md) 或在本地启动后打开 [接口文档](http://127.0.0.1:8100/docs)。

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m scripts.evaluate_retrieval
Set-Location frontend
npm test
npm run build
```

[离线评测](./scripts/evaluate_retrieval.py) 将[合成资料与问题](./samples/retrieval.json)导入临时库，比较关键词、字符向量与混合检索。报告包含首位命中率、前五项召回率、首次命中倒数排名和每道题的来源顺序。它衡量检索排序，回答质量需要单独验证。

## 致谢

维拉的产品设计参考了腾讯 [WeKnora](https://github.com/Tencent/WeKnora) 的知识管理与问答体验。项目延续个人知识库的技术积累，独立开发。
