# 接入外部资料

维拉提供四个只读连接器。管理员在运行后端的机器上执行同步命令，将指定范围内的内容复制到目标知识库。运行前先确认来源允许复制，目标库的成员范围合适。

**权限与留存**　导入后按维拉知识库授权访问。系统不会复制外部系统的逐人权限，也不会因源端删除或撤权而删除本地文档。敏感资料应单独建库。不要并发同步同一目标库。

| 数据源 | 读取范围 | 当前支持 |
| --- | --- | --- |
| [飞书知识库](https://open.feishu.cn/document/server-docs/docs/wiki-v2/space-node/list) | 指定空间及子节点 | 新版飞书文档正文与可下载的支持格式文件 |
| [飞书云盘](https://open.feishu.cn/document/server-docs/docs/drive-v1/file/list) | 指定文件夹及子目录 | [新版文档纯文本](https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document/raw_content)和普通附件 |
| [Confluence Cloud](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-page/) | 指定空间的页面 | 从 storage 提取文字，保留段落与表格单元格分隔 |
| [GitLab](https://docs.gitlab.com/api/repositories/) | 一个项目的指定分支或提交，可限定目录 | 固定提交后遍历目录并读取[原始文件](https://docs.gitlab.com/api/repository_files/) |

文件格式为 Markdown、UTF-8 TXT、文字型 PDF 和 DOCX。外部 Markdown 以 YAML 元数据开头时按文本入库，以免外部文号改变本地分组。飞书电子表格、旧版文档、快捷方式、Confluence 附件和动态宏尚未专门解析。GitLab 仓库源码不会作为通用文件抓取。

## 第一次导入

在项目根目录打开 PowerShell。使用与后端相同的 WIKIVELA_DATA_DIR。登录后从本机接口文档的 GET /api/v1/spaces 获取目标库 kb_id，或从浏览器发出的知识库请求中查看。账号需有该库管理权限。命令行会单独提示输入维拉账号密码。

```powershell
$kb = "替换为目标库ID"
$user = "替换为维拉账号"
.\.venv\Scripts\python.exe -m scripts.sync_source --help
```

通过当前进程环境或凭据管理工具提供相应来源的令牌。以下命令以 PowerShell 7 为例。先用 --dry-run 读取和统计文件，确认范围后移除该参数再执行。预读仍会下载资料并使用来源 API 配额，但不导入或调用向量模型。

### 飞书

使用具有相应空间、节点或目录读取、文档正文读取及文件下载权限的有效访问令牌。令牌过期后需重新提供。知识空间 ID 和云盘文件夹 token 不能互换。

```powershell
$env:WIKIVELA_FEISHU_TOKEN = Read-Host "飞书访问令牌" -MaskInput
.\.venv\Scripts\python.exe -m scripts.sync_source feishu-wiki --root SPACE_ID --kb $kb --user $user --dry-run
.\.venv\Scripts\python.exe -m scripts.sync_source feishu-drive --root FOLDER_TOKEN --kb $kb --user $user --dry-run
```

### Confluence Cloud

使用站点邮箱和适用于该站点 Basic 认证的 API token。填写站点根地址与数字空间 ID。暂不支持 Server / Data Center 专用接口。

```powershell
$env:WIKIVELA_CONFLUENCE_EMAIL = Read-Host "站点邮箱"
$env:WIKIVELA_CONFLUENCE_TOKEN = Read-Host "API token" -MaskInput
.\.venv\Scripts\python.exe -m scripts.sync_source confluence --host https://team.atlassian.net --root SPACE_ID --kb $kb --user $user --dry-run
```

### GitLab

令牌需能读取项目、提交、目录树与文件。建议使用只读范围，先指定文档目录。默认使用 gitlab.com，自建站可通过 --host 传入可信的 HTTPS 根地址。

```powershell
$env:WIKIVELA_GITLAB_TOKEN = Read-Host "GitLab token" -MaskInput
.\.venv\Scripts\python.exe -m scripts.sync_source gitlab --root GROUP/PROJECT --ref main --folder docs --kb $kb --user $user --dry-run
```

## 同步结果

命令输出 found、created、updated、unchanged、failed 五项计数。found 仅统计连接器返回的支持格式。相同范围重复运行会重新读取源文件，比较内容后跳过未变项。匹配依据为来源、站点、范围与外部标识；GitLab 额外使用分支和文件路径。重命名路径可能产生新资料。仅标题变化但正文相同的项目不会创建新版本。

正文变化沿用原文档 ID，新版本处理成功后才切换。内容与同库其他文档重复或原文已被本地人工更新时，保留本地内容并计入失败。远端读取中断时命令停止，已完成的文档保留。修复后可再次运行。尚无内置定时器、自动续期、源端删除传播或多任务互斥。

脚本从进程环境读取来源凭据，不从前端接收地址或令牌。仅向你确认可信的站点发送凭据。不再使用时关闭终端或清除对应环境变量。已用模拟来源响应验证协议和本地 SQLite 入库流程，真实租户联调仍待完成。
