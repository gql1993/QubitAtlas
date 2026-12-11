# 详细设计 03｜数据库迁移与 Alembic

**上游依据：** 《系统架构设计 V0.2》第 9、10 章  
**配套文件：** [schema.sql](schema.sql)、[01-data-model.md](01-data-model.md)

## 1. 现状与目标

### 1.1 现状

当前 `platform/app` 使用：

- SQLAlchemy 2.0 声明式模型；
- SQLite `platform/data/platform.sqlite3`；
- 启动时 `Base.metadata.create_all(engine)`；
- 没有 Alembic、没有版本表、没有迁移脚本；
- 已有 22 个对象、6 条旧连接、5 条模型交付、4 张图纸、2 个候选修订等开发数据。

### 1.2 目标

1. 生产使用 PostgreSQL 15+；开发/演示保留 SQLite。
2. 所有结构变更通过 Alembic 迁移，禁止启动时 `create_all` 修改生产库。
3. 现有开发数据可备份、升级、回滚；不丢失图纸、文件摘要和测次。
4. 迁移脚本可审查、可测试、可重复执行。
5. 旧 `object_nodes`、`port_connections`、`model_deliveries` 等数据迁入新模型，保留来源说明。

## 2. 迁移原则

1. **先备份，再迁移。** 数据库、对象存储、审计日志一起备份；记录迁移前行数和文件摘要。
2. **结构变更与数据迁移分开。** 同一迁移脚本只做一件事；数据回填单独脚本。
3. **先加后删。** 新增表/列/索引先上线，回填并验证后再删除旧结构。
4. **旧表保留到验收后。** 旧表重命名为 `legacy_*`，验证通过并签认后才删除。
5. **不可逆步骤单独标记。** 删除旧表、删除旧列等操作不放在自动回滚路径中。
6. **迁移脚本不依赖 ORM 模型。** 使用 `op.create_table` / SQL，避免模型演进导致旧迁移失效。
7. **SQLite 使用 batch 模式。** `render_as_batch=True`，避免 ALTER 限制。
8. **每个迁移都有测试。** 空库、现有库、降级、重复执行、约束校验。

## 3. Alembic 配置

### 3.1 目录结构

```text
platform/
  alembic.ini
  migrations/
    env.py
    script.py.mako
    versions/
      0001_baseline_current.py
      0002_rename_legacy.py
      0003_target_schema.py
      0004_seed_reference.py
      0005_backfill_core.py
      0006_backfill_relations.py
      0007_verify_constraints.py
      0008_drop_legacy.py
  app/
    models.py
    db.py
```

### 3.2 `alembic.ini` 关键项

```ini
[alembic]
script_location = migrations
prepend_sys_path = .
sqlalchemy.url = postgresql+psycopg://platform:platform@localhost/platform

[loggers]
keys = root,sqlalchemy,alembic
```

- 生产 URL 从环境变量读取，不把口令写入仓库。
- `env.py` 支持 `PLATFORM_DATABASE_URL` 覆盖。

### 3.3 `env.py` 要点

```python
from logging.config import fileConfig
from alembic import context
from sqlalchemy import engine_from_config, pool
from app.models import Base

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

def run_migrations_offline():
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online():
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

### 3.4 模型命名约定

在 `app/models.py` 给 `MetaData` 加统一命名约定，避免 Alembic 生成随机约束名：

```python
from sqlalchemy import MetaData

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
```

### 3.5 类型映射

| 目标（PostgreSQL） | SQLAlchemy | SQLite 开发 |
|---|---|---|
| `jsonb` | `JSONB` | `JSON` |
| `timestamptz` | `DateTime(timezone=True)` | `DATETIME` |
| `char(64)` | `String(64)` | `VARCHAR(64)` |
| `double precision` | `Float` | `FLOAT` |
| `numeric(18,6)` | `Numeric(18, 6)` | `NUMERIC` |

- 不使用 PostgreSQL `ENUM`、`ARRAY`、`tsvector`，保证 SQLite 可运行。
- 状态约束用 `CHECK`；JSON 结构由 Pydantic 校验。

## 4. 迁移阶段

### 4.1 阶段总览

| 版本 | 名称 | 内容 | 可回滚 |
|---|---|---|---|
| 0001 | baseline_current | 固定当前 SQLite/现有表结构 | 是 |
| 0002 | rename_legacy | 冲突旧表重命名为 `legacy_*` | 是 |
| 0003 | target_schema | 创建目标表、外键、索引、检查约束 | 是 |
| 0004 | seed_reference | 项目、配置、系统用户、角色、工具清单 | 是 |
| 0005 | backfill_core | 对象、修订、项目/配置、文件、图纸基础 | 是 |
| 0006 | backfill_relations | 端口、连接、合同、交付、图纸修订、核验、运行、测次 | 是 |
| 0007 | verify_constraints | 完整性校验、补索引、修正数据 | 是 |
| 0008 | drop_legacy | 验收后删除 `legacy_*` | 否（需备份） |

### 4.2 0001 baseline_current

- 对于已有开发库：`alembic stamp 0001`，不执行建表。
- 对于空库：执行 0001，创建当前 `object_nodes`、`drawings` 等表，保证后续迁移路径一致。
- 0001 只复制当前模型，不引入目标结构；后续迁移负责演进。

建议在 0001 中记录：

```python
def upgrade():
    op.create_table("object_nodes", ...)
    op.create_table("port_connections", ...)
    op.create_table("model_deliveries", ...)
    op.create_table("artifacts", ...)
    op.create_table("drawings", ...)
    op.create_table("drawing_changes", ...)
    op.create_table("drawing_revisions", ...)
    op.create_table("revision_reviews", ...)
    op.create_table("simulation_runs", ...)
    op.create_table("samples", ...)
    op.create_table("measurements", ...)
    op.create_table("ports", ...)
    op.create_table("port_revisions", ...)
    op.create_table("port_reviews", ...)
    op.create_table("interface_connections", ...)
    op.create_table("internal_transfers", ...)
```

### 4.3 0002 rename_legacy

冲突表重命名，保留数据：

```python
LEGACY_TABLES = [
    "object_nodes", "port_connections", "model_deliveries",
    "artifacts", "drawings", "drawing_changes", "drawing_revisions",
    "revision_reviews", "simulation_runs", "samples", "measurements",
    "ports", "port_revisions", "port_reviews",
    "interface_connections", "internal_transfers",
]

def upgrade():
    for table in LEGACY_TABLES:
        op.rename_table(table, f"legacy_{table}")

def downgrade():
    for table in reversed(LEGACY_TABLES):
        op.rename_table(f"legacy_{table}", table)
```

全部旧表统一加 `legacy_` 前缀，0005/0006 的回填脚本只读 `legacy_*`，避免新旧表同名混淆。

### 4.4 0003 target_schema

按 `schema.sql` 的顺序创建目标表。建议拆成多个 `op.create_table` 块，便于审查：

1. 项目/配置/身份/角色；
2. 对象/定义/BOM；
3. 需求；
4. 端口/连接/传递；
5. 合同/交付边；
6. 参数字典；
7. 工具/设计交付/文件；
8. 变更/图纸/测试配方/核验；
9. 基线/发布；
10. 作业/仿真/基准；
11. 样品/测次/拟合/标定；
12. 文件引用/来源链/依赖/影响；
13. 审计/外盒。

循环外键在表创建后用 `op.create_foreign_key` 添加，`ondelete` 按需设置。

### 4.5 0004 seed_reference

插入最小参考数据：

```sql
INSERT INTO projects (id, code, name) VALUES ('PRJ-SQ01', 'SQ01', 'SQ-01 单比特样例工程');
INSERT INTO configurations (id, project_id, name, state) VALUES
  ('CFG-SQ01-DESIGN', 'PRJ-SQ01', 'SQ-01 设计态', 'design'),
  ('CFG-SQ01-MFG', 'PRJ-SQ01', 'SQ-01 制造态', 'manufacturing'),
  ('CFG-SQ01-TEST', 'PRJ-SQ01', 'SQ-01 测试态', 'test');
INSERT INTO principals (id, username, display_name, source) VALUES
  ('USR-SYSTEM', 'system', '平台迁移系统', 'local');
INSERT INTO roles (id, name) VALUES
  ('architect', '系统架构师'), ('chip_designer', '芯片设计方'),
  ('sim_engineer', '仿真工程师'), ('test_engineer', '测试工程师'),
  ('reviewer', '审核人'), ('admin', '管理员');
```

工具清单从现有全局配置读取；CAD 工具在确认许可后再注册。

### 4.6 0005 backfill_core

#### 对象

```sql
-- 1) object_nodes -> objects
INSERT INTO objects (id, project_id, parent_id, level, kind, name,
                     configuration_id, lifecycle_status)
SELECT id, 'PRJ-SQ01', parent_id, level, kind, name,
       'CFG-SQ01-DESIGN',
       CASE
         WHEN status LIKE '%草稿%' THEN 'draft'
         WHEN status LIKE '%废止%' THEN 'deprecated'
         ELSE 'active'
       END
FROM legacy_object_nodes;

-- 2) 每个对象生成一个初始修订
INSERT INTO object_revisions (id, object_id, revision_no, name, summary,
                              attributes, status, created_by, created_at)
SELECT 'OREV-' || substr(md5(id), 1, 12), id, 1, name, summary,
       json_build_object('legacy_status', status), 'current', 'USR-SYSTEM', now()
FROM legacy_object_nodes;

-- 3) 头指针
UPDATE objects o
SET current_revision_id = r.id
FROM object_revisions r
WHERE r.object_id = o.id AND r.revision_no = 1;
```

SQLite 无 `md5`/`json_build_object`；在 SQLite 分支使用 Python 循环和 `json.dumps`。迁移脚本按方言分支。

#### 文件

```sql
INSERT INTO artifacts (sha256, byte_size, media_type, created_at)
SELECT sha256, byte_size, media_type, created_at FROM legacy_artifacts
ON CONFLICT (sha256) DO NOTHING;
```

#### 图纸

```sql
INSERT INTO drawings (id, project_id, number, title, kind, object_id,
                      tool_route, status, current_revision_id, candidate_revision_id,
                      created_at)
SELECT id, 'PRJ-SQ01', number, title, kind, object_id, tool_route,
       CASE status
         WHEN 'source_unverified' THEN 'draft'
         WHEN 'candidate_review' THEN 'submitted'
         WHEN 'reviewed' THEN 'verified'
         WHEN 'released' THEN 'published'
         ELSE 'draft'
       END,
       NULL, NULL, created_at
FROM legacy_drawings;
```

图纸修订、变更、核验在 0006 处理。

### 4.7 0006 backfill_relations

#### 端口与旧连接

旧 `port_connections` 只有端口名称字符串，没有稳定端口行。迁移步骤：

1. 为每个 `from_port` / `to_port` 创建 `ports` 行（若不存在）。
2. 创建 `port_revisions` 行，状态 `current`，备注“legacy import，未核验”，并记录原始介质。
3. 创建 `connections` 行，状态 `recorded`，备注“legacy import，待工程核验”。
4. 不把旧连接标记为 `verified`，避免绕过核验闸门。

```python
for row in legacy_connections:
    from_port_id = ensure_port(row.from_object_id, row.from_port, row.medium)
    to_port_id = ensure_port(row.to_object_id, row.to_port, row.medium)
    insert_connection(
        id=f"CONN-{row.id}",
        from_revision=from_port_id.current_revision,
        to_revision=to_port_id.current_revision,
        status="recorded",
        note=f"legacy import: {row.status}",
    )
```

#### 模型交付

旧 `model_deliveries` 是文本字段。迁移为：

- 每个 `from_object_id` 创建一个 `model_contracts` + `model_contract_revisions`，`inputs`/`outputs` 为文本数组，`calibration_status='uncalibrated'`。
- 每个 `to_object_id` 同样。
- 创建 `delivery_edges`，`condition` 保存原文本，`status='recorded'`。
- 在 `attributes`/`notes` 中保留原文，等待工程师结构化。

#### 图纸修订与核验

- `legacy_drawing_revisions` → `drawing_revisions`：
  - `revision_no` 按 drawing 分组递增；
  - `created_by='USR-SYSTEM'`；
  - `status` 映射：candidate_unverified → candidate；reviewed → verified；rejected → rejected；
  - `artifact_sha` 关联 `artifacts`；
  - 创建 `artifact_links`，`owner_type='drawing_revision'`，`role='source'`。
- `legacy_drawing_changes` → `change_requests`：
  - `change_type='drawing'`，`entity_type='drawing'`，`entity_id=drawing_id`；
  - `status` 映射：awaiting_delivery → awaiting_delivery；candidate_review → candidate_review；rejected → rejected；reviewed → verified。
- `legacy_revision_reviews` → `review_records`：
  - `entity_type='drawing_revision'`，`entity_id=revision_id`；
  - `decision=accept/reject`；
  - `checks` 保留原 JSON；
  - 每个检查项写入 `check_items`（source/units/geometry/interfaces）。

#### 端口修订与核验

- `legacy_port_revisions` → `port_revisions`：补 `revision_no`、`created_by`、`status` 映射。
- `legacy_port_reviews` → `review_records`：`entity_type='port_revision'`。
- `legacy_interface_connections` → `connections`：状态 `recorded`/`stale` 保留，补 `created_by='USR-SYSTEM'`。
- `legacy_internal_transfers` → `internal_transfers`：补 `created_by`，`model_version` 为空，状态保留。

#### 仿真运行

```sql
INSERT INTO simulation_runs (id, project_id, object_id, kind, parameters, units,
                             solver, solver_version, input_sha256, status, result,
                             calibration_status, error, created_at, completed_at)
SELECT id, 'PRJ-SQ01', object_id, kind, parameters,
       '{}'::jsonb,
       COALESCE(result->>'solver', 'unknown'),
       COALESCE(result->>'solver_version', 'unknown'),
       input_sha256, status, result, 'uncalibrated', error,
       created_at, completed_at
FROM legacy_simulation_runs;
```

- 为每个运行创建 `run_input_snapshots`，`items` 保存参数，`sha256=input_sha256`。
- 标量结果写入 `run_outputs`（如 `f01_GHz`、`anharmonicity_MHz`）。
- 创建 `artifact_links`（若有日志/结果文件）。
- 现有运行没有 `job_id`，保持为空；后续新运行走作业。

#### 样品与测次

```sql
INSERT INTO samples (id, project_id, object_id, serial_number, notes, created_at)
SELECT id, 'PRJ-SQ01', object_id, serial_number, notes, created_at
FROM legacy_samples;

INSERT INTO measurement_runs (id, sample_id, object_id, kind, measured_at,
                              temperature_k, power_dbm, reference_plane,
                              raw_artifact_sha, filename, drawing_revision_id,
                              simulation_run_id, notes, status, created_by, created_at)
SELECT id, sample_id, object_id, kind, measured_at, temperature_k, power_dbm,
       reference_plane, artifact_sha, filename, drawing_revision_id,
       simulation_run_id, notes, 'recorded', 'USR-SYSTEM', created_at
FROM legacy_measurements;
```

- 创建 `artifact_links`，`owner_type='measurement_run'`，`role='raw'`。
- 关联的 `drawing_revision_id` 必须已核验；迁移后跑校验，未核验的置空并记录告警。

### 4.8 0007 verify_constraints

校验并修正：

1. 每个 `objects.parent_id` 存在，`level = parent.level + 1`。
2. 每个对象有且仅有一个 `current` 修订。
3. 每个端口最多一个 `current` 和一个 `candidate` 修订。
4. 每条 `connections` 的两端修订存在；旧连接标记 `recorded`，不强制 `verified`。
5. 每个 `drawing_revisions` 的 `artifact_sha` 存在。
6. 每个 `measurement_runs.raw_artifact_sha` 存在。
7. 每个 `measurement_runs.drawing_revision_id` 指向 `verified` 修订；否则置空并写审计事件。
8. 每个 `input_baselines` 冻结时有 `frozen_by`/`frozen_at`。
9. 补齐缺失索引；检查外键 `NOT VALID` 后 `VALIDATE CONSTRAINT`（PostgreSQL）。
10. 生成迁移报告：表行数、跳过项、告警项、需人工处理项。

### 4.9 0008 drop_legacy

**只有满足以下条件才执行：**

- 0007 报告无阻断项；
- 备份已验证；
- 业务方签认迁移结果；
- 至少一次完整 API 冒烟测试通过。

```python
LEGACY_TABLES = [
    "legacy_artifacts", "legacy_drawings", "legacy_drawing_changes",
    "legacy_drawing_revisions", "legacy_revision_reviews",
    "legacy_simulation_runs", "legacy_samples", "legacy_measurements",
    "legacy_ports", "legacy_port_revisions", "legacy_port_reviews",
    "legacy_interface_connections", "legacy_internal_transfers",
    "legacy_object_nodes", "legacy_port_connections", "legacy_model_deliveries",
]

def upgrade():
    for table in LEGACY_TABLES:
        op.drop_table(table)

def downgrade():
    raise RuntimeError("0008 不可自动回滚；请从备份恢复")
```

## 5. 旧数据映射

| 旧表 | 新表 | 规则 |
|---|---|---|
| `object_nodes` | `objects` + `object_revisions` | 生成初始修订；原状态存入 attributes |
| `port_connections` | `ports` + `port_revisions` + `connections` | 端口名转稳定端口；连接状态 `recorded`，待核验 |
| `model_deliveries` | `model_contracts` + `model_contract_revisions` + `delivery_edges` | 文本先保留，后续结构化 |
| `artifacts` | `artifacts` | 按 SHA-256 去重 |
| `drawings` | `drawings` | 状态映射；补项目 |
| `drawing_changes` | `change_requests` | `change_type='drawing'` |
| `drawing_revisions` | `drawing_revisions` + `artifact_links` | 补修订号、创建人；文件引用 |
| `revision_reviews` | `review_records` + `check_items` | 四项检查拆分 |
| `simulation_runs` | `simulation_runs` + `run_input_snapshots` + `run_outputs` | 补项目、单位、标定状态 |
| `samples` | `samples` | 补项目；校验对象层级 |
| `measurements` | `measurement_runs` + `artifact_links` | 补状态、创建人；原件关联 |
| `ports` | `ports` | 补状态、时间 |
| `port_revisions` | `port_revisions` | 补修订号、创建人 |
| `port_reviews` | `review_records` | `entity_type='port_revision'` |
| `interface_connections` | `connections` | 补创建人；状态保留 |
| `internal_transfers` | `internal_transfers` | 补创建人、模型版本 |
| 旧库无对应表 | `test_recipes` + `test_recipe_revisions` | 新表，迁移时为空；后续从现有时序图建立 |

## 6. 回滚策略

| 场景 | 操作 |
|---|---|
| 0002–0007 失败 | `alembic downgrade <上一版本>`；旧表仍在 `legacy_*`，数据可恢复 |
| 0008 前发现问题 | 停止，不执行 0008；从备份恢复或继续修复 |
| 0008 后发现问题 | 从数据库 + 对象存储联合备份恢复；不可依赖 downgrade |
| 数据迁移错误 | 优先写修正迁移，不直接改生产库 |
| 生产升级 | 维护窗口内执行；先在生产副本演练 |

备份要求：

- 数据库全量备份 + WAL 归档（PostgreSQL）；
- 对象存储快照或文件级备份；
- 审计日志单独备份；
- 记录备份时间、校验和、恢复演练结果。

## 7. 迁移测试

### 7.1 测试矩阵

| 用例 | 输入 | 期望 |
|---|---|---|
| 空库升级 | 空 PostgreSQL/SQLite | `alembic upgrade head` 成功；表/索引齐全 |
| 现有库升级 | 当前 `platform.sqlite3` 副本 | 行数一致；文件摘要可回读；无孤儿外键 |
| 重复执行 | 再次 `upgrade head` | 无操作，不报错 |
| 降级 | `downgrade 0007` | 目标表保留，旧表仍在 |
| 0008 阻断 | 存在未核验关联 | 脚本拒绝删除并输出报告 |
| 数据校验 | 迁移后 | 对象树无环；每对象一个 current；文件可下载 |
| API 冒烟 | 迁移后 | 结构、接口、图纸、仿真、测次列表可读 |

### 7.2 校验 SQL 示例

```sql
-- 每个对象必须有一个 current 修订
SELECT o.id
FROM objects o
LEFT JOIN object_revisions r
  ON r.object_id = o.id AND r.status = 'current'
WHERE r.id IS NULL;

-- 连接两端修订必须存在
SELECT c.id
FROM connections c
LEFT JOIN port_revisions fr ON fr.id = c.from_port_revision_id
LEFT JOIN port_revisions tr ON tr.id = c.to_port_revision_id
WHERE fr.id IS NULL OR tr.id IS NULL;

-- 测次原始文件必须存在
SELECT m.id
FROM measurement_runs m
LEFT JOIN artifacts a ON a.sha256 = m.raw_artifact_sha
WHERE a.sha256 IS NULL;

-- 未核验图纸不得被测次引用
SELECT m.id
FROM measurement_runs m
JOIN drawing_revisions r ON r.id = m.drawing_revision_id
WHERE r.status <> 'verified';
```

### 7.3 迁移报告

每次迁移生成：

- 迁移版本、开始/结束时间、执行人；
- 各表迁移前/后行数；
- 跳过、置空、告警记录；
- 外键/索引校验结果；
- 备份位置和校验和；
- 人工确认签字。

## 8. 运行手册

### 8.1 开发环境

```bash
# 备份
cp data/platform.sqlite3 data/platform.sqlite3.bak-$(date +%Y%m%d%H%M)

# 安装
pip install alembic

# 初始化（首次）
alembic init migrations

# 升级
alembic upgrade head

# 查看当前版本
alembic current

# 回滚一版
alembic downgrade -1
```

### 8.2 生产环境

```bash
# 1. 停止写入（维护模式）
# 2. 备份数据库、对象存储、审计
# 3. 在生产副本演练
# 4. 执行迁移
alembic upgrade head
# 5. 运行校验 SQL 和 API 冒烟
# 6. 恢复写入
# 7. 记录迁移报告
```

### 8.3 CI

- 每次合并前在空库和样例库上跑 `upgrade head`；
- 运行迁移测试和 API 契约测试；
- 检查是否存在未生成的模型变更（`alembic check`）；
- 自动生成迁移脚本必须人工审查后才可合并。

## 9. 当前实现状态（2026-12-11）

已落地八个可运行迁移，位于 `platform/migrations/versions/`：

| 版本 | 作用 | 状态 |
|---|---|---|
| `0001_target_schema` | 现有 MVP 表重命名为 `legacy_*`，创建 56 张目标表；降级恢复旧表 | 已完成 |
| `0002_backfill_legacy` | 回填对象/修订、文件、图纸/修订/变更/核验、端口/连接/传递、模型交付、运行、样品、测次、文件引用 | 已完成 |
| `0003_verify_backfill` | 校验旧行数未丢失、对象有当前修订、文件摘要存在、连接引用有效、测次不引用未核验图纸 | 已完成 |
| `0004_structure_model_deliveries` | 把旧交付文本解析为名称、单位、物理量、定义、来源和 `pending` 裁决状态的合同条目 | 已完成 |
| `0005_add_job_parameters` | 为作业表增加参数快照列，兼容已有数据库 | 已完成 |
| `0006_add_release_job_id` | 为图纸发布记录增加产出 PDF 的 CAD 作业关联 | 已完成 |
| `0007_audit_immutable` | 数据库触发器禁止更新/删除 `audit_events` | 已完成 |
| `0008_impact_override` | 影响条目增加原判定、改判人、时间与说明列 | 已完成 |

现有 `data/platform.sqlite3` 副本的升级结果：

- 目标表：22 个对象、22 个对象修订、12 个端口、12 个端口修订、6 条连接、6 个模型合同、5 条交付边、4 张图纸、2 个候选修订、2 个文件。
- 旧表：16 张 `legacy_*` 完整保留，22 个对象、6 条旧连接、5 条模型交付、4 张图纸和 2 个候选修订可回查。
- 旧端口连接和模型交付以 `recorded` 状态导入，端口合同的物理量/单位/参考面标记为 `unknown` 或 `legacy import`，必须由工程师重新核验；迁移没有伪造“已核验”。
- 旧测次若引用未核验图纸，迁移会解除关联并在备注中记录。

自动测试覆盖：空库升级、现有库保留 `legacy_*`、回填数量与状态、合同文本结构化、作业参数列、发布作业关联、审计不可变、影响改判列升降级、降级恢复、PostgreSQL DDL 编译。当前完整测试集 **102 项通过**。

**尚未实现：**

- 旧表删除迁移（暂定 `0009`）：需在 `0003`/`0004` 校验通过、生产副本演练和业务签认后单独执行；当前不自动删除 `legacy_*`。
- `0004` 只做机械结构化：名称、单位、物理量和定义已拆出，但单位释义、适用条件和不确定度仍需工程师裁决；所有条目保持 `adjudication_status = pending`。
- 生产 PostgreSQL 上的实际上升/降级演练；当前验证在 SQLite 上完成（本机无 PostgreSQL 服务）。
- 旧 `source_hint`、部分图签和端口物理释义未映射到目标字段，需在后续数据清理中补齐。

下一阶段应先在生产副本上跑 0001–0003，确认 0003 报告无阻断项，再决定是否执行旧表删除。

## 10. 开放问题

1. 生产数据库最终选 PostgreSQL 版本与高可用方案。
2. 旧 `model_deliveries` 文本是否需要在迁移时人工结构化，还是保留为待办。
3. 旧连接是否需要在迁移后立即要求工程师核验，还是保持 `recorded` 直到首次编辑。
4. 0008 删除旧表的时间点由谁签认。
5. 是否需要为迁移期间冻结写入设置专用维护页面。

---

**文档结束**
