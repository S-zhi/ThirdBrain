# 快速开始

无需外部服务的演示可运行 `uv run python -m src.cli.demo --check` 和 `uv run python -m src.cli.demo`。以下步骤用于持久化部署，详见 [v1 交付说明](V1_DELIVERY.md)。

本文帮助新用户在本地完成以下最短链路：

```text
安装依赖 → 配置环境 → 启动 MongoDB → 启动查询服务 → 查询 API 文档
```

项目使用 Zvec 保存 API 文档向量，使用 MongoDB 记录查询快照，使用阿里云
DashScope Qwen 生成查询向量。

## Make 与 Docker Compose

本地依次运行 `make setup`、`make demo-check`、`make demo`。持久化网关需先配置密钥和 MongoDB。用 `make doctor`（`uv run python -m src.cli.doctor`）离线检查配置，或用 `uv run python -m src.cli.doctor --check-connections` 探测 MongoDB 和已启用的 Redis。用 `make serve` 启动网关，存在 `.env` 时会自动加载。

Compose 以下命令任选一条，依次为独立演示、API + MongoDB 7、再启用 Redis。演示与网关默认都使用 8000 端口。

```bash
docker compose --profile demo up --build demo
docker compose up --build
REDIS_ENABLED=true docker compose --profile redis up --build
```

演示无需配置，密钥见日志。网关默认需要 `KNOWLEDGE_API_KEY` 和 `DASHSCOPE_API_KEY`。若从 `.env.example` 复制配置，请注释掉 `RAG_MONGO_URI` 和 `REDIS_URL`，让容器使用服务名 `mongo` 和 `redis`。可用 `THIRDBRAIN_PORT` 或 `THIRDBRAIN_DEMO_PORT` 更改宿主机端口。

## 1. 环境要求

- Python 3.14.x
- [uv](https://docs.astral.sh/uv/)
- MongoDB 8.x，或者可访问的 MongoDB Atlas
- 阿里云百炼 DashScope API Key

以下命令均在项目根目录执行。

## 2. 安装依赖

```bash
uv sync --locked
```

项目默认配置位于 `config.yaml`：

```yaml
embedder:
  type: bailian
  bailian:
    model: qwen3.7-text-embedding
    dimension: 2048

zvec:
  collection_path: ./data/zvec_collections
  default_collection: ascendc_api
```

不要把 API Key 写入 `config.yaml`。

## 3. 配置环境变量

复制示例配置：

```bash
cp .env.example .env
chmod 600 .env
```

编辑 `.env`，至少确认以下配置：

```ini
KNOWLEDGE_API_KEY=请替换为随机服务密钥
DASHSCOPE_API_KEY=你的百炼APIKey
RAG_MONGO_URI=mongodb://127.0.0.1:27017
RAG_MONGO_DATABASE=rag_cold_api
RAG_MONGO_QUERY_RECORD_COLLECTION=agent_query_records
RAG_MONGO_INIT_MODE=auto
```

`.env` 已被 Git 忽略，不要提交密钥。执行摄取脚本或启动查询服务前，将 `.env`
载入当前终端：

```bash
set -a
source .env
set +a
```

直接运行摄取脚本或下方的 uvicorn 命令时，DashScope 需要从进程环境读取 `DASHSCOPE_API_KEY`。使用 `make serve` 时可跳过手动加载。

## 4. 启动 MongoDB

本地开发可以使用 Docker：

```bash
docker run -d \
  --name rag-mongodb \
  -p 127.0.0.1:27017:27017 \
  -v rag-mongodb-data:/data/db \
  mongo:8.0
```

如果容器已经创建，只需重新启动：

```bash
docker start rag-mongodb
```

更完整的 MongoDB 配置参见 [mongodb.md](mongodb.md)。

## 5. 确认 Zvec 集合

默认集合路径为 `./data/zvec_collections/ascendc_api`。仓库不含已生成的索引。首次运行请先按第 8 节将 `examples/demo.yaml` 写入默认集合，再启动服务。

查询服务运行期间，不要同时在 Zvec Studio 中打开同一个集合。Studio 会持有
`LOCK`，导致服务进程无法打开集合。不要手动删除 `LOCK` 文件，应先在 Studio
关闭集合或停止 Studio。

## 6. 启动查询服务

确保当前终端已经执行过第 3 步的 `source .env`，然后运行：

```bash
uv run uvicorn src.main:app --reload
```

启动成功后可访问：

- API：<http://127.0.0.1:8000>
- Swagger UI：<http://127.0.0.1:8000/docs>
- OpenAPI JSON：<http://127.0.0.1:8000/openapi.json>

服务启动时会连接 MongoDB，并根据 `RAG_MONGO_INIT_MODE=auto` 创建缺失的
Collection 和索引。MongoDB 不可用时，`/health` 显示 degraded，相关路由返回 503。

## 7. 查询一个 API

### 按名称精确查询

下面的请求从 Zvec 查询 `CreateTensor`：

```bash
curl -sS -X POST 'http://127.0.0.1:8000/api/v1/agent/query/once' \
  -H "X-API-Key: $KNOWLEDGE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "CreateTensor",
    "query_type": "name",
    "top_k": 5,
    "filters": {
      "namespace": "org.example.tensor.v1",
      "version": "v1",
      "language": "cpp"
    }
  }'
```

成功响应中的 `documents` 包含 API ID、签名、参数、返回值、示例、产品支持和
完整 Markdown 原文。名称查询的 `score` 为 `null`。

### 按自然语言查询

```bash
curl -sS -X POST 'http://127.0.0.1:8000/api/v1/agent/query/once' \
  -H "X-API-Key: $KNOWLEDGE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "根据非空描述符创建张量",
    "query_type": "semantic",
    "top_k": 5,
    "filters": {
      "namespace": "org.example.tensor.v1",
      "version": "v1",
      "language": "cpp"
    }
  }'
```

`namespace` 和 `version` 是必填过滤条件，用于防止不同产品或版本的相似 API
互相污染。语义查询需要调用 DashScope，并可能产生 API 用量。

## 8. 摄取新的 YAML

建议先 dry-run 检查转换结果：

```bash
uv run python -m src.script.ingest \
  examples/demo.yaml \
  --dry-run
```

确认后正式写入默认集合：

```bash
uv run python -m src.script.ingest \
  examples/demo.yaml \
  --collection ascendc_api
```

摄取会调用 DashScope 分别生成 dense 和 sparse 向量。运行结果记录保存在：

```text
data/ingest_records/
```

同一批次出现重复 `chunk_id` 时，标准摄取脚本会跳过冲突项并在运行记录中报告，
不会无提示地用最后一条覆盖前面的内容。

## 9. 使用 Zvec Studio 查看集合

如果当前虚拟环境还没有 Zvec Studio：

```bash
uv pip install zvec-studio
```

启动 Studio：

```bash
.venv/bin/zvec-studio --host 127.0.0.1 --port 7860
```

浏览器访问 <http://127.0.0.1:7860>，然后打开第 5 节中的生产集合路径。

停止 Studio 时，在启动终端按 `Ctrl+C`。准备运行摄取或查询服务前，先在 Studio
中关闭集合，避免 Zvec 文件锁冲突。

## 10. 常见问题

### 提示缺少 `DASHSCOPE_API_KEY`

确认 `.env` 中已经配置 Key，并在当前终端重新执行：

```bash
set -a
source .env
set +a
```

### 提示 `Can't lock collection`

另一个进程正在使用集合。关闭 Zvec Studio 中的集合、停止 Studio，或者停止其他
查询/摄取进程。不要直接删除 `LOCK`。

### Studio 报 sparse `dimension=0` 校验错误

Zvec 使用 `dimension=0` 表示动态 sparse vector。请选择支持该 Schema 的 Studio 版本。

### 查询接口返回 HTTP 503

依次检查：

1. 服务端是否设置了 `KNOWLEDGE_API_KEY`，MongoDB 是否可连接。
2. `DASHSCOPE_API_KEY` 是否已加载到服务进程。
3. Zvec Studio 是否占用了生产集合锁。
4. 请求中的 `namespace` 和 `version` 是否与文档一致。
