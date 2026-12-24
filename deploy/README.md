# Vast ABC 容器部署

以下命令从仓库根目录执行。需要安装 Docker 和 Docker Compose v2。后端镜像按 `backend/uv.lock` 安装运行依赖，无需在宿主机安装 Python 或 PostgreSQL。微信小程序需单独构建和上传。

## 本地联调

```sh
docker compose --env-file deploy/local.env.example -f deploy/compose.yaml -f deploy/compose.local.yaml up -d --build --wait
curl --fail http://127.0.0.1:8000/health
```

健康检查成功时返回 `{"status":"ok"}`。小程序开发环境的 API 前缀为 `http://127.0.0.1:8000/api/v1`。联调配置只监听本机回环地址，允许调用 `POST /api/v1/auth/dev` 并传入 `{"identity":"demo"}`。同一标识返回同一个本地账号。真机无法通过该回环地址连接开发机。

本地项目名为 `vast-abc-local`。默认不启动 HTTPS 网关。需要查看状态或停止时，请继续使用相同的两个 Compose 文件。以下停止命令保留数据卷。

```sh
docker compose --env-file deploy/local.env.example -f deploy/compose.yaml -f deploy/compose.local.yaml ps -a
docker compose --env-file deploy/local.env.example -f deploy/compose.yaml -f deploy/compose.local.yaml down
```

## 生产配置

1. 将已备案的 API 域名指向主机。在防火墙中开放业务端口 443/TCP，确保域名可通过此端口完成 TLS-ALPN-01 校验。允许网关访问证书服务，允许 API 出站访问微信，启用模型时允许 Worker 出站访问模型服务。
2. 首次部署执行以下命令。若已有 `deploy/.env`，直接更新其中的配置。

```sh
cp -n deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

3. 填入 `DOMAIN`（只有域名）、独立的 `POSTGRES_PASSWORD`、`WECHAT_APP_ID` 和 `WECHAT_APP_SECRET`。数据库初始化后修改环境变量不会自动更新数据卷内的密码。生产的开发登录固定关闭。微信密钥为空时，真实登录不可用。
4. 模型补全可选。开通时核实供应商地址、模型名、API 密钥和每百万输入、输出 token 的人民币单价。缓存单价留空时沿用普通输入单价。密钥和单价只传给 Worker。未启用模型时，手动词库、计划、答题和表格仍可运行。
5. 在微信后台配置 HTTPS 请求、上传和下载合法域名。确认小程序生产构建使用同一域名的 `/api/v1` 前缀。

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml config --quiet
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d --build --wait
docker compose --env-file deploy/.env -f deploy/compose.yaml ps -a
```

生产项目名为 `vast-abc`。仅网关发布 443 端口，Caddy 自动管理证书。检查实际域名的 `https://域名/health`，确认开发登录未注册。不要将 `compose.local.yaml` 用于生产。数据库使用 PostgreSQL 18，卷挂在 `/var/lib/postgresql`。切换大版本前应单独制定数据库迁移方案。

`db` 健康后，`migrate` 执行一次 `alembic upgrade head`。迁移退出码为 0 才会启动新 API 和 Worker，API 健康后再启动网关。三者共用同一后端镜像。API 和 Worker 以 UID 10001 读写 `/exchange` 的命名卷，不对外提供目录访问。导出文件等临时内容默认保留 24 小时，行明细默认保留 7 天。

### 更新和排错

更新前先做可恢复的备份，并记录当前代码版本与数据库版本。维护窗口中先停止接收新请求和后台领任务，再按新版本启动。失败时先查看日志，修复迁移后再启动。只有在旧版本兼容现有数据库结构时才可直接回退代码。

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml stop gateway api worker
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d --build --wait
docker compose --env-file deploy/.env -f deploy/compose.yaml logs --tail 80 migrate api worker gateway
```

AI 白名单仅允许内部管理命令操作。将示例中的用户编号和管理员标识替换为实际值。撤销权限时将 `--limit 100` 换成 `--revoke`。

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml exec worker python -m app.jobs.admin USER_NO --operator ADMIN_ID --limit 100
```

## 备份与隔离恢复

下例导出业务数据库并检查归档目录。运行前确认宿主机存储受限，导出成功后再将文件加密送往独立备份位置。上线前应配置每日自动备份、失败报警和保留期限，初始建议为 7 天。临时交换卷和证书卷不包含在数据库归档中。

```sh
umask 077
mkdir -p deploy/backups
archive="deploy/backups/vast-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose --env-file deploy/.env -f deploy/compose.yaml exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$archive" &&
docker compose --env-file deploy/.env -f deploy/compose.yaml exec -T db pg_restore --list < "$archive" > /dev/null
```

恢复演练使用新的项目名，仅启动数据库。选取一个已经验证的归档作为 `archive`，不要在正在服务的数据库上覆盖恢复。

```sh
restore_project="vast-abc-restore-$(date -u +%Y%m%d%H%M%S)"
docker compose -p "$restore_project" --env-file deploy/.env -f deploy/compose.yaml up -d --wait db
docker compose -p "$restore_project" --env-file deploy/.env -f deploy/compose.yaml exec -T db \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction --exit-on-error --no-owner' < "$archive"
docker compose -p "$restore_project" --env-file deploy/.env -f deploy/compose.yaml exec -T db \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT version_num FROM alembic_version;
SELECT count(*) FROM words;
SELECT count(*) FROM attempts;
SQL
docker compose -p "$restore_project" --env-file deploy/.env -f deploy/compose.yaml down
```

核对快照时间、行数、样例答题及待办任务。演练停止后数据库卷仍保留，按备份保留策略单独处置。恢复旧快照前还应处理过期会话、丢失的临时文件、已执行的模型请求和删除记录，避免恢复后重复扣费或重新公开已清空的数据。

**上线限制** 当前仓库没有独立于数据库备份的清空与注销指令存储及重放工具，也没有配置实际的异机备份目标。必须先落实独立的删除记录、恢复前重放、授权核对及隔离演练，才能把旧备份恢复到对外服务的环境。
