# om_lineage — SQL 血缘同步工具

解析 Hive SQL 文件，提取表级和列级血缘关系，同步到 OpenMetadata。

```
扫描 .sql 文件 → LineageParser 解析 → 构建快照 → 对比差异 → 推送到 OpenMetadata
```

---

## 项目结构

```
om_lineage/
├── sync_lineage.py       # CLI 入口（--dry-run / --apply）
├── config.py             # 环境变量配置 (Settings)
├── models.py             # 领域模型 (ParseResult, Edge, Snapshot, Diff)
├── parser.py             # SQL 解析器（OM LineageParser + CTE 列级回退）
├── snapshot_store.py     # 快照持久化（原子写入）
├── diff.py               # 差异对比（add / update / delete / unchanged）
├── om_client.py          # OpenMetadata 客户端（表校验、血缘增删）
└── tests/
    └── test_diff.py      # 对账逻辑单元测试
```

---

## 快速开始

### 环境

使用 `data_quality` conda 环境（`D:\dev_tool\Miniconda3\envs\data_quality`），
包含 `openmetadata-ingestion` 和 `collate-sqlfluff`。

### 试运行（无副作用，始终从这里开始）

```powershell
python -m om_lineage.sync_lineage --sql-dir hqls --dry-run
```

### 应用变更（仅新增和更新，保留待删除项）

```powershell
python -m om_lineage.sync_lineage --sql-dir hqls --apply --no-delete
```

### 完整应用（允许删除）

```powershell
python -m om_lineage.sync_lineage --sql-dir hqls --apply --allow-delete
```

### 运行测试

```powershell
python -m unittest discover -s om_lineage/tests -v
```

---

## 架构

流水线在 `sync_lineage.py:main()` 中执行：

### 1. 解析 (`parser.py`)

每个 `.sql` 文件通过 OpenMetadata 的 `LineageParser`（Hive 方言）独立解析，
提取源表、目标表、列级血缘。解析前会先移除 `SET` 语句行。

**列级血缘三层策略：**

| 策略 | 适用场景 | 示例 |
|---|---|---|
| OM LineageParser | CTAS、简单 INSERT SELECT | test_dwd_client.sql (2 edges) |
| CTE 递归追溯 | 复杂 WITH...INSERT SELECT | dw_fact_margin_asset_detail_sday.sql (13 edges) |
| 仅表级 | CTE 中函数/表达式列（无法追溯） | yx_decrypty(u.user_name) |

CTE 追溯原理：解析每个 CTE 的 `SELECT alias.column` 引用和 `FROM/JOIN`
别名映射，从最终 SELECT 递归追溯到原始物理表。

### 2. 快照 (`snapshot_store.py`)

将所有 `ParseResult` 聚合为一个 `Snapshot`：血缘边按
`source_fqn -> target_fqn` 作为键进行合并，将声明相同表对的所有文件的
列、所属者和 SQL 合并在一起。边的内容是确定性的（所属者/列经排序和去重）。

### 3. 差异对比 (`diff.py`)

上一次成功快照与当前快照对比，生成四个分组：
- `add` — 新增的边
- `update` — 列、所属者或 SQL 发生变化的边
- `delete` — 已移除的边
- `unchanged` — 未变更的边

### 4. 安全检查 (`sync_lineage.py`)

以下情况将阻止应用：
- 任意 SQL 文件解析失败
- 删除比例超过 `LINEAGE_MAX_DELETE_RATIO`（默认 0.25）
- 存在待删除项但未指定 `--allow-delete` 或 `--no-delete`

### 5. 应用 (`om_client.py`)

先校验 OpenMetadata 中存在所有引用的表，然后通过 OM SDK 的
`add_lineage` API 创建/更新边，并移除已删除的边。

使用 `--no-delete` 时，旧边会被合并回已提交的快照中，以便继续追踪待处理的工作。

**原子写入**：快照和报告先写入 `.tmp` 文件，再通过 `os.replace()`
原子性地替换目标文件。

---

## 核心领域模型

| 模型 | 说明 |
|---|---|
| `ColumnEdge` | 不可变的 `(source_column, target_column)` 对 |
| `Edge` | 有向血缘边：`source_fqn -> target_fqn`，携带列映射、所属者和 SQL |
| `ParseResult` | 单个 SQL 文件的解析结果 |
| `Snapshot` | 完整的期望状态：文件路径 -> 解析结果，边键 -> 边对象 |
| `Diff` | 对账结果：add / update / delete / unchanged 四个边列表 |

---

## 配置

所有配置均来自环境变量（参见 `config.py`）：

| 变量 | 说明 | 默认值 |
|---|---|---|
| `OM_HOST` | OpenMetadata API 地址 | `http://10.60.6.27:8585/api` |
| `OM_JWT_TOKEN` | 认证 JWT（apply 时必需） | — |
| `OM_SERVICE_NAME` | 服务名称 | `hive-test` |
| `OM_DATABASE_NAME` | 数据库名称 | `default` |
| `LINEAGE_MAX_DELETE_RATIO` | 删除比例安全上限 | `0.25` |
| `LINEAGE_ALLOW_DELETE` | 允许删除 | `false` |

---

## 依赖

- `openmetadata-ingestion` >= 1.12 — LineageParser（Hive 方言）、OM SDK
- `collate-sqlfluff` — SQL 解析引擎
