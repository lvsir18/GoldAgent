# Docker 后端代理配置（2026-11-18）

## 问题与原因

仪表盘和市场分析依赖新浪行情，市场新闻依赖 Tavily。此次故障中前后端、数据库及页面转发正常，但行情返回 500、新闻返回 502。宿主机到新浪、Tavily、MiMo 的 TLS 正常；容器 DNS/TCP 正常，TLS 握手却被断开。前端 Node 容器也能复现，不能归因于后端 Python 证书或 Agent 规划校验。

单次诊断进程通过 `http://host.docker.internal:7897` 可成功连接 Tavily，并取得 AU0 历史行情和计算技术指标。用户确认当前代理端口为 7897，之前为 7890。

## 改动与使用

本地 `.env` 追加以下配置。Compose 的 backend 已通过 `env_file: .env` 加载，因此无需更改业务代码或重建镜像；模板 `.env.example` 增加注释示例，不默认替其他部署开启代理。

```dotenv
HTTP_PROXY=http://host.docker.internal:7897
HTTPS_PROXY=http://host.docker.internal:7897
NO_PROXY=localhost,127.0.0.1,::1,backend,frontend,postgres,host.docker.internal
```

代理使用 HTTP CONNECT 代理地址，HTTPS 目标仍进行正常 TLS 证书校验。容器中的 `127.0.0.1` 指向容器自身，连接宿主机应使用 `host.docker.internal`。运行在宿主机的 Python 进程如需代理，应按实际网络使用宿主机可达地址；此处专用于 Docker Desktop 部署。

配置变化后，在没有活动研究时重新创建后端容器：

```powershell
docker compose up -d --no-deps --no-build --wait --wait-timeout 120 backend
```

前端到后端的内部请求不需要外部代理。此次修改保留其他本地配置和 PostgreSQL 数据，不修改 Docker Desktop、Windows 或代理软件的全局设置。

## 验证与边界

替换前已确认没有 `created/running` 研究，后端 `/app/data`、`/app/logs`、`/app/reports` 均为空。已使用现有镜像重新创建后端容器，健康检查通过；新容器内的 HTTP/HTTPS 代理均确认为 `host.docker.internal:7897`，内部地址绕过代理。

2026-11-18 的实际检查结果如下。业务请求通过前端 `localhost:3000` 转发，覆盖页面依赖的请求路径：

| 检查 | 结果 |
|---|---|
| 后端 `/ready` | HTTP 200 / ready |
| `/api/v1/market/summary` | HTTP 200，取得 AU0 当日直接行情 |
| `/api/v1/market/history?limit=5` | HTTP 200，5 条已完成日线及 1 条进行中行情 |
| `/api/v1/market/indicators` | HTTP 200，指标截至 2026-11-17 已完成日线 |
| `/api/v1/news?max_results=3` | HTTP 200，返回 3 条新闻 |
| 容器访问 Tavily 网站根路径 | HTTP 200 |
| 容器访问 MiMo 网站根路径 | HTTP 404；已完成 HTTPS 并获得应用层响应，根路径没有对应资源 |

MiMo 根路径检查仅证明 HTTPS 连通，不代表模型生成调用成功；本轮没有调用生产 Chat 或付费 LLM。新闻请求仅使用服务默认的公共市场关键词，不包含私人聊天或持仓。API 恢复后需刷新原页面，本文不把浏览器视觉检查或模型效果评测写成已完成。

宿主机代理程序需持续运行，且实际监听端口需与配置一致；端口再次变化时需要同步本地 `.env` 并重新创建后端容器。`/health`、`/ready` 不探测这些外部服务，因此健康检查通过不能证明行情、新闻或模型业务可用。恢复出网也不等于完成模型效果或投资准确率评测。
