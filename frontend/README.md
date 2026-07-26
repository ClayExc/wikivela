# 知问前端工作台

本目录是个人知识库问答系统的本地 Web 界面，连接根目录 FastAPI 服务。

## 页面

- `/`：三栏问答工作台。支持全部资料、文件类型和真实文档 ID 多选，并展示来源、
  过滤降级提示、流式生成状态与可选检索调试信息。
- `/documents`：PDF、TXT、Markdown、DOCX、PPTX、XLSX 上传、状态查看、文档
  多选、批量删除和带入新对话。

会话列表和标题来自后端 SQLite，浏览器只保存当前会话和轻量回退索引。页头
“运行状态”展示请求/问答失败、缓存命中、延迟、引用质量、上下文压缩、跨重启
累计请求、Token、估算成本和知识库一致性；Token 由本地分词器回退时会显示估算
次数。基础设施区域同步展示 Redis 连接/降级、拓扑模式、Worker ID、本机/全局
并发上限和 Redis 缓存命中。检索详情会展示意图、多轮改写和 HyDE 状态。消息、
文档表、上传队列、来源和候选列表拥有独立滚动区域。

## 本地启动

```powershell
Copy-Item .env.example .env.local
npm install
npm run dev
```

默认访问 <http://localhost:3000>，后端默认地址为 <http://localhost:8000>。

## 验证

```powershell
npm test
npm run lint
```

`npm test` 会运行请求构造、组件状态、生产构建和两个路由的服务端渲染测试。
