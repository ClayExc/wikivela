<p align="center">
  <img src="./frontend/public/wikivela.svg" width="100%" alt="WikiVela 维拉 · 企业知识库与智能问答平台">
</p>

<p align="center">
  <a href="#项目介绍">项目介绍</a> · <a href="#快速开始">快速开始</a> · <a href="#功能概览">功能概览</a> · <a href="#模型接入">模型接入</a> · <a href="#数据源与格式">数据源与格式</a> · <a href="#开发与评测">开发与评测</a>
</p>

## 项目介绍

**WikiVela（维拉）** 是面向团队的知识管理与智能问答平台。你可以将本地文件和外部平台的资料汇集到知识库，跨库搜索、与文档对话，再把有价值的回答整理成团队可以继续使用的文档。

![维拉知识库工作台](./docs/workspace-images/desktop.png)

**查找资料**　只记得文档中的一句话？按 <kbd>Ctrl</kbd> + <kbd>K</kbd>（Mac 使用 <kbd>⌘</kbd> + <kbd>K</kbd>）搜索标题、文件名或正文，按回车打开匹配段落。

**与文档对话**　选择一个或多个知识库，也可以只围绕指定文档提问。点开引用，在回答旁边阅读原文。需要深入了解时，选「只问这份文档」继续追问。

**整理与共享**　将回答编辑后保存为文档，附上参考来源。同事可以在知识库中找到这份文档，也可以直接向它提问。

<details>
<summary>浏览跨库搜索、引用预览与手机界面</summary>

![查找文档](./docs/workspace-images/search.png)
![原文预览](./docs/workspace-images/preview.png)

<img src="./docs/workspace-images/mobile.png" width="42%" alt="移动端工作台">　<img src="./docs/workspace-images/answer390.png" width="42%" alt="移动端回答与引用">

截图使用合成资料。右侧回答由本地测试服务提供，用于展示 Markdown 阅读效果。

</details>

## 快速开始

准备 Python 3.11、Node.js 22 或更高版本和 [uv](https://docs.astral.sh/uv/)。以下命令使用 PowerShell，在项目根目录运行。

### 1. 启动后端

先安装依赖。如果已经有项目虚拟环境，可以跳过第一行。

```powershell
uv venv --python 3.11 .venv
uv pip install --python .\.venv\Scripts\python.exe -r requirements-dev.txt
```

**使用示例资料**　在独立目录中创建演示账号和知识库。默认使用本地检索预览，不需要模型密钥。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/demo"
.\.venv\Scripts\python.exe -m scripts.seed_demo
.\.venv\Scripts\python.exe run.py
```

<details>
<summary>从空库开始，使用自己的资料</summary>

使用新的数据目录启动后端，在登录页创建首个管理员。也可提前运行 `python -m scripts.bootstrap_admin --username owner`。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/team"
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

## 功能概览

| 能力 | 使用方式 |
| --- | --- |
| 知识库 | 创建共享或受限知识库，邀请成员，分配阅读与管理权限 |
| 文档管理 | 批量上传、按标签筛选、查看解析状态，更新文档或重试失败项 |
| 检索 | 使用关键词与向量混合检索，跨库查找或限定到一组文档 |
| 多轮问答 | 流式生成、指定来源追问、恢复会话、资料不明确时提示选择 |
| 阅读 | 按版本归并引用，逐段打开原文。回答支持表格、代码、标题与列表 |
| 知识复用 | 将回答整理为同库文档，保留来源并重新索引 |

## 模型接入

| 使用方式 | 对话服务预设 |
| --- | --- |
| 云端 API | OpenAI、DeepSeek、Qwen（阿里云）、智谱、腾讯混元、Gemini、MiniMax、NVIDIA |
| 本地与网关 | Ollama、LiteLLM、自定义 OpenAI 兼容地址 |

在项目根目录的 `.env` 设置服务商与模型。下面使用本机已运行的 Ollama，模型名替换为本地已安装的名称。

```dotenv
WIKIVELA_LLM_PROVIDER=ollama
WIKIVELA_LLM_MODEL=your-local-model
```

运行 `.\.venv\Scripts\python.exe -m scripts.check_model` 发送一条固定短问题测试连接，然后重启后端。使用云服务时还需配置密钥，问题和检索到的相关段落会发送给服务商。

预设共用 Chat Completions 流式协议。模型可用性取决于账号和接入区域。对话和向量服务可以分别配置，详见 [模型配置与连接测试](./docs/MODELS.md)。

## 数据源与格式

| 来源 | 可导入内容 |
| --- | --- |
| 本地文件 | Markdown、UTF-8 纯文本、文字型 PDF、Word（DOCX） |
| 飞书知识库 | 指定空间及子节点中的新版文档和支持下载的文件 |
| 飞书云盘 | 指定文件夹及其子目录中的新版文档和普通文件 |
| Confluence Cloud | 指定空间中的页面正文 |
| GitLab | 指定仓库、分支或提交中的文档，可限定目录 |

外部资料通过[命令行连接器](./docs/SOURCES.md)手动同步。首次可用 `--dry-run` 预读，后续同步跳过相同内容，更新时保留版本。源端撤权或删除不会自动清除已导入的副本，请先确认目标库的共享范围。

> 当前集成测试使用模拟服务响应和本地数据库。各服务的真实账号、租户权限及模型效果仍需按部署环境验证。

<details>
<summary>如何重新加载演示资料？</summary>

以下操作会删除演示目录中的现有内容并重新初始化，包括你在演示库中新增的文档和对话。先停止后端，确认目录只用于演示。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/demo"
.\.venv\Scripts\python.exe -m scripts.reset_demo_data
```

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
