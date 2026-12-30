<p align="center">
  <img src="./docs/workspace-images/wikivela-ink-blue.png" width="100%" alt="WikiVela 维拉 · 企业知识库与智能问答平台">
</p>

<p align="center">
  <a href="#项目介绍">项目介绍</a> · <a href="#快速开始">快速开始</a> · <a href="#功能概览">功能概览</a> · <a href="#模型接入">模型接入</a> · <a href="#数据源与格式">数据源与格式</a> · <a href="#开发与评测">开发与评测</a>
</p>

## 项目介绍

**WikiVela（维拉）** 是面向团队的知识库与智能问答平台。将本地文件、飞书、Confluence 和 GitLab 中的资料汇集到知识库，成员可以跨库查找，也可以选定几份文档深入提问。值得留存的回答可以编辑成新文档，供团队继续使用。

![维拉工作台，最近更新与全部知识库](./docs/workspace-images/ink-desktop.png)

**查找文档**　忘了文件名，也可以用正文里的一句话搜索。按 <kbd>Ctrl</kbd> + <kbd>K</kbd>（Mac 使用 <kbd>⌘</kbd> + <kbd>K</kbd>），输入关键词，用方向键选择结果，按回车打开命中段落。

**围绕资料提问**　从知识库发起对话，或在输入框上方选择「指定文档」。点击回答中的引用编号，原文就在旁边展开。想继续了解其中一份资料，点击「只问这份文档」即可缩小范围。

**整理为团队文档**　当回答的来源都属于同一知识库，且你有管理权限时，可以选择「保存为文档」。编辑标题和正文后保存，来源会随文档一起保留，新内容也会进入检索范围。

<details>
<summary>查看跨库搜索、对话与移动端界面</summary>

![跨库查找与关键词高亮](./docs/workspace-images/ink-search.png)

![回答与来源并排阅读](./docs/workspace-images/ink-preview.png)

<img src="./docs/workspace-images/ink-mobile.png" width="42%" alt="移动端工作台">　<img src="./docs/workspace-images/answer390.png" width="42%" alt="移动端回答与引用">

界面截图使用合成资料。问答截图中的模型输出来自本地测试服务，用于展示排版和交互。

</details>

## 快速开始

使用 Python 3.11、Node.js 22 或更高版本和 [uv](https://docs.astral.sh/uv/)。以下命令适用于 Windows PowerShell，起始目录为项目根目录。默认使用本地检索预览，无需模型密钥。

### 1. 启动后端

首次运行时创建虚拟环境。如果已有 `.venv`，跳过第一行。

```powershell
uv venv --python 3.11 .venv
uv pip install --python .\.venv\Scripts\python.exe -r requirements.txt
$env:WIKIVELA_DATA_DIR = "./data/team"
.\.venv\Scripts\python.exe run.py
```

再次启动时只需执行最后两行。已有数据的用户请沿用原来的 `WIKIVELA_DATA_DIR`。没有指定时，默认目录是 `./data`。可以打开 [健康检查](http://127.0.0.1:8100/health) 查看服务状态。

<details>
<summary>想先体验示例资料？</summary>

安装依赖后，改用下面的命令启动独立演示库。已有后端进程时先停止它。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/demo"
.\.venv\Scripts\python.exe -m scripts.seed_demo
.\.venv\Scripts\python.exe run.py
```

使用[演示账号](./scripts/seed_demo.py#L25-L52)登录。示例凭据公开，请仅在本机使用，避免导入内部资料。

</details>

### 2. 打开工作台

另开一个终端，从项目根目录运行以下命令。

```powershell
Set-Location frontend
npm ci
npm run dev
```

打开 [WikiVela 工作台](http://127.0.0.1:3100)。空库首次启动时，按页面提示创建管理员账号。也可以在启动后端前运行 `.\.venv\Scripts\python.exe -m scripts.bootstrap_admin --username owner`。

### 3. 完成第一次问答

1. 选择「新建知识库」，设置名称和访问范围。
2. 进入知识库，选择「添加文档」。待文档处理完成后，点击「新对话」。
3. 输入问题，点击引用编号查看原文。未接入模型时会显示匹配的原文摘录；需要生成回答时，请先[接入对话模型](#模型接入)。

<details>
<summary>如何重新加载演示资料？</summary>

以下操作会删除演示目录中的现有内容并重新初始化，包括你在演示库中新增的文档和对话。先停止后端，确认目录只用于演示。

```powershell
$env:WIKIVELA_DATA_DIR = "./data/demo"
.\.venv\Scripts\python.exe -m scripts.reset_demo_data
```

</details>

## 功能概览

| 功能 | 使用方式 |
| --- | --- |
| 工作台 | 浏览最近更新，按名称查找知识库，按内容更新时间或文档数量排序 |
| 资料管理 | 批量导入、添加标签、查看版本与处理状态，单独重试失败项 |
| 检索与问答 | 跨库搜索标题、文件名和正文。问答结合关键词与向量召回，支持多库和指定文档 |
| 多轮对话 | 恢复会话和文档选择。简短追问指向不明确时，维拉会提示选择资料 |
| 阅读与引用 | 流式显示标题、列表、表格和代码块。按文档版本归并来源，保留每处引用的原文位置 |
| 团队协作 | 管理知识库成员和角色。撤权后，依赖受限来源的历史回答会隐藏 |
| 版本管理 | 文档更新成功后切换版本。对于带生效区间的资料，可以按日期查询 |

## 模型接入

| 接入方式 | 支持的对话服务预设 |
| --- | --- |
| 云端服务 | OpenAI、DeepSeek、Qwen（阿里云）、智谱、腾讯混元、Gemini、MiniMax、NVIDIA |
| 本地服务与网关 | Ollama、LiteLLM、自定义 OpenAI 兼容地址 |

每个部署选择一个对话服务。对话和向量服务可以分别配置。在项目根目录创建 `.env`，参考 [配置模板](./.env.example) 设置服务商和模型。若本机已运行 Ollama，将下面的模型名换成本地已安装的名称。

```dotenv
WIKIVELA_LLM_PROVIDER=ollama
WIKIVELA_LLM_MODEL=your-local-model
```

```powershell
.\.venv\Scripts\python.exe -m scripts.check_model --list
.\.venv\Scripts\python.exe -m scripts.check_model
```

第一条列出预设，第二条发送一条固定短问题测试实际连接，可能产生费用。更改配置后重启后端。使用远程服务时，问题和相关资料会发送给相应服务商。请先确认资料的处理范围。

详见[服务地址、密钥与向量模型配置](./docs/MODELS.md)。

## 数据源与格式

| 来源 | 读取范围 |
| --- | --- |
| 本地上传 | Markdown、UTF-8 纯文本、文字型 PDF、Word（DOCX），默认每份文件上限 10 MB |
| 飞书知识库 | 指定空间及子节点中的新版飞书文档和支持下载的文件 |
| 飞书云盘 | 指定文件夹及子目录中的新版飞书文档和普通文件 |
| Confluence Cloud | 指定空间的页面正文 |
| GitLab | 指定项目、分支或提交中的文档，可限定子目录 |

外部来源由知识库管理者通过[命令行连接器](./docs/SOURCES.md)手动同步。加上 `--dry-run` 可以预读并统计。再次同步会跳过未变化的内容，为有变更的文档创建新版本。

> 导入副本使用维拉知识库的访问权限。源端撤权或删除不会自动清除本地副本。纯图片扫描件需先提取文字。

## 开发与评测

前端采用 React 和 TypeScript，后端采用 FastAPI 和 SQLite。启动后端后可打开 [接口文档](http://127.0.0.1:8100/docs)。

```powershell
uv pip install --python .\.venv\Scripts\python.exe -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m scripts.evaluate_retrieval
Set-Location frontend
npm test
npm run build
```

[离线评测](./scripts/evaluate_retrieval.py) 将[合成资料与问题](./samples/retrieval.json)导入临时库，比较关键词、字符向量与混合检索。报告包含首位命中率、前五项召回率、首次命中倒数排名和每道题的来源顺序。它衡量检索排序，回答质量需要单独验证。

[模型与数据源测试](./tests/test_integrations.py) 使用模拟服务响应和本地 SQLite，覆盖流式异常、分页、重复同步和权限限制。真实账号的服务可用性、租户权限及回答质量仍需在部署环境验证。
