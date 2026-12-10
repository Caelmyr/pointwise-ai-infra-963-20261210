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
| 接纳单据 | `request`, `admission` | `status`(`admitted`/`held`/`waiting`), `arrangement`, `plan`, `run`, `capacity`, `blocked`, `alternatives`, `span_capacity`, `evidence_limits` |
| 执行 | `run` | `plan`, `worker`；响应返回原始分段字节与实际拷贝数 |
| 交件 | `request`, `delivery` | `run`, `ready_at`, `payload_sha256`, `values` |
| 读取确认 | `request`, `delivery`, `consumer` | `at`, `receipt_sha256`，确认操作引用该摘要 |

JSONL 导入行是 `{"op":"操作名","body":{}}`。采集输入按 tick 适配 `[tick, tick+1)`，区间上的结束时刻不占该 tick。请求在 `deadline` 时可读即符合期限。原始计数以页计但含独立空载偏置。工作区物理页面大小随拓扑，投影输出统一为有符号 64 位小端字。符号模型为 `gain` 与 `bias` 的整数线性式加 `clamp_low`、`clamp_high` 截幅。

复核与接纳入口（CLI `call` 与 HTTP `/arena/<名>` 同表）：只读 `review`（`request`，可选 `window` 或 `windows` 列表/逗号串、`include_leases`）按 rank 对账宿主预告、设备栅栏、校准分配器与实时租约，输出缓冲身份一致性、逐 tick 分层占用、采样缺口、跨窗结论码和全部合规安排；`capacity-view` 给出逐 tick 页数分层与单安排验算；`admission`、`admissions`、`request-status` 回读持久单据与请求聚合状态。写入口 `admit` 提交具体安排，合规则落同名 `plan`（可带 `worker`/`run` 立即执行），不合规则持久 `held`（期限内另有合规安排）或 `waiting`（期限内无任何安排）并附具体溢账与替代；`admission-launch` 对既有 `plan` 在启动瞬间重算物理容量（含实时旁路租约），不合规只落暂缓单据、不产生 run。既有 `launch` 在创建 run 前复用同一逐 tick 物理闸门（base + GPU 页 + 栅栏权威窗口占用 + 实时租约 ≤ rank 物理页），超容量以 `Problem` 拒绝且不写 run。持有/等待单据可经新连接读回，`request-status.outcome` 取值 `completed`/`launched`/`admitted`/`held`/`waiting`/`no_admission`，与正常完成可区分。端到端复现命令为 `PYTHONPATH=src python3 -m pagehold repro`（回归 `PYTHONPATH=src python3 -m unittest discover -s tests`，或 `bash scripts/reproduce.sh`）。

HTTP 接口读操作使用 `GET /arena/<操作名>` 与查询参数，写操作使用 `POST /arena/<操作名>` 与 JSON 对象。失败写操作未提交并返回 HTTP 400 或 CLI 状态 2；容量暂缓是已持久化的正常返回（HTTP 200，单据 `status` 为 `held`/`waiting`）。服务可通过 `GET /healthz` 实测。捕获可用 `python3 -m pagehold export-capture <window>` 直接导出 JSONL 到标准输出，供 `python3 -m pagehold load` 在另一账本读取。
