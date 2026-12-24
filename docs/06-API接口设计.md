# 小程序与后端 API 契约

[产品需求](01-产品需求文档.md) · [数据库](05-数据库设计.md) · [AI 任务](07-AI单词补全设计.md)

内测使用 HTTPS，统一前缀 `/api/v1`。以下路径省略前缀，实际请求字段和参数可在[本地接口文档](http://127.0.0.1:8000/docs)查看。示例中的 ID、日期和输入仅用于说明。所有 JSON 块均为独立请求体或响应体。

## 1. 共同约定

- 除登录外，使用业务会话 `Authorization: Bearer <token>`。用户身份由服务端确定。对象不属于当前用户等同未找到，禁止枚举其他用户数据。
- JSON 使用 UTF-8、蛇形命名。ID 为字符串，日期为 `YYYY-MM-DD`，时间使用带时区时间戳。列表请求支持 `cursor` 和 `limit`，默认 20，建议最多 100。返回 `items`、`next_cursor`，末页游标为 null。
- 成功直接返回资源。创建返回 201，异步受理返回 202，读取或更新返回 200，无正文删除返回 204。下载成功为文件流。错误结构见文末。
- 除登录外，所有业务写请求带 `Idempotency-Key`，值为一次用户操作生成的 UUID。重试必须复用原键和请求体。相同键换内容返回 409。响应超时不得自动换键重试。
- 修改词条带 `version`，修改练习带 `revision`。服务端先查幂等回执，再比较版本。已成功请求可重放，真正的旧版本写入返回 409，客户端刷新再操作。
- 本地暂存事件绑定用户编号和账号的 `data_version`。重放时用 `X-Data-Version` 发送原始版本，服务端先核身份和数据版本，再查回执。清空数据后旧版本返回 409，客户端清除对应队列。
- 客户端不能上传记忆等级、答题结果、调度日期、白名单状态、已扣次数或公共缓存值。

**微信端适配。** 更新偏好和单词时，微信客户端使用 `PUT`，服务端同时保留 `PATCH`，两种写法都只更新传入的字段。开发环境可通过受限的 `POST /auth/dev` 模拟登录，生产环境不注册此路由。详见[本机运行](../README.md)。

## 2. 账号与设置

| 方法与路径 | 参数 | 成功返回 |
| --- | --- | --- |
| `POST /auth/wechat` | `code` 临时登录凭证 | `token`、`expires_at`、`user_no`、`data_version`、`is_new` |
| `GET /me` | 无 | `user_no`、`preferences`、`ai`、`features.audio_enabled`，发音默认 false |
| `PATCH /me/preferences` | 提交变更项 | 完整设置。允许范围见产品需求 |
| `POST /me/clear` | `confirm = clear_learning_data`，用户二次确认后调用 | 202 清理任务，返回新 data_version，轮询使用新版本。保留账号、权限和已用额度 |
| `DELETE /me` | 二次确认后带 `X-Confirm-Action: deactivate` | 完成后 204，撤销会话，前端清缓存并停留在未登录页 |

清理中只允许查看清理进度。注销需要等待个人数据清理完成，失败时保留待清理状态，重复操作按原意继续。敏感凭证不放入链接。`GET /me` 示例。

```json
{
  "user_no": "ABC7K29", "data_version": 1,
  "preferences": {
    "daily_new": 20, "group_size": 5, "review_limit": 50,
    "new_order": "random", "reinforce": true,
    "show_note": true, "show_example": true
  },
  "ai": {"enabled": true, "daily_limit": 100, "used": 8, "reserved": 2, "remaining": 90},
  "features": {"audio_enabled": false}
}
```

## 3. 词库与恢复

| 方法与路径 | 输入 | 成功返回 |
| --- | --- | --- |
| `GET /words` | `q`、`status`、`due`、`mistake`、`order` 和分页 | 个人未删除词条列表，包含状态和下次日期 |
| `POST /words` | `spelling` 必填，其他见下例 | 新词详情，至少有 `id`、`version`、`status` |
| `GET /words/{id}` | 词条 ID | 字段、AI 来源标记、当前等级、下次复习、累计数据 |
| `PATCH /words/{id}` | `version`、变更字段，实质改拼写加 `progress_action` | 更新后的详情。省略字段保持原值，显式空数组可清空义项 |
| `POST /words/delete` | `items` 数组，每项带 `id`、`version`，`confirmed = true` | `deleted_count`。批量校验通过后一起软删除 |
| `POST /words/{id}/restore` | `version`、`progress_action = keep / reset` | 恢复详情，保留或重置进度 |
| `GET /words/{id}/attempts` | 分页、可选起止日期 | 原拼写、输入、判定、来源、题次、等级前后值和日期 |

`status` 取 `incomplete`、`unseen`、`learned`、`learning`、`mastered`。列表按录入顺序或最新优先，计划中的新词顺序另走设置。`POST /words` 可以只提交 `{"spelling":"undefined"}`，返回待补全。已有释义时手动创建示例。

```json
{
  "spelling": "undefined",
  "ipa": "/ˌʌndɪˈfaɪnd/",
  "senses": [{"pos": "adj.", "zh": "未定义的"}],
  "note": "安迪范的",
  "example_en": "The variable is undefined.",
  "example_zh": "该变量未定义。"
}
```

```json
{
  "id": "42", "version": 1, "status": "unseen",
  "spelling": "undefined", "ipa": "/ˌʌndɪˈfaɪnd/",
  "senses": [{"pos": "adj.", "zh": "未定义的"}],
  "note": "安迪范的", "example_en": "The variable is undefined.",
  "example_zh": "该变量未定义。", "ai_fields": [],
  "level": 0, "due_on": null, "is_mistake": false
}
```

若来自 AI 预览，保存时附 `candidate_job_id`，服务端核对候选归属、英文和实际保留的原值后标注 `ai_fields`。同词已存在或曾删除时，返回 409 和当前用户可操作的 `id`、`version`，以便进入编辑或恢复。

## 4. Excel 与通用任务

| 方法与路径 | 输入和行为 |
| --- | --- |
| `GET /imports/template` | 返回固定七列表头的 `.xlsx` 模板 |
| `POST /imports/preview` | `multipart/form-data` 的 `file` 字段，校验上限，返回 202 和预览任务 ID。预览无写库副作用 |
| `POST /imports/confirm` | 指定已成功预览的任务、重复与恢复策略、可选 AI 勾选。返回 202 和导入任务 ID |
| `POST /exports` | 导出本人全部未删除词条，返回 202 和导出任务 ID |
| `GET /jobs` | 按 `kind`、`state` 和分页查询本人任务，支持关闭页面后找回 |
| `GET /jobs/{id}` | 当前状态、计数、子任务、可下载文件编号和过期时间 |
| `GET /jobs/{id}/items` | 按类别或状态筛选行，返回行号、原因和建议。手动 AI 候选也由此获取 |
| `GET /jobs/{id}/files/{ordinal}` | 检查所有者和有效期后返回单个文件流 |
| `POST /jobs/{id}/retry` | 可选 `ordinals`。仅重试失败且可恢复的项，已成功项不得重复写入或扣额 |

预览结果与确认请求示例。`duplicate_policy` 默认 `skip`，可选 `update_nonempty`。已删除项只恢复显式选中的行，其他默认跳过。

```json
{
  "id": "91", "kind": "preview", "state": "succeeded",
  "counts": {"new": 16, "duplicate": 2, "deleted": 1, "invalid": 1},
  "estimated_ai_words": 12, "expires_at": "2026-12-25T08:00:00+08:00"
}
```

```json
{
  "preview_id": "91",
  "duplicate_policy": "skip",
  "restore_rows": [{"row": 12, "progress_action": "keep"}],
  "ai_fill": true
}
```

```json
{
  "id": "92", "kind": "import", "state": "partial",
  "counts": {"created": 16, "updated": 0, "restored": 1, "skipped": 2, "failed": 1},
  "children": [{"id": "93", "kind": "ai", "state": "running"}]
}
```

确认返回初始任务，最后一例是稍后读取的状态。四类预览总数与实际处理总数均为 20。预览后权限变化时仍提交基础导入，返回 `ai_skipped_reason`，不创建无权限的模型子任务。导入确认后不得换策略重用同一预览。

## 5. 今日计划和练习

| 方法与路径 | 输入 | 输出或变化 |
| --- | --- | --- |
| `GET /plans/today` | 无 | `business_on`、`new` 和 `review` 的 `target/done`、`pending_count`、`overflow_count`、`deferred_word_ids`、`active_session_id`、`next_kind` |
| `POST /sessions` | `mode`、`scope`，自由模式可带 `word_ids`、`count` 或上次 `from_session_id` | 201 当前练习，服务端过滤不可用词 |
| `GET /sessions/{id}` | 无 | 状态、阶段、组号、进度、版本、当前卡或题、未读反馈。用于恢复 |
| `POST /sessions/{id}/events` | `revision`、有序 `events`，每项含 `event_id`、`kind`、`item_id`、时间范围 | 已接受事件 ID、最新版本、学习进度。重复浏览事件不重复计数 |
| `POST /sessions/{id}/hint` | `revision`、`item_id` | 记录主动提示，返回 `letter` 和新版本，重复点击同题不叠加 |
| `POST /sessions/{id}/answers` | `revision`、`item_id`、`action = submit / unknown`、`answer` | 服务端判分、反馈、级别和强化信息，见下例 |
| `POST /sessions/{id}/advance` | `revision`、`item_id` | 最后一张学习卡进入考试，反馈页进入下一题，组尾返回总结或下一组入口 |
| `POST /sessions/{id}/state` | `revision`、`action = pause / resume / end / next_group` | 新状态。主动结束保留已有提交，再练新开会话 |
| `GET /sessions/{id}/summary` | 无 | 原题计数、结果分布、独立正确率、学习时长、薄弱词 ID 列表 |

`mode` 取 `plan`、`study`、`quiz`、`mistakes`、`retry`。计划 `scope` 为 `all`、`new` 或 `review`，自由练习使用 `all` 或 `selected`。只能由服务端根据模式和当日计划给题目标注 `plan` 来源，客户端指定词条的练习均为 `free`。

下例为计划学习组第一道原题。学习阶段返回同组卡片数据，切换考试后只返回当前题面。`mask` 用下划线表示未知字母，保留分隔符，自动消歧字母直接放入相应位置。

```json
{
  "id": "301", "revision": 7, "mode": "plan", "state": "active",
  "phase": "question", "group_no": 1, "primary_done": 0, "primary_total": 5,
  "question": {
    "item_id": "800", "round_no": 0,
    "senses": [{"pos": "adj.", "zh": "未定义的"}],
    "letter_count": 9, "mask": "_________", "hint_used": false
  }
}
```

`POST /sessions/301/answers` 的请求和反馈。差异位置以规范化目标拼写的第 1 位起算。若选择「不会」，请求使用 `action = unknown`、`answer = null`。

```json
{"revision": 7, "item_id": "800", "action": "submit", "answer": "undefind"}
```

```json
{
  "id": "301", "revision": 8, "phase": "feedback",
  "attempt_id": "901", "item_id": "800", "result": "wrong",
  "answer": "undefind", "used_hint": false,
  "target": {
    "spelling": "undefined", "ipa": "/ˌʌndɪˈfaɪnd/",
    "senses": [{"pos": "adj.", "zh": "未定义的"}],
    "note": "安迪范的", "example_en": "The variable is undefined.",
    "example_zh": "该变量未定义。"
  },
  "diff": [{"type": "missing", "at": 8, "expected": "e"}],
  "schedule": {"adjusted": true, "level_before": 0, "level_after": 0, "due_on": "2026-12-25"},
  "reinforcement_queued": true, "is_mistake": true
}
```

`result` 枚举为 `correct`、`assisted`、`wrong`、`unknown`。`diff.type` 可为 `missing`、`extra`、`replace`。多写用插入点表示，末尾为目标长度加一。`adjusted` 表示使用当日计划调整机会，即使等级因下限而没变也为真。结果返回后再调用 `advance`，提前滑动不产生有效请求。

## 6. 模型补全和统计

| 方法与路径 | 输入与结果 |
| --- | --- |
| `POST /ai/previews` | 只传 `spelling`。202 返回任务 ID。完成后在任务项中读候选和 `cache_hit`，用户保存前不写词库 |
| `POST /ai/batches` | `word_ids` 取本人的缺项词。202 返回批任务 ID，后台逐项校验和回填 |
| `GET /statistics/overview` | 当前五类状态计数、今日新学复习、总活跃秒数、错词量、历史连续天数 |
| `GET /statistics/trend` | `days = 7 / 30`，按日返回首答四类计数、正确率、新学量、复习量、时长 |
| `GET /statistics/calendar` | `month = YYYY-MM`，返回日期及是否学习 |
| `GET /statistics/day` | `date = YYYY-MM-DD`，当日浏览、作答和时长，可分页 |
| `GET /statistics/mistakes` | `scope = current / history`，分页查看当前错词或历史高频错误，含错误拼写和最近错误日 |

`GET /me` 同时返回个人 AI 用量。无公开白名单编辑或直接缓存查询接口。未开启发音时不提供语音合成接口。所有正确率使用 0 至 1 的小数，分母为 0 时返回 null。示例为一次已结束练习的总结。

```json
{
  "session_id": "302", "viewed": 20, "primary_total": 20,
  "correct": 17, "assisted": 1, "wrong": 1, "unknown": 1,
  "independent_rate": 0.85, "active_seconds": 392,
  "weak_word_ids": ["42", "43", "44"]
}
```

## 7. 异常与客户端动作

```json
{
  "code": "VERSION_CONFLICT",
  "message": "这条记录已更新，请刷新后再试。",
  "request_id": "req-example-01",
  "details": {"current_version": 4}
}
```

| HTTP | 业务码示例 | 客户端动作 |
| --- | --- | --- |
| 401 | `SESSION_EXPIRED` | 重新登录后核对身份，同账号才重放 |
| 403 | `AI_NOT_ALLOWED` | 隐藏补全动作，保留当前输入 |
| 404 | `NOT_FOUND` | 提示已不存在或不可访问，不泄漏所有者 |
| 409 | `WORD_EXISTS`、`WORD_DELETED` | 去编辑或选择恢复策略 |
| 409 | `VERSION_CONFLICT`、`PROGRESS_CHOICE_REQUIRED` | 重新拉取或要求明确保留与重置 |
| 409 | `SESSION_ACTIVE`、`ALREADY_ANSWERED`、`ITEM_STALE` | 恢复当前练习、取原反馈或重新出题 |
| 409 | `IDEMPOTENCY_CONFLICT` | 阻止更换内容的旧操作，待用户发起新操作 |
| 409 | `DATA_VERSION_EXPIRED` | 账号已经清空数据，放弃旧事件并重新获取当前状态 |
| 410 / 413 | `FILE_EXPIRED`、`FILE_TOO_LARGE` | 重新上传、导出或分拆 |
| 422 | `INVALID_INPUT`、`INVALID_TEMPLATE` | 展示字段错误或模板说明，不能将空输入视为不会 |
| 429 | `AI_QUOTA_EXHAUSTED` | 显示当日额度，提供手填 |
| 503 | `AI_UNAVAILABLE`、`AI_BUDGET_LIMIT` | 停止自动尝试收费调用，学习不受影响 |

异步任务已返回 202 后，单项失败写入 `error_code`，查询任务本身仍返回 200。超时且未知是否成功时先使用原请求键重放或查询原资源。不得把任务失败一律当作授权失效。
