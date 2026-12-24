# Vast ABC 微信小程序

在 `miniapp/` 内使用 npm。已用 Node.js 24.14.0、npm 11.9.0、Taro 4.3.3、React 18.3.1 验证编译。项目 AppID 为 `wxdd339c8186af23a7`。

## 本地联调

先启动配套后端。默认地址为 `http://127.0.0.1:8000/api/v1`。使用其他地址时，通过环境变量或 `.env.local` 设置 `VAST_API_ROOT`，修改后重启构建进程。

```sh
npm ci
npm run dev:weapp
```

在微信开发者工具导入 `miniapp/`，构建目录由 `project.config.json` 指向 `dist/`。仅本机 HTTP 联调时，在开发者工具的本地设置中关闭合法域名校验。真机的 127.0.0.1 指向手机自身。

默认使用微信登录。开发机没有微信密钥时，仅在隔离的本地后端配置 `APP_ENV=development` 和 `ALLOW_DEV_LOGIN=1`，前端改用下方命令。此时所有模拟登录共享 `demo` 账号，请勿录入私人内容。

```sh
VAST_DEV_LOGIN=1 npm run dev:weapp
```

## 构建和体验前检查

```sh
npm run typecheck
VAST_API_ROOT=https://example.org/api/v1 npm run build:weapp
```

将示例域名换成自己的 HTTPS 服务，配置微信的 request、uploadFile 和 downloadFile 合法域名。服务端保管微信应用密钥和模型密钥。生产构建禁用模拟登录，不能将开发监听模式的产物用于体验版。检查微信工具的域名校验已开启。

Excel、AI 补全和清空学习数据依赖后台 Worker。微信登录、聊天选文件、导出保存、长卡片滚动、键盘遮挡、弱网与跨设备恢复需按 [验收清单](../docs/08-开发计划与验收标准.md) 用真机核验。
