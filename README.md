# Pagehold 推理工作区工作台

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
export PYTHONPATH=src
python3 -m pagehold demo
python3 -m pagehold bench --size 4096 --rounds 5
python3 -m pagehold fuzz --cases 1000 --seed 1381
```

一键复现本次班次复核与 `probe-4` 接纳（离线、仅标准库，自动跑回归并在 `state/repro/` 建三本干净账）：

```bash
bash scripts/reproduce.sh            # = 全部回归测试 + python3 -m pagehold repro
# 或只跑端到端复现：
PYTHONPATH=src python3 -m pagehold repro --workdir state/repro
```

需要 Python 3.11，无需联网或安装依赖。默认账本是 `state/pagehold.sqlite3`。用 `--db` 或环境变量 `PAGEHOLD_DB` 指定独立账本，同名同内容的操作可安全重试。`demo` 导入两窗证据，跑一次人工签发、工作区执行、发布、读取和确认，输出实际客户端回执。

## 本次班次结论：相同看板不等于相同处置

`obs-a` 与 `obs-b` 的看板聚合指标完全相同（8 个完整 tick、`covered_page_ticks=72`、两卡峰值都是 6、末 tick 都是 2、栅栏完成计数都是 `{4:1,6:1}`），但缓冲身份级证据相反：

| rank=east，请求 `probe-4`（arrive=4，deadline=7，4 个标量，`max_host_copy=16`，rank 8 页 / 模型常驻 base=2 / 每页 16B，宿主 2 页、16B/tick） | `obs-a` | `obs-b` |
|---|---|---|
| 宿主预告 `tile-u`（3 页，`[0,4)` 预计释放） | 栅栏 `completed=4`，一致 | 栅栏 `completed=6`，设备晚 2 tick 释放 |
| 宿主预告 `tile-v`（1 页，`[0,6)` 预计释放） | 栅栏 `completed=6`，一致 | 栅栏 `completed=4`，设备早 2 tick 释放 |
| 分配器校准后 east 占用（`count-idle40+base2`）t4–5 / t6 | 3 页（=base2+`tile-v`1）/ 2 页 | 5 页（=base2+`tile-u`3）/ 2 页 |
| 宿主报价的 naive 处置 `tick4 / gpu_rows=4` | 物理账 `2+1+4=7 ≤ 8`，**成立**，ready=5 | 物理账 `2+3+4=9 > 8`，**不成立**；宿主报价只看到预告的 1 页，报 `free_gpu=5` |
| 复核给出的最早合规安排 | `gpu=4 / host=0 @4`，ready=5，拷贝 0B | `gpu=3 / host=1 @4`，ready=5，拷贝 8B（`2+3+3=8` 恰好顶满） |
| 同输入的等待替代安排 | `gpu=4 @4` 即可 | 等 `tile-u` 栅栏在 6 释放后 `gpu=4 @6`，ready=7（=deadline），拷贝 0B |

独立空载探针（`probe-0`，idle=40，原始读数含模型常驻页与固定偏置）校准出的逐时页数与设备栅栏重建完全一致，因此 `obs-b` 的分歧不是采样噪声。看板把两卡逐时再分配抵消成相同池化曲线（`obs-a` t4–5 是 east 1/west 3，`obs-b` 是 east 3/west 1，池化都是 8），又不带缓冲名与来源口径，所以不能据此对两个窗口下同一处置。复核入口会把 rank、时段、缓冲身份、四类来源读数、缺口和冲突逐条读回。

## 复核与接纳流程（新入口）

所有新操作与既有 CLI/HTTP 共用同一张服务表和事务边界：

| 操作 | 入口 | 作用 |
|---|---|---|
| `review` | 查询 | 一次读回一个请求在全部（或指定）封存窗口的逐源对账、缺口、跨窗结论码与全部合规安排；请求固定 rank 给完整逐 tick 账，同机其他 rank 见 `all_rank_evidence` |
| `capacity-view` | 查询 | 按 tick 展开 base / 窗口缓冲 / 旁路租约分层页数与空闲页，可带 `tick,gpu_rows` 做单安排验算 |
| `admit` | 写 | 提交具体 `{admission,request,window,tick,gpu_rows,operator,gpu_rows}` 接纳决定；合规则同时落普通 `plan`，不合规则持久化 `held`/`waiting` 回件 |
| `admission-launch` | 写 | 对**已存在的 plan** 在启动瞬间按当前证据 + 实时旁路租约再闸门；合规则真正 `launch`，不合规则只持久化暂缓记录，绝不产生超容量 run/delivery |
| `admission` / `admissions` | 查询 | 按 `(request, admission)` 读回持久接纳/等待单据（重连可读） |
| `request-status` | 查询 | 请求级聚合：`completed / launched / admitted / held / waiting / no_admission`，附 admissions、runs、deliveries、receipts 与 wait replies |

`review` 输出的 `comparison.conclusion_code`：`SAME_DASHBOARD_DIFFERENT_DISPOSITION`（样例两窗即此码）、`SAME_DASHBOARD_SAME_DISPOSITION`、`DASHBOARD_DIFFERS`、`SAME_DASHBOARD_ARRANGEMENT_DIFFERS`。采样缺口出现在每窗 `reconciliation.sampling_gaps` 与 `evidence_limits`；来源对不上出现在 `reconciliation.buffers[].agreement`（`matched / device_released_earlier / device_released_later / host_forecast_only / device_fence_only`）。结论只在证据支持的范围给出：缺锚点、缺采样、只有栅栏没有页数记录都会显式列出，不补值。更换窗口名、缓冲名或采集/导入顺序后，同一入口按名称键和排序扫描工作，回归 `tests/test_admission.py::TestEvidenceReview::test_same_entry_works_after_renamed_buffers_window_and_shuffled_order` 锁定。

物理容量闸门有两道：`admit`/`admission-launch` 在接纳时按“base 常驻 + 请求 GPU 页 + 栅栏权威窗口占用 + 实时租约”逐 tick 验算并持久化决定；既有 `launch` 在创建 run 前用同一引擎再验一次，超容量直接返回 CLI 状态 2 / HTTP 400 风格的结构化错误且不写 run（错误含具体 tick 与 `required > physical` 分层账）。因此无论走新接纳入口还是旧 `launch`，都不可能交付超过物理容量的成功结果；旧人工链中所有合规正常用例（如 `routine-4`/`obs-a`/tick4/4 行）行为不变。

### 逐步复现：复核两窗并交付 probe-4 所选方案

```bash
export PYTHONPATH=src
DB=state/acceptance.sqlite3
rm -f "$DB" "$DB-wal" "$DB-shm"
python3 -m pagehold --db "$DB" load sample_data/station.jsonl
python3 -m pagehold --db "$DB" call review '{"request":"probe-4"}'
# 只看 obs-b / 两个指定窗（HTTP 查询用逗号分隔）：
python3 -m pagehold --db "$DB" call review '{"request":"probe-4","window":"obs-b"}'
python3 -m pagehold --db "$DB" call review '{"request":"probe-4","windows":"obs-a,obs-b"}'
```

选定方案：在 `obs-b` 的设备真实占用下，把最后 1 个标量（值 16→49）放宿主，`gpu_rows=3`、`host_rows=1`，tick 4 启动、tick 5 可读，宿主回传 8 字节（预算 16），GPU 工作区 3 页（保留 48B、线上词 24B），宿主工作区 1 页（保留 16B、线上 8B）。

```bash
python3 -m pagehold --db "$DB" call admit '{"admission":"probe4-split-admit","request":"probe-4","window":"obs-b","tick":4,"gpu_rows":3,"operator":"oncall","plan":"probe4-split"}'
python3 -m pagehold --db "$DB" call launch  '{"run":"probe4-split-run","plan":"probe4-split","worker":"worker-a"}'
python3 -m pagehold --db "$DB" call publish '{"delivery":"probe4-split-result","request":"probe-4","run":"probe4-split-run"}'
python3 -m pagehold --db "$DB" call pull    '{"delivery":"probe4-split-result","request":"probe-4","consumer":"frontend","at":5}'
RSHA=$(python3 -m pagehold --db "$DB" call receipt '{"delivery":"probe4-split-result","request":"probe-4","consumer":"frontend"}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["receipt_sha256"])')
python3 -m pagehold --db "$DB" call ack     "{\"request\":\"probe-4\",\"delivery\":\"probe4-split-result\",\"consumer\":\"frontend\",\"at\":5,\"receipt_sha256\":\"$RSHA\"}"
python3 -m pagehold --db "$DB" call service-report '{"request":"probe-4"}'
# 回读真实向量与交接回执：delivery.values == [7,13,25,49]，receipt/ack 摘要一致。
python3 -m pagehold --db "$DB" call verify-receipt '{"request":"probe-4","delivery":"probe4-split-result","consumer":"frontend"}'
python3 -m pagehold --db "$DB" call workspace '{"run":"probe4-split-run"}'
```

同一输入上的另一种合规安排（等本地空间，`gpu_rows=4`、tick 6、ready=7、零拷贝、GPU 4 页保留 64B）也实际跑通，用于对照请求端完成时间与成本：

```bash
python3 -m pagehold --db "$DB" call admit '{"admission":"probe4-wait-admit","request":"probe-4","window":"obs-b","tick":6,"gpu_rows":4,"operator":"oncall","plan":"probe4-wait"}'
python3 -m pagehold --db "$DB" call launch  '{"run":"probe4-wait-run","plan":"probe4-wait","worker":"worker-a"}'
python3 -m pagehold --db "$DB" call publish '{"delivery":"probe4-wait-result","request":"probe-4","run":"probe4-wait-run"}'
python3 -m pagehold --db "$DB" call pull    '{"delivery":"probe4-wait-result","request":"probe-4","consumer":"frontend","at":7}'
python3 -m pagehold --db "$DB" call compare-runs '{"left":"probe4-split-run","right":"probe4-wait-run"}'
# equal_outputs=true；runs 依次为 ready_at=5/copy=8/gpu=3 与 ready_at=7/copy=0/gpu=4。
```

### 旁路租约生效时：先留计划，再交租约，闸门启动与等待回件

另建一本同输入账。先经既有 `plan` 入口留下排班器按宿主预告报价的 naive 计划（`obs-b / tick4 / gpu_rows=4`，旧报价认为 `free_gpu=5`），再用**现有旁路租约入口**提交 `sample_data/outside-lease.json`（`trace-capture-9`，east 3 页，`[4,8)`，owner=profiler），在租约生效时走新闸门：

```bash
DB2=state/lease-acceptance.sqlite3
rm -f "$DB2" "$DB2-wal" "$DB2-shm"
python3 -m pagehold --db "$DB2" load sample_data/station.jsonl
python3 -m pagehold --db "$DB2" call plan '{"plan":"probe4-naive","request":"probe-4","window":"obs-b","tick":4,"gpu_rows":4,"operator":"scheduler"}'
python3 -m pagehold --db "$DB2" call outside-lease - < sample_data/outside-lease.json
python3 -m pagehold --db "$DB2" call live-arena '{"machine":"station-7","rank":"east","starts":4,"ends":8}'
python3 -m pagehold --db "$DB2" call admission-launch '{"admission":"probe4-lease-hold","plan":"probe4-naive","worker":"worker-a","run":"probe4-naive-run","operator":"oncall"}'
```

闸门按同一时钟叠加三层真实占用：tick 4 为 base 2 + `obs-b` 设备栅栏仍未释放的 `tile-u` 3 页 + 旁路租约 3 页 + 请求 GPU 4 页 = 12 > 物理 8，故返回并持久化 `status:"held"`、`reason_code:"REQUESTED_ARRANGEMENT_OVER_CAPACITY"`，`overflow_ticks` 记录具体溢账，`alternatives` 给出期限内唯一合规安排 `tick6/gpu3/host1/ready7/copy8`；**不创建** `probe4-naive-run` 与任何 delivery。新进程重连回读仍能区分等待与完成：

```bash
python3 -m pagehold --db "$DB2" call admission       '{"request":"probe-4","admission":"probe4-lease-hold"}'
python3 -m pagehold --db "$DB2" call request-status  '{"request":"probe-4"}'   # outcome=held
python3 -m pagehold --db "$DB2" call run '{"run":"probe4-naive-run"}'          # unknown run
```

当班同事接纳替代安排后，请求方仍拿到真实结果与回执（租约在 tick 6 仍有效，但该 tick 窗口缓冲已按栅栏释放，`2+0+3+3=8` 恰好合规）：

```bash
python3 -m pagehold --db "$DB2" call admit '{"admission":"probe4-recover","request":"probe-4","window":"obs-b","tick":6,"gpu_rows":3,"operator":"oncall","plan":"probe4-recover"}'
python3 -m pagehold --db "$DB2" call launch  '{"run":"probe4-recover-run","plan":"probe4-recover","worker":"worker-a"}'
python3 -m pagehold --db "$DB2" call publish '{"delivery":"probe4-recover-result","request":"probe-4","run":"probe4-recover-run"}'
python3 -m pagehold --db "$DB2" call pull    '{"delivery":"probe4-recover-result","request":"probe-4","consumer":"frontend","at":7}'
```

若在申请期限内连最小拆分（`gpu_rows=2`，宿主最多 2 行）都无处可放——例如再经同一 `outside-lease` 入口提交一路重叠的 3 页租约 `trace-capture-10 [4,8)`——`admission-launch` 会持久化 `status:"waiting"`、`reason_code:"NO_LAUNCHABLE_ARRANGEMENT"`、`alternatives:[]` 和逐 tick 容量账；重连后 `request-status.outcome="waiting"`，且没有 run/delivery，调用端可据此与正常完成区分。该分支由 `tests/test_admission.py` 与 `pagehold repro` 的第三本账自动复现。

## 班次数据和时钟

`sample_data/station.jsonl` 按来源收录拓扑、请求和采集记录。`routine-4` 对应正常人工例程，`probe-4` 是另一个待接纳前向。`obs-a`、`obs-b` 每窗含宿主预告、设备栅栏、独立空载读数和分配器采样。来源行没有诊断标签。`sample_data/outside-lease.json` 是通过同一持久入口提交的另一项活跃资源。

分配器在 ticks `t` 的读数适用于 `[t,t+1)`。`enter` 含起点，`expected_free`、`completed` 和 `ends` 均为不含的末端，分别是宿主预告、设备确认和旁路租约结束。空载探针的原始读数含模型常驻页及计数器的固定偏置。GPU 容量和占用按同一拓扑物理页计量。每个标量占一个工作区页，传输只包含每值一个 8 字节小端有符号字。GPU 和已配的宿主工作区分别保留。同一请求固定在指定 GPU，可按申请约束将连续尾部交给宿主计算并回传。

算子在 `start` 到 `ready_at` 之间占用工作区，`ready_at` 可与 `deadline` 相同。宿主每 tick 有固定回传带宽，GPU 本地处理和宿主回传可并行，至少使用一个 tick。模拟器用分开的可写字节页运行整数投影、拼接真实包和保存凭据。系统现有人工计划按冻结的宿主预告报价。旁路租约是另一本实时账的实际占用记录，通过 `live-arena` 读回，且不会改变已封存的采集窗口。

## 操作链（保留的旧人工流程）

```bash
python3 -m pagehold load sample_data/station.jsonl
python3 -m pagehold call dashboard '{"window":"obs-b"}'
python3 -m pagehold call raw-capture '{"window":"obs-b"}'
python3 -m pagehold call host-calendar '{"request":"routine-4","window":"obs-a","gpu_rows":4}'
python3 -m pagehold call plan '{"plan":"manual-1","request":"routine-4","window":"obs-a","tick":4,"gpu_rows":4,"operator":"oncall"}'
python3 -m pagehold call launch '{"run":"run-1","plan":"manual-1","worker":"worker-a"}'
python3 -m pagehold call publish '{"delivery":"result-1","request":"routine-4","run":"run-1"}'
python3 -m pagehold call pull '{"delivery":"result-1","request":"routine-4","consumer":"frontend","at":5}'
python3 -m pagehold call receipt '{"delivery":"result-1","request":"routine-4","consumer":"frontend"}'
```

旧人工链仍按冻结的宿主预告报价，`demo` 与 `tests/test_entry.py`、`tests/test_control.py`、`tests/test_egress.py` 等保持其正常用例不变；新复核接纳流程在其之上增加逐源对账、物理容量闸门和持久等待回件，执行与交接仍复用 `plan → launch → publish → pull → ack`。

`call` 带 `-` 从标准输入读取 JSON。调试时可先提交 `outside-lease` 再查询 `live-arena`。`wire-proof` 和 `workspace` 分别查看分段结果摘要和真实工作区尺寸。`ack` 可携已读回执的 `receipt_sha256` 确认消费，`service-report` 读取已确认的延迟与传输账。`review`、`capacity-view`、`admission`、`admissions`、`request-status` 为只读复核入口；`admit`、`admission-launch` 为写入口。`python3 -m pagehold call --help` 列出全部操作。

## HTTP 和部署

```bash
python3 -m pagehold serve --port 20460
```

另一个终端访问 `http://127.0.0.1:20460/healthz`。`GET /arena/dashboard?window=obs-a` 读同一仓；复核用 `GET /arena/review?request=probe-4`（可加 `&window=obs-b` 或 `&windows=obs-a,obs-b`），容量分层用 `GET /arena/capacity-view?request=probe-4&window=obs-b&tick=4&gpu_rows=3`，重连回件用 `GET /arena/request-status?request=probe-4` 与 `GET /arena/admission?request=probe-4&admission=probe4-lease-hold`。写请求使用 `POST /arena/<操作名>` 和 JSON，例如 `POST /arena/admit`、`POST /arena/admission-launch`、`POST /arena/pull`。失败的容量接纳返回 HTTP 200 且单据状态为 `held`/`waiting`（这是持久回件而非成功交付）；参数或事务冲突返回 400。`docker compose up --build` 可选，只启动一个本地服务且端口为 20460。
