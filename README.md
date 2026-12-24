# Vast ABC 背单词

个人英语词库微信小程序。手工录词或导入 Excel，按组浏览、看中文拼写、回顾错词，服务端按首次作答安排间隔复习。

| 模块 | 实现 | 说明 |
| --- | --- | --- |
| [小程序](miniapp/README.md) | Taro 4、React、TypeScript | 微信 AppID `wxdd339c8186af23a7`，7 个页面 |
| [后端](backend/app/main.py) | Python 3.13、uv、FastAPI、SQLAlchemy、Alembic | 个人词库、账号、学习、统计和异步任务 |
| [部署](deploy/README.md) | Docker Compose、PostgreSQL 18、Worker、Caddy | 本地服务仅监听回环地址，内测环境使用 HTTPS 网关 |
| [产品需求](docs/01-产品需求文档.md) | [调度与判分](docs/03-记忆算法设计.md)、[AI 补全](docs/07-AI单词补全设计.md) | [开发计划与验收清单](docs/08-开发计划与验收标准.md) |

## 本机运行

从仓库根目录启动数据库、迁移、API 和后台任务。需要 Docker Compose v2、Node.js 和 npm。本地开发账号不需要微信应用密钥或 AI 密钥。

```sh
docker compose --env-file deploy/local.env.example -f deploy/compose.yaml -f deploy/compose.local.yaml up -d --build --wait
curl --fail http://127.0.0.1:8000/health
cd miniapp
npm ci
VAST_DEV_LOGIN=1 npm run dev:weapp
```

在微信开发者工具中导入 `miniapp/`，保留构建监听。仅本地联调使用开发者工具的「不校验合法域名」设置。项目配置指向 `dist/`，构建产物不提交 Git。本地小程序固定使用 `demo` 账号，所有连接同一后端的本地模拟器共享这个练习账号，请使用样例词。

1. 从首页新增 `undefined`，中文释义填「未定义的」，备注可填「安迪范的」。
2. 进入今日计划，浏览后开始考试，输入 `undefind`。反馈应标出第 8 位缺少 e，并安排次日复习。
3. 补考答对后查看总结与统计。首次错误仍保留，错词强化可单独进入。

本地 [OpenAPI 文档](http://127.0.0.1:8000/docs) 可查看接口。模拟登录只在服务端同时启用 `APP_ENV=development` 与 `ALLOW_DEV_LOGIN=1` 时提供。客户端生产构建禁用模拟登录。

## 开发与检查

后端依赖由 `backend/pyproject.toml` 和 `backend/uv.lock` 管理。直接用宿主机运行后端时需要单独指定开发用 PostgreSQL 的 `DATABASE_URL`，连接格式为 `postgresql+psycopg://用户名:密码@主机:端口/数据库`。Compose 的数据库默认没有发布宿主端口。更换连接前先核对目标环境。

```sh
cd backend
uv sync --locked
uv run ruff check .
uv run ruff format --check .
```

需要在宿主机启动时，在已配置开发数据库的终端中执行 `uv run alembic upgrade head`，再分别用两个终端执行 `uv run uvicorn app.main:app --reload` 与 `uv run python -m app.jobs.worker`。避免与本地容器占用同一端口。

前端在 `miniapp/` 执行 `npm run typecheck` 和 `npm run build:weapp`。生产构建会覆盖开发包，重新进行本机模拟登录时需切回开发构建。

## 接入前检查

- 真实登录需要在服务端配置微信 AppSecret。小程序请求、文件上传与下载都需配置实际 HTTPS 域名。不要把服务端密钥放入小程序或提交到 Git。
- 模型补全默认关闭。按[部署说明](deploy/README.md)配置模型、单价、费用保护线及个人白名单。普通用户可以直接维护词库，语音功能保持关闭。
- 体验版发布前须完成真机联调、隐私和类目核对、备份与数据删除恢复验证。目前不自动上传或发布微信版本。
