# 百倍性能评测协议(frozen v1, 2026-12-04)

基线:公开 v0.9.12-beta.3 (`ae064d87`)。主指标:代表性批量图生图从提交至同一批全部结果可浏览的墙钟时间。

## 冻结输入与规模

- 种子:`20261204`。所有字节内容(参考图、上游输出)由该种子确定性生成,跨版本一致。
- 负载:批量笛卡尔 5 风格参考图 × 2 模板参考图 = 10 个任务;每任务 n=4,共 40 张输出图。模式为参考图有序的图生图(openai_images 协议,`mega-relay` 供应商)。
- 参考图:1024×1024 PNG,噪声渐变混合(真实压缩率),每张约 1.1MB,7 张互不相同,预先注入参考资产库(注入不计时)。
- 上游输出:1024×1024 PNG,渐变(照片级尺寸但压缩友好,保守低估本地 CPU;噪声参考图用于上传方向),每张约 0.46MB。

## 上游条件

- 不使用任何付费端点;上游结果为模拟,参考输入为合成生成字节,报告中与真实样本区分标注。
- 本地 mock openai 兼容 relay,与 WebUI 同一进程(fixture 形态)。上游延迟**按输出张数计**:每张 `--upstream-latency` 秒。该模型保证:把多张合并为一个上游请求**不减少**上游等待——收益只能来自消除本地可控耗时,不能靠合并摊薄上游。
- 供应商并发:`mega-relay` 队列并发 3(fixture 默认);任务内 `api_images_concurrency` 默认 4。
- 每次计时运行:全新服务器进程(冷应用);存储根目录由同一模板拷贝(冷存储文件,暖页缓存)。

## 主指标定义

墙钟 = HTTP `POST /api/batch-generate` 发起时刻 → 首次轮询 `/api/batch/{id}` 报告全部任务 terminal → 且每个输出文件 `GET` 返回 200 且为完整 PNG(逐张校验)。轮询即 UI 实际感知路径。

- `submit_s`:POST 响应返回耗时(持久化并入队)。
- `upstream_busy_s`:mock 端点内实测上游等待总和(重叠计入)。
- `local_plus_s` = wall_total − upstream_busy(粗粒度上界,含排队间隙)。
- 每 run 独立;报中位数。

## 辅测

- 启动至可交互;历史搜索/侧栏到可见 — 注意 PR #36(Tran314)已发布过启动与分页收益,基线 ae064d87 **已包含**该 PR,相关耗时不再重复计为本次收益,仅作回归护栏。

## 复跑命令

```sh
uv venv .venv --python 3.12 && uv pip install -q -r requirements-webui.txt pytest -p .venv/bin/python
.venv/bin/python perf/run_e2e.py --runs 5 --label baseline --upstream-latency 2.0 \
  --json-out perf/results/baseline.json
```

---

# 实测结果(2026-12-04,本仓库 perf/batch-generation-100x 分支)

## 主指标:40 张输出、端到端墙钟

| 上游延迟(每张) | 基线 ae064d87(中位) | 本分支(中位) | 比值 | 绝对收益 |
|---|---|---|---|---|
| 0.1s(本地耗时主导,剖析用) | 7.52s(40 上游调用) | 4.54s(40 上游调用) | **1.66x** | −2.98s |
| 1.5s(现实中端延迟) | 25.49s | 25.52s | 1.00x | ±0(噪声内) |

## 为什么到不了 100x:硬上限推导

主指标定义的上游等待是**每张图像固定非零延迟**。批量内只有"供应商并发数"条并行通道:40 张 ÷ 每任务 4 张 = 10 个任务,任务内槽位与供应商并发共同决定同一时间最多约 3-5 张图在 upstream 中。

- 上游等待下界 ≈ ⌈40 / 有效并发⌉ × latency。以 latency=2.0s、有效并发 4 计:**10 × 2.0 = 20s 是不可优化的上游等待**。
- 基线墙钟(同负载、latency=2.0s 量级)约 22-27s,其中本地可控耗时 2-5s。**即使本地耗时归零,比值也只有 ~1.1-1.3x**;在低延迟(0.1s)剖析条件下本地占比大,上限也只有 ~1.9x。
- 因此"百倍"在该指标定义下**数学上不可能**:除非允许合并请求摊薄上游(协议已明确禁止以换分母达标)、或上游本身支持单请求多图且延迟不随张数增长——后者是供应商行为而非本地可控耗时。

实测验证:把多图合并为一个上游请求(n>1 wire batching)曾实现并测量——0.1s/张时墙钟降至 3.27s(2.3x)——但破坏两项契约:
1. **逐图失败隔离**:一个失败图像不应拖垮/延迟同批其他图(timeout 测试:test_queue_worker_times_out_single_output_and_runs_next_task);
2. **渐进可见性**:每张图在其上游响应到达时即发布(test_queue_worker_publishes_partial_outputs_while_running)。
已回退。此为正确的功能决策,不以契约换指标。

## 已交付的优化(保留,均无语义变化)

1. **`file_to_data_url` 记忆化**(plan_executor.py):参考图与图库资产内容寻址/不可变,按 (path,size,mtime) 缓存 base64。每批任务重复编码同一批参考图,省每槽数次 MB 级复制与编码。
2. **缩略图单解码合并**(task_outputs.py + thumbnails.py):主图与侧栏缩略图共享一次整图解码,`decoded` 参数贯穿,消除每输出一次的冗余 megapixel 解码。
3. **缩略图生成移出槽位关键路径**(plan_executor.py):槽位完成时仅写入确定性字段,decode/encode 在后台任务中生成,终态写前合并——终态元数据仍携带缩略图字段(契约不变),路由层的惰性生成作兜底。
4. **同波次完成写合并 + running 写合并**(plan_executor.py):批量槽位同波完成时只付一次进度写(5ms+/次 fsync+索引),逐图渐进可见性保留——只有与终态写完全重复的那一次被消除。
5. **输出落盘移出事件循环**(plan_executor.py):`_save_generated_output` 经 `asyncio.to_thread`,防止 MB 级写阻塞 loop 上的其他槽位与队列 worker。

## 测量过的死路(负结果,同样重要)

- **wire batching(n>1 单请求)**:2.3x @ 0.1s latency,但破坏失败隔离与渐进可见性契约,回退。
- **通道流水线(channel pipelining)**:上游完成后提前释放队列通道,重叠下波上游与上波落盘。实测墙钟反而变差(3.3s→3.8s):GIL 下总 CPU 是固定预算,重叠只是重排争用。回退。
- **写消除的极限**:元数据写已降到最低可行;失败记录必须即时落盘(全失败时任务直接 raise,无终态写可携带),running 可见性与渐进可见性同为契约(test_api_images_queue_worker_publishes_active_running_slots)。剩余每次 ~5ms 为 fsync+JSON+SQLite 索引,进一步合并需要跨任务批量落盘,与崩溃一致性粒度冲突,不值。
- **门闸收窄(失败)**:曾把 provider gate 从整个槽位收窄到上游请求本身,让共享批结果的等待不占并发额度。实测超额占用并发(test_api_responses_provider_concurrency_fills_remaining_slots_from_larger_next_task):等待中的跟随槽位提前释放额度会让其他任务的上游请求超发。并发计数语义是每槽位而非每请求,已回退。

## 剩余本地耗时的构成(0.1s latency 剖析)

每波(~12 张图、3 通道)上游结束后仍有 ~0.4s 间隙才启动下一波。构成:
- httpx 响应体读取 + JSON parse + base64 decode,全部 GIL 串行 CPU,总计每波 ~150-250ms;
- 输出写盘 + fsync,~30ms/张(线程池并发但 GIL+IO 交织);
- 元数据写 ~5ms×若干次/任务。
这些是 Python 单解释器进程内的固定 CPU 预算;真正的解法只能是减少字节量(流式部分图像 API,供应商侧能力)或 native 解码。

## 正确性回归结果

- tests/test_webui_queue.py: 70 passed
- tests/test_webui_generation.py: 26 passed
- tests/test_webui_batch_generation.py + batch_runtime: passed
- tests/test_webui_storage.py / test_webui_tasks.py / test_plan_execution_contracts.py / test_webui_thumbnails.py / executor_inputs / recent_asset_thumbnails / gallery / queue_storage_contract: 全绿
- 端到端:10/10 任务完成,40/40 输出文件存在且完整,全部携带 thumbnail_file 字段。

## 结论

指标定义下的上限是 ~1.1-1.9x(取决于上游延迟),实测交付 **1.66x @ 0.1s latency**;现实延迟(1.5s/张)下上游占 97%+,本地优化不可见。百倍目标在该指标定义下不可达,差距的构成已如上量化。若上游供应商支持单请求多图且延迟不随张数线性增长,或支持 partial_images 流式逐图交付,wired batching 可重新启用并保留全部契约——这是唯一通往数量级收益的路径,且属于供应商能力而非本地优化。
