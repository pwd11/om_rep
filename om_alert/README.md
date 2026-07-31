# om_alert — 智能数据预警平台

基于 OpenMetadata 的数据质量监控，自动检测数据异常、追溯血缘影响，并通过大模型生成修复建议。

```
数据质量异常检测 → 告警触发 → 血缘影响分析 → LLM 分析建议 → 生成结构化报告
```

---

## 项目结构

```
om_alert/
├── main.py              # CLI 入口
├── config.py            # 环境变量配置 (Settings)
├── models.py            # 领域模型 (Alert, TestResult, LineageGraph 等)
├── om_client.py         # OpenMetadata 客户端 (血缘、测试结果、表元数据)
├── alert_checker.py     # 轮询检测器 (遍历表 → 查测试结果 → 构建 Alert)
├── pipeline.py          # 核心管道 (严重性 → 血缘 → LLM → 报告)
├── lineage_impact.py    # 血缘影响分析 (上下游表、列级影响、BI 报表)
├── llm_analyzer.py      # 大模型分析器 (LangChain / httpx / fallback 三级降级)
├── webhook_server.py    # Flask Webhook 服务 (接收 OM 推送)
├── test_manager.py      # 测试用例管理器 (MCP 批量创建)
├── reporter.py          # 报告生成 (JSON + Markdown, 原子写入)
├── monitor_config.json  # 监控配置 (声明哪些表、哪些测试规则)
├── templates/
│   └── alert_report.md  # Jinja2 报告模板
├── reports/             # 生成的报告
├── state/               # 状态持久化
├── deploy/              # 部署配置 (Nginx + ngrok)
│   ├── nginx.conf
│   ├── docker-compose.nginx.yml
│   └── start_proxy.ps1
├── sql/                 # 验证用 SQL
│   └── create_ods_trade.sql
└── tests/
    └── test_alert_agent.py
```

---

## 安装

```bash
# 需要 OpenMetadata Python SDK (已在 data_quality 虚拟环境)
conda activate data_quality
pip install openmetadata-ingestion

# 可选依赖
pip install langchain-openai   # LLM 策略 1（推荐，支持结构化输出）
pip install flask jinja2      # Webhook 模式 + Markdown 模板
pip install httpx             # LLM 策略 2（已内置）
```

---

## 配置

所有配置通过**环境变量**设置：

### OpenMetadata 连接（必需）

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `OM_HOST` | `http://10.60.6.27:8585/api` | OM API 地址 |
| `OM_JWT_TOKEN` | (空) | OM JWT 认证 token |
| `OM_SERVICE_NAME` | `hive-test` | OM 中注册的服务名 |
| `OM_DATABASE_NAME` | `default` | OM 中注册的数据库名 |

### LLM 配置（可选，不配则用规则 fallback）

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `LLM_BASE_URL` | (空) | LLM API 地址，兼容 OpenAI 格式 |
| `LLM_API_KEY` | (空) | API Key |
| `LLM_MODEL` | (空) | 模型名，如 `gpt-4`、`deepseek-chat` |
| `LLM_TEMPERATURE` | `0.0` | 温度参数，结构化输出建议 0 |

### Webhook / 告警 / 目录

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WEBHOOK_HOST` | `0.0.0.0` | Webhook 监听地址 |
| `WEBHOOK_PORT` | `8080` | Webhook 监听端口 |
| `MAX_LINEAGE_DEPTH` | `3` | 血缘追溯最大深度 |
| `MONITOR_CONFIG_PATH` | `monitor_config.json` | 监控配置文件路径 |
| `REPORT_DIR` | `reports` | 报告输出目录 |
| `STATE_DIR` | `state` | 状态持久化目录 |

---

## 使用方法

### 1. Poll 模式 — 轮询检查（默认）

定期检查 `monitor_config.json` 中配置的所有表的测试结果：

```bash
# 干跑模式（默认）— 只检测和血缘分析，不调用 LLM
python -m om_alert.main --mode poll --dry-run

# 正式执行 — 启用 LLM 分析并生成完整报告
python -m om_alert.main --mode poll --apply

# 指定监控配置文件
python -m om_alert.main --mode poll --apply --monitor-config my_config.json
```

### 2. Webhook 模式 — HTTP 服务

启动 Flask 服务接收 OpenMetadata 的 webhook 推送：

```bash
# 干跑模式
python -m om_alert.main --mode webhook --dry-run

# 正式执行
python -m om_alert.main --mode webhook --apply
```

服务默认监听 `0.0.0.0:8080`，提供两个端点：

| 端点 | 方法 | 说明 |
|---|---|---|
| `/webhook` | POST | 接收 OM 告警推送 |
| `/health` | GET | 健康检查 |

#### Webhook 公网代理（ngrok 快速测试）

本地开发机无公网 IP 时，用 ngrok 暴露 webhook 端点给 OM：

```powershell
# 1. 启动 Flask
python -m om_alert.main --mode webhook --apply

# 2. 另开终端，安装并启动 ngrok
winget install ngrok.ngrok
ngrok config add-authtoken <你的token>   # 从 https://dashboard.ngrok.com 获取
ngrok http 8080

# 3. 拿到公网 URL 后，在 OM UI → Settings → Webhook 中配置:
#    https://xxxx.ngrok-free.app/webhook
#    事件类型选 testCaseStatusUpdated
```

也可以用 Docker Nginx 方案（见 `deploy/` 目录）。

### 3. 测试用例初始化

将 `monitor_config.json` 中的测试规则批量创建到 OpenMetadata：

```bash
# 干跑 — 仅展示将要创建的测试规格
python -m om_alert.main --setup-tests --dry-run

# 正式创建（需 MCP 环境或 OM UI 手动操作）
python -m om_alert.main --setup-tests --apply
```

---

## 监控配置文件 (`monitor_config.json`)

```json
{
  "_description": "声明需要监控的表及其测试规格",
  "tables": [
    {
      "fqn": "hive-test.default.default.test_ods_trade",
      "display_name": "交易源表 (ODS)",
      "tests": [
        {
          "type": "tableRowCountToBeBetween",
          "entity_type": "TABLE",
          "params": { "minValue": 1, "maxValue": 10000000 },
          "description": "行数在合理范围内"
        },
        {
          "type": "columnValuesMissingCount",
          "entity_type": "COLUMN",
          "column": "client_id",
          "params": { "missingCountValue": 0 },
          "description": "client_id 不为空"
        },
        {
          "type": "columnValuesToBeBetween",
          "entity_type": "COLUMN",
          "column": "amount",
          "params": { "minValue": 0 },
          "description": "成交金额不为负数"
        }
      ]
    }
  ]
}
```

### 字段说明

| 字段 | 说明 |
|---|---|
| `fqn` | 表在 OM 中的全限定名 `{service}.{database}.{schema}.{table}` |
| `display_name` | 中文描述，用于报告展示 |
| `tests[].type` | 测试定义名，如 `tableRowCountToBeBetween`、`columnValuesMissingCount`、`columnValuesToBeBetween` |
| `tests[].entity_type` | `TABLE` 或 `COLUMN` |
| `tests[].column` | 列名（仅 `COLUMN` 类型需要） |
| `tests[].params` | 测试参数，key 需匹配 OM 测试定义的参数名 |

---

## 告警严重性判定

| 测试类型 | 严重级别 |
|---|---|
| 行数异常 (`tableRowCount*`) | 🔴 Critical |
| 空值异常 (`columnValuesMissing*`) | 🟠 High |
| 值范围异常 (`columnValuesToBeBetween`) | 🟡 Medium |
| 3 个及以上测试同时失败 | ⬆️ 自动升级一级 |

---

## LLM 调用策略（三级降级）

| 策略 | 条件 | 说明 |
|---|---|---|
| 1. LangChain | 已安装 `langchain-openai` | 推荐，支持 `with_structured_output` |
| 2. httpx 直连 | LangChain 不可用 | 直接调 OpenAI 兼容 API |
| 3. Rules Fallback | 以上均失败或未配置 LLM | 零依赖，基于规则模板生成基础建议 |

---

## 输出

每次分析在 `reports/` 目录下生成两个文件：

- `alert_<batch_id>.json` — 结构化报告（机器可读）
- `alert_<batch_id>.md` — Markdown 报告（人类可读，含告警摘要、失败详情、血缘分析、LLM 建议）

---

## 处理流程详解

```
1. 告警触发
   ├── Poll 模式: alert_checker.py 遍历监控表 → om_client.get_test_results()
   └── Webhook 模式: OM 推送 → webhook_server._parse_webhook_payload()

2. 严重性评估
   └── pipeline.py: 根据失败测试类型 + 数量判定 critical/high/medium/low

3. 血缘影响分析 (lineage_impact.py)
   ├── 查询双向血缘 (上游依赖 + 下游影响)
   ├── 识别列级影响映射
   └── 匹配已知 BI 报表

4. LLM 分析 (llm_analyzer.py)
   ├── 构建 prompt (告警信息 + 表结构 + 血缘关系)
   ├── 调用 LLM 获取结构化建议
   └── 不可用时 fallback 为规则建议

5. 报告生成 (reporter.py)
   ├── JSON: 结构化完整数据
   └── Markdown: Jinja2 模板渲染 (含 emoji 严重性标识)
```

---

## 环境要求

- Python 3.10+
- OpenMetadata Python SDK (`openmetadata-ingestion`)
- 可访问的 OpenMetadata 实例
- （可选）兼容 OpenAI API 格式的 LLM 服务

---

## 测试

```bash
python -m pytest tests/ -v
```
