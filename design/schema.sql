-- ============================================================================
-- QubitAtlas · 超导量子工程设计与仿真平台
-- 详细设计｜PostgreSQL 目标 DDL（V0.1）
--
-- 用途：
--   评审用目标结构。生产环境请通过 Alembic 迁移应用，不要直接执行本文件。
--
-- 约定：
--   * 主键统一为 varchar(80) 的 id；SHA-256 为 char(64)。
--   * 时间统一 timestamptz；物理量 double precision；扩展结构 jsonb。
--   * 修订表只插入，不更新内容；头指针在 owner 表。
--   * 先建表、后补循环外键、再建索引。
-- ============================================================================

-- ---------------------------------------------------------------------------
-- 1. 身份、项目与配置
-- ---------------------------------------------------------------------------

CREATE TABLE projects (
    id              varchar(80) PRIMARY KEY,
    code            varchar(40) NOT NULL UNIQUE,
    name            varchar(200) NOT NULL,
    status          varchar(40) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'archived')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE configurations (
    id              varchar(80) PRIMARY KEY,
    project_id      varchar(80) NOT NULL REFERENCES projects(id),
    name            varchar(120) NOT NULL,
    state           varchar(20) NOT NULL
                    CHECK (state IN ('design', 'manufacturing', 'test')),
    status          varchar(40) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'frozen', 'archived')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, name, state)
);

CREATE TABLE principals (
    id              varchar(80) PRIMARY KEY,
    username        varchar(120) NOT NULL UNIQUE,
    display_name    varchar(200) NOT NULL,
    email           varchar(200),
    source          varchar(40) NOT NULL DEFAULT 'local'
                    CHECK (source IN ('local', 'ldap', 'sso')),
    status          varchar(40) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'disabled')),
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE roles (
    id              varchar(40) PRIMARY KEY,
    name            varchar(120) NOT NULL,
    description     text,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE role_assignments (
    id              varchar(80) PRIMARY KEY,
    principal_id    varchar(80) NOT NULL REFERENCES principals(id),
    role_id         varchar(40) NOT NULL REFERENCES roles(id),
    project_id      varchar(80) REFERENCES projects(id),
    scope           varchar(40) NOT NULL DEFAULT 'project'
                    CHECK (scope IN ('global', 'project')),
    granted_by      varchar(80) NOT NULL REFERENCES principals(id),
    granted_at      timestamptz NOT NULL DEFAULT now(),
    revoked_at      timestamptz,
    CHECK ((scope = 'global' AND project_id IS NULL)
        OR (scope = 'project' AND project_id IS NOT NULL))
);

CREATE UNIQUE INDEX uq_role_assignment_active
    ON role_assignments (principal_id, role_id, COALESCE(project_id, ''))
    WHERE revoked_at IS NULL;

-- ---------------------------------------------------------------------------
-- 2. 工程结构
-- ---------------------------------------------------------------------------

CREATE TABLE object_definitions (
    id              varchar(80) PRIMARY KEY,
    project_id      varchar(80) NOT NULL REFERENCES projects(id),
    name            varchar(200) NOT NULL,
    kind            varchar(80) NOT NULL,
    attributes      jsonb NOT NULL DEFAULT '{}'::jsonb,
    status          varchar(40) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'deprecated')),
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE objects (
    id                  varchar(80) PRIMARY KEY,
    project_id          varchar(80) NOT NULL REFERENCES projects(id),
    parent_id           varchar(80) REFERENCES objects(id),
    level               smallint NOT NULL CHECK (level BETWEEN 0 AND 5),
    kind                varchar(80) NOT NULL,
    name                varchar(200) NOT NULL,
    definition_id       varchar(80) REFERENCES object_definitions(id),
    configuration_id    varchar(80) NOT NULL REFERENCES configurations(id),
    lifecycle_status    varchar(40) NOT NULL DEFAULT 'draft'
                        CHECK (lifecycle_status IN ('draft', 'active', 'frozen', 'deprecated')),
    current_revision_id varchar(80),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CHECK (parent_id IS NULL OR parent_id <> id)
);

CREATE TABLE object_revisions (
    id                    varchar(80) PRIMARY KEY,
    object_id             varchar(80) NOT NULL REFERENCES objects(id),
    parent_revision_id    varchar(80) REFERENCES object_revisions(id),
    revision_no           integer NOT NULL CHECK (revision_no > 0),
    name                  varchar(200) NOT NULL,
    summary               text,
    attributes            jsonb NOT NULL DEFAULT '{}'::jsonb,
    status                varchar(40) NOT NULL DEFAULT 'candidate'
                          CHECK (status IN ('candidate', 'current', 'superseded', 'rejected')),
    effective_condition   jsonb,
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    reviewed_by           varchar(80) REFERENCES principals(id),
    reviewed_at           timestamptz,
    UNIQUE (object_id, revision_no)
);

ALTER TABLE objects
    ADD CONSTRAINT fk_objects_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES object_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE bom_items (
    id                  varchar(80) PRIMARY KEY,
    configuration_id    varchar(80) NOT NULL REFERENCES configurations(id),
    parent_object_id    varchar(80) NOT NULL REFERENCES objects(id),
    child_object_id     varchar(80) NOT NULL REFERENCES objects(id),
    quantity            numeric(18, 6) NOT NULL CHECK (quantity >= 0),
    unit                varchar(40) NOT NULL,
    serial_number       varchar(120),
    status              varchar(40) NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active', 'replaced', 'retired')),
    created_at          timestamptz NOT NULL DEFAULT now(),
    CHECK (parent_object_id <> child_object_id)
);

-- ---------------------------------------------------------------------------
-- 3. 需求
-- ---------------------------------------------------------------------------

CREATE TABLE requirements (
    id                  varchar(80) PRIMARY KEY,
    project_id          varchar(80) NOT NULL REFERENCES projects(id),
    owner_object_id     varchar(80) REFERENCES objects(id),
    title               varchar(200) NOT NULL,
    source_ref          text,
    status              varchar(40) NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'active', 'retired')),
    current_revision_id varchar(80),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE requirement_revisions (
    id                    varchar(80) PRIMARY KEY,
    requirement_id        varchar(80) NOT NULL REFERENCES requirements(id),
    parent_revision_id    varchar(80) REFERENCES requirement_revisions(id),
    revision_no           integer NOT NULL CHECK (revision_no > 0),
    target_value          double precision,
    target_min            double precision,
    target_max            double precision,
    unit                  varchar(40) NOT NULL,
    condition             jsonb,
    acceptance_rule       text,
    source_page           varchar(120),
    status                varchar(40) NOT NULL DEFAULT 'candidate'
                          CHECK (status IN ('candidate', 'current', 'superseded', 'rejected')),
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    reviewed_by           varchar(80) REFERENCES principals(id),
    reviewed_at           timestamptz,
    UNIQUE (requirement_id, revision_no),
    CHECK (target_min IS NULL OR target_max IS NULL OR target_min <= target_max),
    CHECK (target_value IS NOT NULL OR target_min IS NOT NULL OR target_max IS NOT NULL)
);

ALTER TABLE requirements
    ADD CONSTRAINT fk_requirements_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES requirement_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE requirement_allocations (
    id                        varchar(80) PRIMARY KEY,
    requirement_revision_id   varchar(80) NOT NULL REFERENCES requirement_revisions(id),
    object_id                 varchar(80) NOT NULL REFERENCES objects(id),
    allocation_type           varchar(40) NOT NULL
                              CHECK (allocation_type IN ('target', 'derived', 'verification')),
    condition                 jsonb,
    status                    varchar(40) NOT NULL DEFAULT 'active'
                              CHECK (status IN ('active', 'retired')),
    created_at                timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 4. 端口、连接与内部传递
-- ---------------------------------------------------------------------------

CREATE TABLE ports (
    id                    varchar(80) PRIMARY KEY,
    object_id             varchar(80) NOT NULL REFERENCES objects(id),
    name                  varchar(120) NOT NULL,
    current_revision_id   varchar(80),
    candidate_revision_id varchar(80),
    status                varchar(40) NOT NULL DEFAULT 'active'
                          CHECK (status IN ('active', 'retired')),
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (object_id, name)
);

CREATE TABLE port_revisions (
    id                    varchar(80) PRIMARY KEY,
    port_id               varchar(80) NOT NULL REFERENCES ports(id),
    parent_revision_id    varchar(80) REFERENCES port_revisions(id),
    revision_no           integer NOT NULL CHECK (revision_no > 0),
    direction             varchar(20) NOT NULL
                          CHECK (direction IN ('input', 'output', 'bidirectional')),
    medium                varchar(80) NOT NULL,
    quantity              varchar(80) NOT NULL,
    unit                  varchar(40) NOT NULL,
    reference_plane       varchar(200) NOT NULL,
    temperature_min_k     double precision,
    temperature_max_k     double precision,
    power_min_dbm         double precision,
    power_max_dbm         double precision,
    impedance_ohm         double precision,
    frequency_min_hz      double precision,
    frequency_max_hz      double precision,
    notes                 text,
    status                varchar(40) NOT NULL DEFAULT 'candidate'
                          CHECK (status IN ('candidate', 'current', 'superseded', 'rejected')),
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    reviewed_by           varchar(80) REFERENCES principals(id),
    reviewed_at           timestamptz,
    UNIQUE (port_id, revision_no),
    CHECK (temperature_min_k IS NULL OR temperature_min_k >= 0),
    CHECK (temperature_max_k IS NULL OR temperature_max_k >= 0),
    CHECK (temperature_min_k IS NULL OR temperature_max_k IS NULL
        OR temperature_min_k <= temperature_max_k),
    CHECK (power_min_dbm IS NULL OR power_max_dbm IS NULL
        OR power_min_dbm <= power_max_dbm),
    CHECK (frequency_min_hz IS NULL OR frequency_min_hz >= 0),
    CHECK (frequency_max_hz IS NULL OR frequency_max_hz >= 0),
    CHECK (frequency_min_hz IS NULL OR frequency_max_hz IS NULL
        OR frequency_min_hz <= frequency_max_hz),
    CHECK (impedance_ohm IS NULL OR impedance_ohm > 0)
);

ALTER TABLE ports
    ADD CONSTRAINT fk_ports_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES port_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ports
    ADD CONSTRAINT fk_ports_candidate_revision
    FOREIGN KEY (candidate_revision_id) REFERENCES port_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE connections (
    id                      varchar(80) PRIMARY KEY,
    from_port_revision_id   varchar(80) NOT NULL REFERENCES port_revisions(id),
    to_port_revision_id     varchar(80) NOT NULL REFERENCES port_revisions(id),
    status                  varchar(40) NOT NULL DEFAULT 'recorded'
                            CHECK (status IN ('recorded', 'verified', 'stale', 'rejected')),
    note                    text,
    created_by              varchar(80) NOT NULL REFERENCES principals(id),
    created_at              timestamptz NOT NULL DEFAULT now(),
    verified_by             varchar(80) REFERENCES principals(id),
    verified_at             timestamptz,
    CHECK (from_port_revision_id <> to_port_revision_id)
);

CREATE TABLE internal_transfers (
    id                      varchar(80) PRIMARY KEY,
    from_port_revision_id   varchar(80) NOT NULL REFERENCES port_revisions(id),
    to_port_revision_id     varchar(80) NOT NULL REFERENCES port_revisions(id),
    model_kind              varchar(40) NOT NULL
                            CHECK (model_kind IN ('attenuation_db', 'gain_db', 'delay_ns', 'mapping')),
    value                   double precision,
    uncertainty             double precision,
    model_version           varchar(80),
    status                  varchar(40) NOT NULL DEFAULT 'recorded'
                            CHECK (status IN ('recorded', 'verified', 'stale', 'rejected')),
    note                    text,
    created_by              varchar(80) NOT NULL REFERENCES principals(id),
    created_at              timestamptz NOT NULL DEFAULT now(),
    verified_by             varchar(80) REFERENCES principals(id),
    verified_at             timestamptz,
    CHECK (from_port_revision_id <> to_port_revision_id),
    CHECK (uncertainty IS NULL OR uncertainty >= 0),
    CHECK (model_kind = 'mapping' OR value IS NOT NULL)
);

-- ---------------------------------------------------------------------------
-- 5. 模型合同与交付边
-- ---------------------------------------------------------------------------

CREATE TABLE model_contracts (
    id                    varchar(80) PRIMARY KEY,
    owner_object_id       varchar(80) NOT NULL REFERENCES objects(id),
    name                  varchar(200) NOT NULL,
    current_revision_id   varchar(80),
    candidate_revision_id varchar(80),
    status                varchar(40) NOT NULL DEFAULT 'active'
                          CHECK (status IN ('active', 'retired')),
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE model_contract_revisions (
    id                    varchar(80) PRIMARY KEY,
    contract_id           varchar(80) NOT NULL REFERENCES model_contracts(id),
    parent_revision_id    varchar(80) REFERENCES model_contract_revisions(id),
    revision_no           integer NOT NULL CHECK (revision_no > 0),
    inputs                jsonb NOT NULL DEFAULT '[]'::jsonb,
    outputs               jsonb NOT NULL DEFAULT '[]'::jsonb,
    conditions            jsonb,
    uncertainty           jsonb,
    solver_method         varchar(120),
    calibration_status    varchar(40) NOT NULL DEFAULT 'uncalibrated'
                          CHECK (calibration_status IN ('uncalibrated', 'partial', 'calibrated')),
    status                varchar(40) NOT NULL DEFAULT 'candidate'
                          CHECK (status IN ('candidate', 'current', 'superseded', 'rejected')),
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    reviewed_by           varchar(80) REFERENCES principals(id),
    reviewed_at           timestamptz,
    UNIQUE (contract_id, revision_no)
);

ALTER TABLE model_contracts
    ADD CONSTRAINT fk_contracts_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES model_contract_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE model_contracts
    ADD CONSTRAINT fk_contracts_candidate_revision
    FOREIGN KEY (candidate_revision_id) REFERENCES model_contract_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE delivery_edges (
    id                        varchar(80) PRIMARY KEY,
    from_contract_revision_id varchar(80) NOT NULL REFERENCES model_contract_revisions(id),
    to_contract_revision_id   varchar(80) NOT NULL REFERENCES model_contract_revisions(id),
    condition                 jsonb,
    status                    varchar(40) NOT NULL DEFAULT 'recorded'
                              CHECK (status IN ('recorded', 'verified', 'stale', 'rejected')),
    created_by                varchar(80) NOT NULL REFERENCES principals(id),
    created_at                timestamptz NOT NULL DEFAULT now(),
    verified_by               varchar(80) REFERENCES principals(id),
    verified_at               timestamptz,
    CHECK (from_contract_revision_id <> to_contract_revision_id)
);

-- ---------------------------------------------------------------------------
-- 6. 参数字典
-- ---------------------------------------------------------------------------

CREATE TABLE parameter_dictionary (
    id                    varchar(80) PRIMARY KEY,
    project_id            varchar(80) NOT NULL REFERENCES projects(id),
    symbol                varchar(80) NOT NULL,
    canonical_name        varchar(120) NOT NULL,
    dimension             varchar(40) NOT NULL,
    canonical_unit        varchar(40) NOT NULL,
    definition            text,
    source_ref            text,
    applicable_condition  jsonb,
    adjudication_status   varchar(40) NOT NULL DEFAULT 'pending'
                          CHECK (adjudication_status IN ('pending', 'confirmed', 'conflict', 'retired')),
    adjudicated_by        varchar(80) REFERENCES principals(id),
    adjudicated_at        timestamptz,
    supersedes_id         varchar(80) REFERENCES parameter_dictionary(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, symbol, canonical_name)
);

CREATE TABLE parameter_values (
    id                varchar(80) PRIMARY KEY,
    parameter_id      varchar(80) NOT NULL REFERENCES parameter_dictionary(id),
    entity_type       varchar(60) NOT NULL,
    entity_id         varchar(80) NOT NULL,
    revision_id       varchar(80),
    original_value    text,
    original_unit     varchar(40),
    canonical_value   double precision,
    canonical_unit    varchar(40),
    condition         jsonb,
    source_ref        text,
    status            varchar(40) NOT NULL DEFAULT 'candidate'
                      CHECK (status IN ('candidate', 'confirmed', 'rejected')),
    created_at        timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 7. 工具与设计交付
-- ---------------------------------------------------------------------------

CREATE TABLE tool_manifests (
    id              varchar(80) PRIMARY KEY,
    name            varchar(120) NOT NULL,
    version         varchar(80) NOT NULL,
    environment     text,
    license         text,
    capabilities    jsonb NOT NULL DEFAULT '[]'::jsonb,
    input_schema    varchar(120) NOT NULL,
    output_schema   varchar(120) NOT NULL,
    error_codes     jsonb,
    owner           varchar(120),
    status          varchar(40) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'disabled')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (name, version)
);

CREATE TABLE design_deliveries (
    id                    varchar(80) PRIMARY KEY,
    project_id            varchar(80) NOT NULL REFERENCES projects(id),
    object_id             varchar(80) NOT NULL REFERENCES objects(id),
    tool_id               varchar(80) REFERENCES tool_manifests(id),
    name                  varchar(200) NOT NULL,
    current_revision_id   varchar(80),
    candidate_revision_id varchar(80),
    status                varchar(40) NOT NULL DEFAULT 'draft'
                          CHECK (status IN ('draft', 'in_review', 'verified', 'rejected', 'superseded')),
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE design_delivery_revisions (
    id                    varchar(80) PRIMARY KEY,
    delivery_id           varchar(80) NOT NULL REFERENCES design_deliveries(id),
    parent_revision_id    varchar(80) REFERENCES design_delivery_revisions(id),
    revision_no           integer NOT NULL CHECK (revision_no > 0),
    external_revision     varchar(120) NOT NULL,
    exported_at           timestamptz,
    responsible           varchar(120),
    units                 varchar(40),
    topcell               varchar(200),
    layer_table           jsonb,
    port_list             jsonb,
    diff_note             text,
    status                varchar(40) NOT NULL DEFAULT 'candidate'
                          CHECK (status IN ('candidate', 'verified', 'rejected', 'superseded')),
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    reviewed_by           varchar(80) REFERENCES principals(id),
    reviewed_at           timestamptz,
    UNIQUE (delivery_id, revision_no)
);

ALTER TABLE design_deliveries
    ADD CONSTRAINT fk_deliveries_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES design_delivery_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE design_deliveries
    ADD CONSTRAINT fk_deliveries_candidate_revision
    FOREIGN KEY (candidate_revision_id) REFERENCES design_delivery_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

-- 文件表先建，供后续交付文件、图纸、测次引用。
CREATE TABLE artifacts (
    sha256          char(64) PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    byte_size       bigint NOT NULL CHECK (byte_size >= 0),
    media_type      varchar(120) NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE delivery_files (
    id                    varchar(80) PRIMARY KEY,
    delivery_revision_id  varchar(80) NOT NULL REFERENCES design_delivery_revisions(id),
    artifact_sha          char(64) NOT NULL REFERENCES artifacts(sha256),
    role                  varchar(60) NOT NULL
                          CHECK (role IN ('gds', 'dwg', 'dxf', 'layer_table', 'port_list', 'pdf', 'other')),
    filename              varchar(255) NOT NULL,
    media_type            varchar(120) NOT NULL,
    byte_size             bigint NOT NULL CHECK (byte_size >= 0),
    created_at            timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 8. 变更单、图纸与核验
-- ---------------------------------------------------------------------------

CREATE TABLE change_requests (
    id                varchar(80) PRIMARY KEY,
    project_id        varchar(80) NOT NULL REFERENCES projects(id),
    change_type       varchar(40) NOT NULL
                      CHECK (change_type IN ('drawing', 'parameter', 'design_delivery', 'requirement', 'test_timing', 'other')),
    entity_type       varchar(60) NOT NULL,
    entity_id         varchar(80) NOT NULL,
    base_revision_id  varchar(80),
    scope             varchar(120) NOT NULL,
    reason            text NOT NULL,
    affected_refs     jsonb,
    route             varchar(120),
    status            varchar(40) NOT NULL DEFAULT 'draft'
                      CHECK (status IN ('draft', 'awaiting_delivery', 'candidate_review', 'verified', 'rejected', 'closed')),
    created_by        varchar(80) NOT NULL REFERENCES principals(id),
    created_at        timestamptz NOT NULL DEFAULT now(),
    closed_at         timestamptz
);

CREATE UNIQUE INDEX uq_one_active_change
    ON change_requests (entity_type, entity_id)
    WHERE status IN ('draft', 'awaiting_delivery', 'candidate_review');

CREATE TABLE drawings (
    id                    varchar(80) PRIMARY KEY,
    project_id            varchar(80) NOT NULL REFERENCES projects(id),
    number                varchar(80) NOT NULL,
    title                 varchar(200) NOT NULL,
    kind                  varchar(80) NOT NULL,
    object_id             varchar(80) NOT NULL REFERENCES objects(id),
    tool_route            varchar(120) NOT NULL,
    status                varchar(40) NOT NULL DEFAULT 'draft'
                          CHECK (status IN ('draft', 'editing', 'submitted', 'verified', 'signed', 'published', 'superseded', 'withdrawn', 'rejected')),
    current_revision_id   varchar(80),
    candidate_revision_id varchar(80),
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, number)
);

CREATE TABLE drawing_revisions (
    id                    varchar(80) PRIMARY KEY,
    drawing_id            varchar(80) NOT NULL REFERENCES drawings(id),
    parent_revision_id    varchar(80) REFERENCES drawing_revisions(id),
    change_id             varchar(80) REFERENCES change_requests(id),
    revision_no           integer NOT NULL CHECK (revision_no > 0),
    source_revision       varchar(120) NOT NULL,
    artifact_sha          char(64) NOT NULL REFERENCES artifacts(sha256),
    filename              varchar(255) NOT NULL,
    tool_id               varchar(80) REFERENCES tool_manifests(id),
    notes                 text,
    status                varchar(40) NOT NULL DEFAULT 'candidate'
                          CHECK (status IN ('candidate', 'verified', 'rejected', 'superseded')),
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    reviewed_by           varchar(80) REFERENCES principals(id),
    reviewed_at           timestamptz,
    UNIQUE (drawing_id, revision_no)
);

ALTER TABLE drawings
    ADD CONSTRAINT fk_drawings_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES drawing_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE drawings
    ADD CONSTRAINT fk_drawings_candidate_revision
    FOREIGN KEY (candidate_revision_id) REFERENCES drawing_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE test_recipes (
    id                    varchar(80) PRIMARY KEY,
    project_id            varchar(80) NOT NULL REFERENCES projects(id),
    name                  varchar(200) NOT NULL,
    object_id             varchar(80) NOT NULL REFERENCES objects(id),
    kind                  varchar(60) NOT NULL,
    status                varchar(40) NOT NULL DEFAULT 'active'
                          CHECK (status IN ('active', 'retired')),
    current_revision_id   varchar(80),
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE test_recipe_revisions (
    id                    varchar(80) PRIMARY KEY,
    recipe_id             varchar(80) NOT NULL REFERENCES test_recipes(id),
    parent_revision_id    varchar(80) REFERENCES test_recipe_revisions(id),
    revision_no           integer NOT NULL CHECK (revision_no > 0),
    content               jsonb NOT NULL DEFAULT '{}'::jsonb,
    drawing_revision_id   varchar(80) REFERENCES drawing_revisions(id),
    status                varchar(40) NOT NULL DEFAULT 'candidate'
                          CHECK (status IN ('candidate', 'current', 'superseded', 'rejected')),
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    reviewed_by           varchar(80) REFERENCES principals(id),
    reviewed_at           timestamptz,
    UNIQUE (recipe_id, revision_no)
);

ALTER TABLE test_recipes
    ADD CONSTRAINT fk_test_recipes_current_revision
    FOREIGN KEY (current_revision_id) REFERENCES test_recipe_revisions(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE review_records (
    id            varchar(80) PRIMARY KEY,
    entity_type   varchar(60) NOT NULL,
    entity_id     varchar(80) NOT NULL,
    decision      varchar(20) NOT NULL
                  CHECK (decision IN ('accept', 'reject', 'approve', 'return')),
    reviewer      varchar(80) NOT NULL REFERENCES principals(id),
    checks        jsonb NOT NULL DEFAULT '{}'::jsonb,
    note          text,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE check_items (
    id            varchar(80) PRIMARY KEY,
    review_id     varchar(80) NOT NULL REFERENCES review_records(id),
    check_code    varchar(60) NOT NULL,
    result        varchar(20) NOT NULL CHECK (result IN ('pass', 'fail', 'na')),
    details       jsonb,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 9. 基线、发布与发布清单
-- ---------------------------------------------------------------------------

CREATE TABLE input_baselines (
    id                varchar(80) PRIMARY KEY,
    project_id        varchar(80) NOT NULL REFERENCES projects(id),
    configuration_id  varchar(80) NOT NULL REFERENCES configurations(id),
    state             varchar(20) NOT NULL
                      CHECK (state IN ('design', 'manufacturing', 'test')),
    note              text,
    status            varchar(40) NOT NULL DEFAULT 'draft'
                      CHECK (status IN ('draft', 'frozen', 'superseded')),
    frozen_by         varchar(80) REFERENCES principals(id),
    frozen_at         timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'frozen' OR (frozen_by IS NOT NULL AND frozen_at IS NOT NULL))
);

CREATE TABLE baseline_items (
    id            varchar(80) PRIMARY KEY,
    baseline_id   varchar(80) NOT NULL REFERENCES input_baselines(id),
    entity_type   varchar(60) NOT NULL,
    entity_id     varchar(80) NOT NULL,
    revision_id   varchar(80) NOT NULL,
    artifact_sha  char(64) REFERENCES artifacts(sha256),
    role          varchar(60),
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (baseline_id, entity_type, entity_id, revision_id)
);

CREATE TABLE drawing_releases (
    id                    varchar(80) PRIMARY KEY,
    drawing_id            varchar(80) NOT NULL REFERENCES drawings(id),
    source_revision_id    varchar(80) NOT NULL REFERENCES drawing_revisions(id),
    input_baseline_id     varchar(80) NOT NULL REFERENCES input_baselines(id),
    pdf_artifact_sha      char(64) REFERENCES artifacts(sha256),
    pdf_filename          varchar(255),
    job_id                varchar(80),
    tool_id               varchar(80) REFERENCES tool_manifests(id),
    tool_version          varchar(80),
    approved_by           varchar(80) REFERENCES principals(id),
    approved_at           timestamptz,
    status                varchar(40) NOT NULL DEFAULT 'draft'
                          CHECK (status IN ('draft', 'signed', 'published', 'withdrawn', 'superseded')),
    created_at            timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'published' OR (pdf_artifact_sha IS NOT NULL AND approved_by IS NOT NULL AND approved_at IS NOT NULL))
);

CREATE UNIQUE INDEX uq_release_source_active
    ON drawing_releases (drawing_id, source_revision_id)
    WHERE status IN ('signed', 'published');

CREATE TABLE release_manifests (
    id            varchar(80) PRIMARY KEY,
    baseline_id   varchar(80) NOT NULL REFERENCES input_baselines(id),
    status        varchar(40) NOT NULL DEFAULT 'draft'
                  CHECK (status IN ('draft', 'pending_sign', 'signed', 'published', 'withdrawn')),
    approved_by   varchar(80) REFERENCES principals(id),
    approved_at   timestamptz,
    note          text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'published' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
);

CREATE TABLE release_items (
    id            varchar(80) PRIMARY KEY,
    manifest_id   varchar(80) NOT NULL REFERENCES release_manifests(id),
    item_type     varchar(60) NOT NULL,
    item_ref_id   varchar(80) NOT NULL,
    revision_id   varchar(80),
    artifact_sha  char(64) REFERENCES artifacts(sha256),
    role          varchar(60),
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 10. 作业、仿真与基准
-- ---------------------------------------------------------------------------

CREATE TABLE jobs (
    id                  varchar(80) PRIMARY KEY,
    project_id          varchar(80) NOT NULL REFERENCES projects(id),
    type                varchar(60) NOT NULL,
    tool_id             varchar(80) REFERENCES tool_manifests(id),
    input_baseline_id   varchar(80) REFERENCES input_baselines(id),
    input_sha256        char(64),
    idempotency_key     varchar(128) NOT NULL UNIQUE,
    status              varchar(40) NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued', 'running', 'completed', 'failed', 'blocked', 'reviewed', 'published', 'cancelled')),
    error_code          varchar(80),
    error_message       text,
    log_artifact_sha    char(64) REFERENCES artifacts(sha256),
    requested_by        varchar(80) NOT NULL REFERENCES principals(id),
    created_at          timestamptz NOT NULL DEFAULT now(),
    started_at          timestamptz,
    finished_at         timestamptz,
    heartbeat_at        timestamptz
);

CREATE TABLE simulation_runs (
    id                    varchar(80) PRIMARY KEY,
    job_id                varchar(80) REFERENCES jobs(id),
    project_id            varchar(80) NOT NULL REFERENCES projects(id),
    object_id             varchar(80) NOT NULL REFERENCES objects(id),
    contract_revision_id  varchar(80) REFERENCES model_contract_revisions(id),
    kind                  varchar(40) NOT NULL,
    parameters            jsonb NOT NULL DEFAULT '{}'::jsonb,
    units                 jsonb NOT NULL DEFAULT '{}'::jsonb,
    solver                varchar(80) NOT NULL,
    solver_version        varchar(80) NOT NULL,
    input_sha256          char(64) NOT NULL,
    status                varchar(40) NOT NULL DEFAULT 'queued'
                          CHECK (status IN ('queued', 'running', 'completed', 'failed', 'blocked')),
    result                jsonb,
    calibration_status    varchar(40) NOT NULL DEFAULT 'uncalibrated'
                          CHECK (calibration_status IN ('uncalibrated', 'partial', 'calibrated')),
    error                 text,
    created_at            timestamptz NOT NULL DEFAULT now(),
    completed_at          timestamptz
);

CREATE TABLE run_input_snapshots (
    id            varchar(80) PRIMARY KEY,
    run_id        varchar(80) NOT NULL REFERENCES simulation_runs(id),
    baseline_id   varchar(80) REFERENCES input_baselines(id),
    items         jsonb NOT NULL DEFAULT '[]'::jsonb,
    sha256        char(64) NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE run_outputs (
    id            varchar(80) PRIMARY KEY,
    run_id        varchar(80) NOT NULL REFERENCES simulation_runs(id),
    output_type   varchar(60) NOT NULL,
    name          varchar(120) NOT NULL,
    value         double precision,
    unit          varchar(40),
    uncertainty   double precision,
    artifact_sha  char(64) REFERENCES artifacts(sha256),
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE benchmark_cases (
    id                  varchar(80) PRIMARY KEY,
    project_id          varchar(80) NOT NULL REFERENCES projects(id),
    name                varchar(200) NOT NULL,
    object_id           varchar(80) NOT NULL REFERENCES objects(id),
    model_kind          varchar(40) NOT NULL,
    inputs              jsonb NOT NULL,
    reference_outputs   jsonb NOT NULL,
    tolerance           jsonb NOT NULL,
    tool_id             varchar(80) REFERENCES tool_manifests(id),
    tool_version        varchar(80),
    status              varchar(40) NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'approved', 'retired')),
    approved_by         varchar(80) REFERENCES principals(id),
    approved_at         timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE benchmark_results (
    id            varchar(80) PRIMARY KEY,
    case_id       varchar(80) NOT NULL REFERENCES benchmark_cases(id),
    run_id        varchar(80) NOT NULL REFERENCES simulation_runs(id),
    deviations    jsonb NOT NULL,
    passed        boolean NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 11. 样品、测次、拟合与标定
-- ---------------------------------------------------------------------------

CREATE TABLE samples (
    id              varchar(80) PRIMARY KEY,
    project_id      varchar(80) NOT NULL REFERENCES projects(id),
    object_id       varchar(80) NOT NULL REFERENCES objects(id),
    serial_number   varchar(120) NOT NULL,
    notes           text,
    status          varchar(40) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'retired')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, serial_number)
);

CREATE TABLE measurement_runs (
    id                    varchar(80) PRIMARY KEY,
    job_id                varchar(80) REFERENCES jobs(id),
    sample_id             varchar(80) NOT NULL REFERENCES samples(id),
    object_id             varchar(80) NOT NULL REFERENCES objects(id),
    kind                  varchar(60) NOT NULL
                          CHECK (kind IN ('spectroscopy', 's21', 'rabi', 't1', 't2', 't2echo', 'other')),
    measured_at           timestamptz NOT NULL,
    temperature_k         double precision NOT NULL CHECK (temperature_k > 0),
    power_dbm             double precision,
    reference_plane       varchar(200) NOT NULL,
    raw_artifact_sha      char(64) NOT NULL REFERENCES artifacts(sha256),
    filename              varchar(255) NOT NULL,
    drawing_revision_id   varchar(80) REFERENCES drawing_revisions(id),
    simulation_run_id     varchar(80) REFERENCES simulation_runs(id),
    notes                 text,
    status                varchar(40) NOT NULL DEFAULT 'recorded'
                          CHECK (status IN ('recorded', 'parsed', 'fitted', 'verified', 'rejected')),
    created_by            varchar(80) NOT NULL REFERENCES principals(id),
    created_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE measurement_conditions (
    id                varchar(80) PRIMARY KEY,
    measurement_id    varchar(80) NOT NULL REFERENCES measurement_runs(id),
    name              varchar(120) NOT NULL,
    value             double precision,
    unit              varchar(40),
    source            varchar(120),
    note              text,
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE fit_results (
    id                varchar(80) PRIMARY KEY,
    measurement_id    varchar(80) NOT NULL REFERENCES measurement_runs(id),
    parent_fit_id     varchar(80) REFERENCES fit_results(id),
    model_kind        varchar(60) NOT NULL,
    parameters        jsonb NOT NULL DEFAULT '{}'::jsonb,
    units             jsonb NOT NULL DEFAULT '{}'::jsonb,
    uncertainty       jsonb,
    artifact_sha      char(64) REFERENCES artifacts(sha256),
    status            varchar(40) NOT NULL DEFAULT 'candidate'
                      CHECK (status IN ('candidate', 'verified', 'rejected')),
    created_by        varchar(80) NOT NULL REFERENCES principals(id),
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE calibration_records (
    id                  varchar(80) PRIMARY KEY,
    target_object_id    varchar(80) NOT NULL REFERENCES objects(id),
    parameter_id        varchar(80) NOT NULL REFERENCES parameter_dictionary(id),
    fit_id              varchar(80) REFERENCES fit_results(id),
    previous_value      double precision,
    new_value           double precision NOT NULL,
    unit                varchar(40) NOT NULL,
    condition           jsonb,
    status              varchar(40) NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'approved', 'rejected')),
    approved_by         varchar(80) REFERENCES principals(id),
    approved_at         timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 12. 文件引用、来源链、依赖与影响
-- ---------------------------------------------------------------------------

CREATE TABLE artifact_links (
    id            varchar(80) PRIMARY KEY,
    artifact_sha  char(64) NOT NULL REFERENCES artifacts(sha256),
    owner_type    varchar(60) NOT NULL,
    owner_id      varchar(80) NOT NULL,
    role          varchar(60) NOT NULL,
    filename      varchar(255) NOT NULL,
    created_by    varchar(80) REFERENCES principals(id),
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE provenance_edges (
    id                varchar(80) PRIMARY KEY,
    output_type       varchar(60) NOT NULL,
    output_id         varchar(80) NOT NULL,
    output_revision   varchar(80),
    input_type        varchar(60) NOT NULL,
    input_id          varchar(80) NOT NULL,
    input_revision    varchar(80),
    artifact_sha      char(64) REFERENCES artifacts(sha256),
    relation          varchar(40) NOT NULL
                      CHECK (relation IN ('produced_from', 'derived_from', 'evidence_for', 'released_as')),
    tool_version      varchar(80),
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dependency_edges (
    id                varchar(80) PRIMARY KEY,
    project_id        varchar(80) NOT NULL REFERENCES projects(id),
    source_type       varchar(60) NOT NULL,
    source_id         varchar(80) NOT NULL,
    source_revision   varchar(80),
    target_type       varchar(60) NOT NULL,
    target_id         varchar(80) NOT NULL,
    target_revision   varchar(80),
    edge_type         varchar(60) NOT NULL
                      CHECK (edge_type IN ('requirement_allocation', 'drawing_basis', 'interface_consumption', 'model_delivery', 'test_evidence', 'simulation_dependency')),
    field_scope       varchar(200) NOT NULL,
    condition         jsonb,
    status            varchar(40) NOT NULL DEFAULT 'active'
                      CHECK (status IN ('active', 'retired')),
    created_by        varchar(80) NOT NULL REFERENCES principals(id),
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE impact_assessments (
    id                varchar(80) PRIMARY KEY,
    project_id        varchar(80) NOT NULL REFERENCES projects(id),
    change_id         varchar(80) NOT NULL REFERENCES change_requests(id),
    baseline_id       varchar(80) REFERENCES input_baselines(id),
    field_diff        jsonb NOT NULL DEFAULT '{}'::jsonb,
    status            varchar(40) NOT NULL DEFAULT 'draft'
                      CHECK (status IN ('draft', 'calculated', 'confirmed', 'rejected')),
    created_by        varchar(80) NOT NULL REFERENCES principals(id),
    created_at        timestamptz NOT NULL DEFAULT now(),
    confirmed_by      varchar(80) REFERENCES principals(id),
    confirmed_at      timestamptz
);

CREATE TABLE impact_items (
    id                  varchar(80) PRIMARY KEY,
    assessment_id       varchar(80) NOT NULL REFERENCES impact_assessments(id),
    target_type         varchar(60) NOT NULL,
    target_id           varchar(80) NOT NULL,
    target_revision     varchar(80),
    classification      varchar(20) NOT NULL
                        CHECK (classification IN ('recompute', 'review', 'valid')),
    causal_path         jsonb NOT NULL DEFAULT '[]'::jsonb,
    reason              text NOT NULL,
    confirmed           boolean NOT NULL DEFAULT false,
    confirmation_note   text,
    original_classification varchar(20),
    overridden_by       varchar(80),
    overridden_at       timestamptz,
    override_note       text,
    created_at          timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 13. 审计与事务外盒
-- ---------------------------------------------------------------------------

CREATE TABLE audit_events (
    id                varchar(80) PRIMARY KEY,
    occurred_at       timestamptz NOT NULL DEFAULT now(),
    actor_id          varchar(80),
    actor_role        varchar(80),
    action            varchar(80) NOT NULL,
    entity_type       varchar(60),
    entity_id         varchar(80),
    before_revision   varchar(80),
    after_revision    varchar(80),
    result            varchar(20) NOT NULL DEFAULT 'success'
                      CHECK (result IN ('success', 'failure')),
    reason            text,
    request_id        varchar(80),
    ip                varchar(80),
    metadata          jsonb
);

CREATE TABLE outbox_events (
    id                varchar(80) PRIMARY KEY,
    occurred_at       timestamptz NOT NULL DEFAULT now(),
    event_type        varchar(80) NOT NULL,
    aggregate_type    varchar(60) NOT NULL,
    aggregate_id      varchar(80) NOT NULL,
    payload           jsonb NOT NULL,
    published_at      timestamptz,
    attempts          integer NOT NULL DEFAULT 0,
    last_error        text
);

-- ---------------------------------------------------------------------------
-- 14. 索引
-- ---------------------------------------------------------------------------

CREATE INDEX idx_objects_parent ON objects (parent_id);
CREATE INDEX idx_objects_project_level ON objects (project_id, level);
CREATE INDEX idx_objects_configuration ON objects (configuration_id);

CREATE INDEX idx_object_revisions_object ON object_revisions (object_id, created_at DESC);

CREATE INDEX idx_bom_configuration ON bom_items (configuration_id);
CREATE INDEX idx_bom_parent ON bom_items (parent_object_id);
CREATE INDEX idx_bom_child ON bom_items (child_object_id);

CREATE INDEX idx_requirements_project ON requirements (project_id);
CREATE INDEX idx_requirements_owner ON requirements (owner_object_id);
CREATE INDEX idx_requirement_revisions_requirement ON requirement_revisions (requirement_id, created_at DESC);
CREATE INDEX idx_requirement_allocations_object ON requirement_allocations (object_id);

CREATE INDEX idx_ports_object ON ports (object_id);
CREATE INDEX idx_port_revisions_port ON port_revisions (port_id, created_at DESC);
CREATE INDEX idx_connections_from ON connections (from_port_revision_id);
CREATE INDEX idx_connections_to ON connections (to_port_revision_id);
CREATE INDEX idx_connections_status ON connections (status);
CREATE INDEX idx_transfers_from ON internal_transfers (from_port_revision_id);
CREATE INDEX idx_transfers_to ON internal_transfers (to_port_revision_id);

CREATE INDEX idx_contracts_owner ON model_contracts (owner_object_id);
CREATE INDEX idx_contract_revisions_contract ON model_contract_revisions (contract_id, created_at DESC);
CREATE INDEX idx_delivery_edges_from ON delivery_edges (from_contract_revision_id);
CREATE INDEX idx_delivery_edges_to ON delivery_edges (to_contract_revision_id);

CREATE INDEX idx_parameter_dictionary_project ON parameter_dictionary (project_id);
CREATE INDEX idx_parameter_values_entity ON parameter_values (entity_type, entity_id);

CREATE INDEX idx_deliveries_project ON design_deliveries (project_id);
CREATE INDEX idx_deliveries_object ON design_deliveries (object_id);
CREATE INDEX idx_delivery_revisions_delivery ON design_delivery_revisions (delivery_id, created_at DESC);
CREATE INDEX idx_delivery_files_revision ON delivery_files (delivery_revision_id);
CREATE INDEX idx_delivery_files_artifact ON delivery_files (artifact_sha);

CREATE INDEX idx_change_requests_entity ON change_requests (entity_type, entity_id);
CREATE INDEX idx_change_requests_status ON change_requests (status, created_at);

CREATE INDEX idx_drawings_object ON drawings (object_id);
CREATE INDEX idx_drawings_kind_status ON drawings (project_id, kind, status);
CREATE INDEX idx_drawing_revisions_drawing ON drawing_revisions (drawing_id, created_at DESC);
CREATE INDEX idx_drawing_revisions_artifact ON drawing_revisions (artifact_sha);

CREATE INDEX idx_test_recipes_project ON test_recipes (project_id, status);
CREATE INDEX idx_test_recipes_object ON test_recipes (object_id);
CREATE INDEX idx_test_recipe_revisions_recipe ON test_recipe_revisions (recipe_id, created_at DESC);
CREATE INDEX idx_test_recipe_revisions_drawing ON test_recipe_revisions (drawing_revision_id);

CREATE INDEX idx_review_records_entity ON review_records (entity_type, entity_id);
CREATE INDEX idx_review_records_reviewer ON review_records (reviewer, created_at DESC);
CREATE INDEX idx_check_items_review ON check_items (review_id);

CREATE INDEX idx_baselines_project ON input_baselines (project_id, configuration_id, status);
CREATE INDEX idx_baseline_items_baseline ON baseline_items (baseline_id);
CREATE INDEX idx_baseline_items_entity ON baseline_items (entity_type, entity_id);

CREATE INDEX idx_drawing_releases_drawing ON drawing_releases (drawing_id, created_at DESC);
CREATE INDEX idx_drawing_releases_baseline ON drawing_releases (input_baseline_id);
CREATE INDEX idx_release_manifests_baseline ON release_manifests (baseline_id);
CREATE INDEX idx_release_items_manifest ON release_items (manifest_id);

CREATE INDEX idx_jobs_status ON jobs (status, created_at);
CREATE INDEX idx_jobs_tool ON jobs (tool_id);
CREATE INDEX idx_simulation_runs_object ON simulation_runs (object_id, created_at DESC);
CREATE INDEX idx_simulation_runs_status ON simulation_runs (status, created_at);
CREATE INDEX idx_simulation_runs_input ON simulation_runs (input_sha256);
CREATE INDEX idx_run_snapshots_run ON run_input_snapshots (run_id);
CREATE INDEX idx_run_outputs_run ON run_outputs (run_id);

CREATE INDEX idx_benchmark_cases_project ON benchmark_cases (project_id);
CREATE INDEX idx_benchmark_results_case ON benchmark_results (case_id);
CREATE INDEX idx_benchmark_results_run ON benchmark_results (run_id);

CREATE INDEX idx_samples_project ON samples (project_id);
CREATE INDEX idx_samples_object ON samples (object_id);
CREATE INDEX idx_measurements_sample ON measurement_runs (sample_id, measured_at DESC);
CREATE INDEX idx_measurements_object ON measurement_runs (object_id, measured_at DESC);
CREATE INDEX idx_measurements_artifact ON measurement_runs (raw_artifact_sha);
CREATE INDEX idx_measurement_conditions_measurement ON measurement_conditions (measurement_id);
CREATE INDEX idx_fit_results_measurement ON fit_results (measurement_id);
CREATE INDEX idx_calibration_target ON calibration_records (target_object_id);
CREATE INDEX idx_calibration_fit ON calibration_records (fit_id);

CREATE INDEX idx_artifact_links_artifact ON artifact_links (artifact_sha);
CREATE INDEX idx_artifact_links_owner ON artifact_links (owner_type, owner_id);

CREATE INDEX idx_provenance_output ON provenance_edges (output_type, output_id);
CREATE INDEX idx_provenance_input ON provenance_edges (input_type, input_id);

CREATE INDEX idx_dependency_source ON dependency_edges (source_type, source_id);
CREATE INDEX idx_dependency_target ON dependency_edges (target_type, target_id);
CREATE INDEX idx_dependency_type ON dependency_edges (edge_type);
CREATE INDEX idx_impact_assessments_change ON impact_assessments (change_id);
CREATE INDEX idx_impact_items_assessment ON impact_items (assessment_id);
CREATE INDEX idx_impact_items_classification ON impact_items (classification);

CREATE INDEX idx_audit_occurred ON audit_events (occurred_at DESC);
CREATE INDEX idx_audit_actor ON audit_events (actor_id);
CREATE INDEX idx_audit_entity ON audit_events (entity_type, entity_id);
CREATE INDEX idx_outbox_pending ON outbox_events (published_at) WHERE published_at IS NULL;

-- ---------------------------------------------------------------------------
-- 15. 说明
-- ---------------------------------------------------------------------------
-- * 已发布、已冻结、审计和原始文件不允许物理删除；服务层与运维策略共同保证。
-- * 对象包含关系环、连接方向/单位一致性、候选唯一、来源链完整性由服务层校验。
-- * SQLite 开发库通过 SQLAlchemy 映射生成；jsonb -> JSON、timestamptz -> DATETIME。
-- * 生产升级使用 Alembic，不在生产库直接执行本文件。
