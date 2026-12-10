# Pagehold 推理工作区工作台

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
export PYTHONPATH=src
python3 -m pagehold demo
python3 -m pagehold bench --size 4096 --rounds 5
python3 -m pagehold fuzz --cases 1000 --seed 1381
```

需要 Python 3.11，无需联网或安装依赖。默认账本是 `state/pagehold.sqlite3`。用 `--db` 或环境变量 `PAGEHOLD_DB` 指定独立账本，同名同内容的操作可安全重试。`demo` 导入两窗证据，跑一次人工签发、工作区执行、发布、读取和确认，输出实际客户端回执。

## 班次数据和时钟

`sample_data/station.jsonl` 按来源收录拓扑、请求和采集记录。`routine-4` 对应正常人工例程，`probe-4` 是另一个待接纳前向。`obs-a`、`obs-b` 每窗含宿主预告、设备栅栏、独立空载读数和分配器采样。来源行没有诊断标签。`sample_data/outside-lease.json` 是通过同一持久入口提交的另一项活跃资源。

分配器在 ticks `t` 的读数适用于 `[t,t+1)`。`enter` 含起点，`expected_free`、`completed` 和 `ends` 均为不含的末端，分别是宿主预告、设备确认和旁路租约结束。空载探针的原始读数含模型常驻页及计数器的固定偏置。GPU 容量和占用按同一拓扑物理页计量。每个标量占一个工作区页，传输只包含每值一个 8 字节小端有符号字。GPU 和已配的宿主工作区分别保留。同一请求固定在指定 GPU，可按申请约束将连续尾部交给宿主计算并回传。

算子在 `start` 到 `ready_at` 之间占用工作区，`ready_at` 可与 `deadline` 相同。宿主每 tick 有固定回传带宽，GPU 本地处理和宿主回传可并行，至少使用一个 tick。模拟器用分开的可写字节页运行整数投影、拼接真实包和保存凭据。系统现有人工计划按冻结的宿主预告报价。旁路租约是另一本实时账的实际占用记录，通过 `live-arena` 读回，且不会改变已封存的采集窗口。

## 操作链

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

`call` 带 `-` 从标准输入读取 JSON。调试时可先提交 `outside-lease` 再查询 `live-arena`。`wire-proof` 和 `workspace` 分别查看分段结果摘要和真实工作区尺寸。`ack` 可携已读回执的 `receipt_sha256` 确认消费，`service-report` 读取已确认的延迟与传输账。`python3 -m pagehold call --help` 列出全部操作。

## HTTP 和部署

```bash
python3 -m pagehold serve --port 20460
```

另一个终端访问 `http://127.0.0.1:20460/healthz`。`GET /arena/dashboard?window=obs-a` 读同一仓。写请求使用 `POST /arena/<操作名>` 和 JSON，例如 `POST /arena/pull`。`docker compose up --build` 可选，只启动一个本地服务且端口为 20460。
