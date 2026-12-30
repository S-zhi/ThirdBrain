# ThirdBrain v1 交付说明

## v1.2 网关契约与检索体验

基线为 `main` 的 `756e266`。

- #75 将 Gateway 自定义模型集中到 [schemas.py](../src/gateway/schemas.py)。旧路径仍可导入，公开 OpenAPI 不变。参见[接口与字段清单](../src/gateway/README.md)。
- #104 修复 `src.script.ingest` 的整批重复跳过路径。批内同一 ID 的内容一致且全部跳过时，记录为 `skipped`，CLI 返回 0。忽略摄取时间差异，保留内容冲突和解析失败。此规则不查询历史集合，也不改变管理接口的导入状态。
- `/web/` 支持综合检索和精确名称查询。可调整命名空间、版本和结果上限，查看耗时、展开契约并复制文档。运行 `uv run python tests/manual/smoke_web.py` 自动启动并清理离线演示。需系统 Chrome、Chromium 或 `uv run playwright install chromium`。使用现有演示时设置 `DEMO_PORT` 和相同的 `KNOWLEDGE_API_KEY`。

本轮单测通过 622 项、跳过 28 项。MongoDB 8.0.12 单节点副本集、Redis 和真实 Zvec 联测通过 663 项，跳过 9 项百炼实测和 1 项外部语料测试。Benchmark 2 项通过。OpenAPI 的 15 条路径和 85 个组件与基线一致。Chrome 在 1440 和 390 像素均通过，无控制台错误、页面异常、控件重叠或横向溢出。仍有一条 Starlette TestClient 弃用警告。

## v1.1 可靠性、原子性与性能

基于 `main` 的 `63a1791`。#20 的 UTC 游标编码和旧游标解码已在基线修复，本轮复验通过。

| Issue | 本轮交付 |
|---|---|
| #19、#14、#23 | Zvec 重建和八份调试产物在同盘暂存后原子发布。文档同步保留历史备份，校验副本后替换目标，支持中断恢复 |
| #8、#33、#79 | 回填旧图断裂标志，读写和统计排除断裂边，新增四个 `_active` 部分索引并保留旧索引。知识库和图共用漂移检测，处理空库与并发建索引。复验已有的有向关系反转、可空分数排序与流式导出 |
| #52、#49、#50 | 查询与 YAML 导入默认每批最多并发 8 项，保持顺序并隔离失败。Redis 使用非事务流水线，逐项统计成功次数 |
| #21、#37、#45、#46 | 批量写入先计算向量再打开集合，查询复用模型，百炼区分临时与永久错误，每 100 次退出集合会话触发一次显式 GC |
| #24、#25、#26、#22、#27 | 保留只读 `mongo_id` 且创建无需回读。对账兼容映射、列表和空结果。相同声明合并证据并保留最高置信度。身份字段拒绝 U+001F，向量读取支持 `include_vector=False` |

部署仍采用单进程 Zvec。局部重建需预留整库副本空间，覆盖非空目录要求文件系统支持 Linux `renameat2(RENAME_EXCHANGE)`，不支持时保留旧目录并报错。Zvec 物理主键使用 64 位十六进制摘要，业务字段与检索返回保留完整的 `art_` ID。

本轮验收使用 Python 3.14.10、MongoDB 8.0.12 单节点副本集、Redis 和真实 Zvec。单测 597 通过、28 跳过，启用 MongoDB 与 Redis 的全套测试 638 通过、10 跳过，Benchmark 2 通过。跳过项为未启用的外部服务或缺失的离线语料，完整运行仅跳过 9 个百炼实测和 1 个语料测试。Ruff 检查与格式、全仓 mypy、22 个变更源码文件的严格类型检查、演示自检、Chrome 1440 / 390 像素冒烟及 `git diff --check` 均通过。Starlette TestClient 仍有一条弃用警告。

## 本机验收

Linux x86-64、Python 3.14.10、Zvec 0.6.0 已验证。使用仓库根目录和锁文件，其他平台需确认 Zvec wheel 可用。

```bash
uv sync --locked
uv run python -m src.cli.demo --check
uv run python -m src.cli.demo
```

检查应输出 `PASS health web auth ingest name batch semantic scope retrieval`。打开 [查询页](http://127.0.0.1:8000/web/)，输入终端临时密钥或已导出的 `KNOWLEDGE_API_KEY`。查询 `CreateTensor`，在 `org.example.tensor.v1` / `v1` 可见 `Tensor *CreateTensor(Desc *desc)`，改为 `v2` 应拒答。

演示使用真实 FastAPI、YAML 解析、临时 Zvec 和检索管线。样例为虚构 API，词项散列仅供连通性验证。Wiki 为空，查询快照最多 100 条，仅开放向量写入、Agent 查询、统一检索及页面。正常退出清理临时集合。生产网关不会自动切换到演示数据。

## 持久化部署与边界

从 [.env.example](../.env.example) 创建本机配置，生产用进程管理器注入密钥。鉴权和 Redis 直接读取进程环境。使用文件时在仓库根目录运行以下命令。

```bash
uv sync --locked
uv run uvicorn src.main:app --host 127.0.0.1 --workers 1 --env-file .env
```

1. **MongoDB** 使用已初始化且有主节点的副本集。配置含认证、TLS、实际主机和 `replicaSet` 的 `RAG_MONGO_URI`，指定 `RAG_MONGO_DATABASE`，启用 `RAG_MONGO_USE_TRANSACTIONS=true`。首次部署用 `RAG_MONGO_INIT_MODE=auto`，确保服务账号可建集合和索引。单机模式关闭事务，发布边界见 #42。
2. **Redis** 热力图需 `REDIS_ENABLED=true`、可访问的 `REDIS_URL` 和环境独立的 `REDIS_KEY_PREFIX`。模板默认关闭，省略开关则尝试连接。启动时连接失败仅影响热力图。
3. **向量检索** 默认百炼使用 `DASHSCOPE_API_KEY` 和 `config.yaml` 的 `qwen3.7-text-embedding`（2048 维）。本地方案将 `embedder.type` 设为 `local`，预缓存 `sentence-transformers/all-MiniLM-L6-v2`（384 维），安装和启动命令分别使用 `uv sync --locked --extra local` 和 `uv run --extra local uvicorn …`。单进程独占持久化的 `zvec.collection_path`。首次导入选 `store_alias=default`，切换模型或维度时在新集合重建，再切换读取配置。
4. **反向代理** 在同源 HTTPS 入口终止 TLS，先做用户认证、授权和限流。浏览器仅需 GET `/web/*`、`/health` 和 POST `/api/v1/retrieval/query`、`/api/v1/agent/query/once`。代理移除客户端的鉴权头，再按授权注入服务端 `X-API-Key`，避免记录凭证。综合检索请求必须限制 `update_wiki=false`，该字段在 API 中默认开启。管理、写入、内部接口和文档页留在受控网络。
5. **验收** 检查 `/health` 中 status、mongo、auth_configured、embedding_configured 和预期的 redis 状态。再用已入库的名称和版本查一次，换到不存在的版本确认无命中。仅有 HTTP 200 无法证明模型凭证或集合内容有效。

| 接口 | 行为 |
|---|---|
| `GET /health` | 返回 200 表示存活。检查 `status` 和初始化标志。未持续探测凭证、外部网络或索引内容 |
| `POST /api/v1/admin/yaml-imports/batch` | 从 `RAG_YAML_IMPORT_ALLOWED_ROOTS` 允许的服务端路径幂等写入 MongoDB，不生成向量 |
| `POST /api/v1/admin/rag-construction/zvec/index` | 请求体传 `yaml_content` 和 `store_alias`。使用 `default` 写入查询集合，省略别名则写入 `schema21` 影子集合 |
| `POST /api/v1/agent/query/once`、`batch` | 名称或语义查询，强制 namespace 和 version，MongoDB 尽力记录快照。网页精确名称使用 once |
| `POST /api/v1/retrieval/query` | 先查已发布 Wiki，未命中或弱命中再查原始 RAG。`/web/` 按同源调用并关闭自动写回 |
| `POST /api/v1/knowledge/query`、`update` | 查询已发布知识。更新需要 `KNOWLEDGE_LLM_API_KEY` 或 `OPENAI_API_KEY` |
| `GET /api/v1/heatmap/data`、`collections` | Redis 可选，缺失时返回 disabled。图查询见 `GET /api/v1/graph/edges` |

所有 `/api/v1/*` 使用同一个 `KNOWLEDGE_API_KEY`，支持 Bearer 或 `X-API-Key`。旧 Agent 客户端也需传密钥。服务端缺少配置返回 503，认证失败返回 401。密钥具有管理权限，勿交给不可信浏览器用户。公网部署需在上游实施 TLS、角色授权和限流。`/internal/v1/agent-data/*` 独立使用 `X-Agent-Platform-Key`。可选 Go 服务需先[生成 Kitex 代码](../agent-platform/README.md)。

生产使用 MongoDB 8、Zvec 和默认百炼向量服务。缺失 MongoDB 时保留健康检查和静态页，依赖它的服务返回 503。Redis 使用 `REDIS_ENABLED=true` 和 `REDIS_URL` 启用。MiniLM 需 `--extra local` 和模型缓存。真实付费模型和 MiniLM 权重未在本次验收中调用。

## 故障修复与剩余风险

| Issue | 验收范围 |
|---|---|
| #115 | 五个管理写入端点统一先鉴权，覆盖未配置、无凭证、错误凭证及有效请求 |
| #42 | 副本集设置 `RAG_MONGO_USE_TRANSACTIONS=true` 后，修订、目录指针与发布状态在同一事务内提交，写入冲突验证回滚。默认非事务模式仅保证目录可见性及相同内容的幂等重试，可能残留不可达修订，尚无自动清理 |
| #38 | 目录冲突保留 staging 并要求基于最新目录重试。短暂存储故障最多尝试三次，失败不更新派生索引 |
| #28、#48 | 名称和完整 API ID 的短路查询保留范围。过滤损坏、越界命中及非有限分数，防止单条坏数据破坏整次查询 |
| #35、#51 | 关闭 Redis 前等待计数任务，最多等待 5 秒后取消。热力图跳转到同源查询页并预填编码后的 API ID。异常退出仍可能丢失计数 |
| #32 | 通过游标预读判断末批，空图也发出一次结束标记。并发写入时不提供时间点快照 |

另修复图构建统计对象不可写、Zvec 返回失败状态却计入成功、目录摄取入口缺失及测试模块被整组忽略等问题。锁定 Python 3.14，默认安装无需 Torch。

## v1.0 验证记录

| 命令 | 结果 |
|---|---|
| `uv sync --locked`、`uv run python -m src.cli.demo --check` | 全新虚拟环境通过 |
| `uv run pytest tests/unit --junitxml=test-results.xml` | 569 通过，28 跳过，包含 27 个需显式启用的 MongoDB 用例 |
| `RUN_MONGO_LIVE=1 RUN_REDIS_LIVE=1 uv run pytest tests -q` | 604 通过，10 跳过，0 失败 |
| `uv run pytest tests/benchmark -q` | 两组回归通过，含真实 Zvec 同名隔离 |
| `uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy .` | 通过。另对 51 个变更后端文件执行严格检查通过 |
| `node --check web/js/app.js`、`uv run python tests/manual/smoke_web.py` | 真实 Uvicorn 和 Chrome，1440 / 390 像素均通过。预先启动演示，导出相同服务密钥，按需设置 `CHROME_BIN` 和 `DEMO_PORT` |
| `go test ./...`、`go build -o /tmp/tbv1-agent .` | 在 agent-platform 生成绑定后，七个测试包和二进制构建通过 |

完整运行使用专用 MongoDB 8.0.12 单节点副本集和 Redis，连接由 `RAG_MONGO_URI`、`REDIS_URL` 指定。网关集成只替换百炼网络请求，验证 100 次命中后立即关闭仍有 100 条快照及 100 次计数。九个百炼实测需 `RUN_BAILIAN_LIVE=1` 和有效密钥，一个语料覆盖测试需 2249 份外部文档。Starlette 对 TestClient 使用 httpx 发出一条弃用警告。`web/` 为静态前端，`high-impact-ui/` 仅含说明，两者均无 npm 构建步骤。
