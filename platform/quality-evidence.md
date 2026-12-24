# 发布证据、归档队列和 BOM 换版复核

以下命令均从 platform 目录执行。浏览器验证和单元测试使用临时数据库。工具登记、运行 worker 和批准换版会改变相应服务中的数据，应先确认目标是待验证的项目和环境。

## 发布与可用性（T03）

- GET /v1/provenance/coverage?project_id=PRJ-SQ01 顶层统计已正式发布的图纸。有效来源包括同一源修订、已冻结基线中的匹配项、签认信息、源文件及 PDF 的内容校验。无发布时 status 为 no_publications，coverage 为 null，界面显示 N/A。
- simulation_runs.publication_total 和 publication_coverage 单列已签发仿真清单。普通成功运行只在 simulation_runs.total 中计数，issues 列出输入快照、求解环境或结果缺项。无正式仿真发布时 publication_coverage 为 null。
- 已知样例按夹具身份和摘要识别。占位哈希、已标记演示或合成测次、缺失或篡改的原始记录不得用于实测比对。排除样例不构成独立的真机来源认证，外部数据仍需核对仪器、条件和原始文件。
- 可用性统计没有探针记录时 uptime 为 null，sample_status 为 no_samples。采样周期、漏采策略和连续 30 天的可用性需在目标环境验证。

## 工具与研究归档（T16、T17）

管理员可调用 POST /v1/tools/study-presets 逐版本登记场提取、参数设计和 CAD PDF 接口合同。同名版本冲突会中止，重复登记不会覆写已有记录。场提取和设计的环境摘要使用当前 Python 及所需依赖版本。登记后，SQ-01 未指定其他工具的新 CAD 出图作业关联该适配器合同，合同停用或内容变更时阻塞执行。CAD 合同仅描述适配器，不能证明授权、商业工具版本或出图精度。

在器件页完成场提取或设计试算后，选择加入归档队列。API 为 POST /v1/device/study-jobs，提交与直接归档相同的 project_id、request 和 sha256。队列重算并核对已出结果的摘要，首次交互试算仍在前台执行。返回 202 表示入队，200 表示复用，按提交人、请求、预期摘要、工具和对象修订区分。

若要自动领取，在服务外配置 PLATFORM_V2_API_URL 和有 sim_engineer 或 admin 角色的 PLATFORM_V2_WORKER_TOKEN，再执行以下命令。

    python -X utf8 scripts/worker_v2.py --studies-only --once
    python -X utf8 scripts/worker_v2.py --studies-only --interval 5

第一条只轮询一次，第二条持续轮询。实际计算由 API 主机启动的独立子进程完成。当前不提供跨机器求解调度、操作系统级资源隔离或商业许可并发管理。

- GET /v1/jobs/{id} 查看作业。POST 同路径加 /claim 后通过 /execute-study 执行。状态依次为 queued、running、completed，完成时 parameters.study_id 指向归档。归档记录保留原提交人，执行操作另记 worker 身份。
- 输入变化、工具缺失、进程异常和超时分别给出错误信息。PLATFORM_STUDY_TIMEOUT_SECONDS 默认 300 秒。外部轮询客户端的 PLATFORM_V2_WORKER_TIMEOUT_SECONDS 默认 330 秒，应大于服务端时限并留出传输时间。
- 提交人或管理员可以 POST /v1/jobs/{id}/cancel。取消和完成通过同一作业状态竞争，已提交的归档不能再取消。取消先成功时不会提交研究记录或附件关联。内容寻址文件可能先于数据库落盘，孤立文件的清理需单独审计。
- 进程中断后可由管理员调用 POST /v1/jobs/recover-stale?stale_seconds=300 标记超时作业，再由 reviewer 或 admin 通过 /retry 创建后继作业。相同失败作业重复重试复用后继。若输入本身已变化，应重新计算并提交新摘要。取消后主动重提可以新建作业。

## 对象废止与换版（T18）

在隔离项目里创建和审核同一父对象下的同类替换件，再进入「需求与 BOM」选择活动配置，在叶子元件旁打开「换版评审」。核对旧修订、图纸、实测、基线、模型修订及下游引用，填写新配置名和依据。确认后，系统在一个事务内完成以下操作。

1. 固定前后 BOM 成员的有效修订并生成两份冻结基线。原配置冻结，旧件废止，原始 BOM 行与修订保留。
2. 同项目、同状态类型的新配置立即生效，复制原有活动行并替换一条子件引用。保留用量和单位。替换件序列号需单独填写，未填则留空。
3. 审计保留操作者、生效时间、换版原因、前后基线与差异。模型列表标记旧件及沿交付边到达的当前修订。现有图纸、配方、测次与模型仍引用原件。

预览使用 GET /v1/objects/{id}/retirement-impact。提交使用 POST /v1/objects/{id}/retire，必填 configuration_id、expected_revision_id、replacement_id、replacement_revision_id、new_name、reason，可选 new_serial_number。GET /v1/configurations/{id}/replacement 按时间顺序返回相邻换版记录。

首版只处理原件在活动配置中恰有一条活动子件引用且无子件的情形。存在多条序列号、其他活动配置引用、变更中的修订或替换件已在当前 BOM 时拒绝。启用认证后需有效的 reviewer 或 admin 账号，已存在的授权需覆盖对应项目。开发环境关闭认证时沿用系统身份，不用于正式签发。

SQ-01 归档仍核对固定对象清单。若替换 JJA 等关键对象，需要评审模型输入并更新绑定才能继续生成依赖新对象的报告。此处没有自动重绑、自动确认模型适用性或批量跨配置替换。

## 只读检查与临时副本演练（T15）

    python -X utf8 scripts/check_v2_audit.py
    python -X utf8 scripts/check_v2_audit.py --rehearse

默认读取 data/platform_v2.sqlite3。可通过 --db 指定另一 SQLite 库，附件目录位于库同级的 artifacts。源库按只读方式打开。第一条返回 2 表示源库未处于目标迁移版本或缺少审计触发器。

第二条通过 SQLite 备份接口建立临时副本。对没有版本号的库，只在结构与全新 0006 参考库一致时给临时库标记版本。随后迁移副本，恢复到另一临时库，核对业务行数、附件清单及文件 SHA-256，并在恢复库验证允许新增审计记录、拒绝更新和删除。临时副本通过不代表源库已迁移。脚本没有对源库执行迁移或写入的选项。

## 独立复验（T11）

    python -m pip install -r requirements-dev.txt
    python -m playwright install chromium
    python -X utf8 -m pytest -q tests/test_study_jobs.py tests/test_retirement.py tests/test_check_v2_audit.py tests/test_availability_probe.py
    python -X utf8 scripts/ci_local.py

浏览器默认使用 Chrome。如使用 Playwright 提供的 Chromium，将 PLAYWRIGHT_CHANNEL 设为空字符串。CI 与本地脚本涵盖工作台、谱学、设计、场提取、场复核、研究队列、Rabi 归档和 BOM 换版。仅运行某个用例时，例如 python -X utf8 scripts/e2e_retirement.py，会在临时数据库中创建、审核并替换一只模拟结元件，返回旧配置核对序列号和只读状态，并验证下游模型提示。通过浏览器用例仅代表流程可复核，工程参数和正式发布仍需现场证据。
