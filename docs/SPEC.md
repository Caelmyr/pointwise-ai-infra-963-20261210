# 操作数据约定

| 对象 | 稳定身份 | 关键字段 |
|---|---|---|
| 拓扑 | `machine`, `rank` | `pages`, `base`, `page_bytes`；宿主 `pages`, `copy_bytes_per_tick` |
| 请求 | `request` | `machine`, `rank`, `arrive`, `deadline`, `values`, `model`, `max_host_copy` |
| 宿主记录 | `window`, `rank`, `buffer` | `pages`, `enter`, `expected_free` |
| 栅栏 | `window`, `rank`, `buffer` | `completed`, `queue` |
| 水位和空载 | `window`, `rank`, `tick`（单独的空载不带 tick） | `count`；`idle`, `probe` |
| 旁路占用 | `machine`, `lease` | `rank`, `owner`, `pages`, `starts`, `ends` |
| 人工计划 | `plan` | `request`, `window`, `tick`, `gpu_rows`, `operator` |
| 执行 | `run` | `plan`, `worker`；响应返回原始分段字节与实际拷贝数 |
| 交件 | `request`, `delivery` | `run`, `ready_at`, `payload_sha256`, `values` |
| 读取确认 | `request`, `delivery`, `consumer` | `at`, `receipt_sha256`，确认操作引用该摘要 |

JSONL 导入行是 `{"op":"操作名","body":{}}`。采集输入按 tick 适配 `[tick, tick+1)`，区间上的结束时刻不占该 tick。请求在 `deadline` 时可读即符合期限。原始计数以页计但含独立空载偏置。工作区物理页面大小随拓扑，投影输出统一为有符号 64 位小端字。符号模型为 `gain` 与 `bias` 的整数线性式加 `clamp_low`、`clamp_high` 截幅。

HTTP 接口读操作使用 `GET /arena/<操作名>` 与查询参数，写操作使用 `POST /arena/<操作名>` 与 JSON 对象。失败写操作未提交并返回 HTTP 400 或 CLI 状态 2。服务可通过 `GET /healthz` 实测。捕获可用 `python3 -m pagehold export-capture <window>` 直接导出 JSONL 到标准输出，供 `python3 -m pagehold load` 在另一账本读取。
