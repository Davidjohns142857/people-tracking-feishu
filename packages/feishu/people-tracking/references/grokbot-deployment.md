# Grokbot 部署、真实验收与运维

适用于已经在飞书运行人员跟踪的 Grokbot。安装器绑定新版本和已有配置、SQLite，原定时任务仍由 Grokbot 管理。
所有宿主证明来自真实运行和对象回读。只装包或手动运行时，定时与正式周报为待验。

## 1. 发一次指令后执行

1. 从用户指定的固定 GitHub tag 下载同名 ZIP 和 SHA-256。先按 `AGENT_START_HERE.md` 从包外核对
   摘要，再解压。用户同时指定摘要时也要核对该值。按实际 Grokbot 工具取得原任务 ID、频次、时区、开关、
   执行入口和运行历史。由原入口确定旧配置和状态根，读取实际列表和目标权限。Grokbot 宿主工具、账号、
   挂载和 Python 均以该任务所在的持久环境为准。
2. 把原任务回读保存成权限仅操作者可读的 JSON，字段为
   `task_id/schedule/timezone/enabled/evidence_ref/in_flight`。布尔值用 JSON 布尔值，其他字段用字符串。
   检查工作路径和旧数据，把当前运行完成或等待其自然结束。把会话已获授权的 GitHub 和飞书工具用于相应验证。
3. 在已核验包中运行下列入口。初次保留 `--apply` 以外的参数做预检；已有升级授权、预检通过且旧任务没有
   进行中回合时，直接用同一参数加 `--apply`。该入口检查兼容性、做 SQLite 一致性备份，再安装新 launcher。
   需要把 Skill 复制到 Grokbot 自身的可写 Skill 上级目录时，追加 `--skill-root`。其他情况由 Routine 引用
   回执给出的已验证 release 内的 `SKILL.md`。

```text
python3 -B grokbot_deploy.py --config-root EXISTING_CONFIG --state-root EXISTING_STATE
  --install-home EXISTING_INSTALL_HOME --routine-receipt PRIVATE_ROUTINE_JSON
  --evidence-root PRIVATE_DEPLOYMENT_EVIDENCE [--skill-root GROKBOT_SKILL_PARENT] [--apply]
```

4. 已启用的配置以 argv 执行 `resume_argv`。若安装回执给出 `activation_required=true`，说明原配置
   已验证但尚未启用。保留原任务与飞书目标，核对权威名单和接收配置，取得明确的“确认启用”后执行
   `activation_argv`。按原动作约定回填并续跑 bootstrap，确认名单已导入、基线状态可核查、配置已启用。
   安装与启用分开记账。运行回执给出 `activation_required` 时先处理启用，不用临时扫描代替正式周报。
   根据返回的 `scheduler` 信息，在 Grokbot 管理工具中就地更新**同一个任务**
   的入口与执行说明，并重新读出 ID、频率、时区和开关。保留原策略。若任务只能由用户授权维护，把准确任务、
   缺少的授权和应使用的入口合并汇报一次。更新期间保持一条正式任务。部署记录出现 `applying` 且无安装回执
   时，核对实际 launcher 和安装状态，避免把重发当恢复。回滚前对账实际飞书文档、消息和报告游标。
5. 用同一执行身份执行部署回执的两项 `post_install_checks`。 `grokbot-status --json` 返回该状态根的脱敏
   名单数、最后定时和抓取、职业覆盖、周报及投递证据。用实际发送的报告窗口和回执核对。遇到临时
   `people.json`、arXiv 或其他聚合输出时分别记录其生成入口和覆盖，保留正式账本原进度。

既有人才库同步只执行新版重新生成的 `existing-roster-preservation-v1` 计划。重新完整分页读回权威表，
用已绑定的飞书记录 ID 或唯一键指定既有行。保留原人员编号、非空审核说明和暂停状态，跳过「维护者」。
无法唯一绑定的人员保留本地核查，已有权威表禁止自动建人员行。空差量只读回，禁止发送空更新。
实际写入前核对全部行的原值和字段映射，若任一行与预读不同，重新生成整批计划。
旧版 `master-sync.json` 和旧回填文件不执行、不补造。

## 2. 原任务每次如何执行

1. 以实际运行历史传入 `schedule-tick --grokbot-task-id ID --grokbot-run-id RUN --grokbot-trigger scheduled --json`。
   手动执行使用 `manual`，隔离执行使用 `acceptance`。整个宿主回合串行，包括外部动作与回填，进程内锁只保护
   单次 CLI 调用。读取顶层 `data.actions` 和报告中的 `public.actions/developer.actions`。退出 3 时 JSON 仍可能有合法动作。
2. 按原请求实际回填名单、总库、审核、搜索、会议、编排、投递，再用同一组任务及运行标识继续 tick。
   名单使用完整未过滤的分页，保留记录号、nonce 和来源绑定；只读到部分时停止正式出刊。投递以真实可回读的
   文档、消息及原投递键续跑。已写对象先查重后补回执。
3. 职业搜索逐人使用当前工作区有权使用的工具，遇到工具缺失或暂时错误后尝试已有的独立备用能力。
   阅读原文并核对身份、事实和时间，将工具路径和实际结果按
   [职业发现回执契约](career-discovery.md) 回填。搜索完成但原文核实受阻可产生部分覆盖，保存原待补区间。
   正文抓取按 [Homepage 路由](homepage-reliability.md) 使用登记的匿名公开备选。403/429、空壳与旧内容保留
   原基线。兼容正文才能接续原比较，局部视图按独立基线处理。
4. 只有真实执行并完整回填才记成功。记录实际到期、权限、限额和恢复时间，保存带回执的私有运行证据。
   缺少工具时记录覆盖缺口；独立正常的已批准事实按周报规则交付。

## 3. 控制主页真实验收

优先使用已有授权的 `[TEST] ` 人物记录及其公开地址和发布方式。缺少可写测试主页时，可在原名单中只登记并启用
合成身份 `[TEST] People Tracking Control — Controlled Profile` 与
`https://davidjohns142857.github.io/people-tracking-control/`。读取回执确认该记录唯一且实际同步到原名单。
专用 GitHub Pages 只承载该合成身份的测试内容。

运行 `grokbot-acceptance --root PRIVATE_CONTROL_EVIDENCE --source-id SOURCE --routine-id ID --advance --json`。
有专用 GitHub Pages 的已有 GitHub Contents 写权限时加 `--publish-github-pages`。工具会校验合成身份与固定目标，
只发布本次生成的 `index.html`。其他已授权 origin 用返回的 `publish_test_homepage` 交给实际发布工具。
只部署 `public/index.html`，其他证据留在私有目录。回读的真实正文哈希用于证明外部发布。

原定时任务每轮开始时，先调用同一验收入口（可带 `--advance`）检查最新公开正文是否已经发布，再执行
正常的定时命令。这样发布时间凭据早于本轮观测。每轮实际结束后，把下列凭据交给同一入口并加
`--run-receipt FILE`：

```json
{
  "routine": {
    "routine_id": "原任务 ID",
    "run_id": "真实定时运行 ID",
    "trigger": "scheduled",
    "triggered_at": "带时区的实际触发时间",
    "evidence_ref": "该运行的可追查引用"
  },
  "tick": {}
}
```

`tick` 填该运行中实际执行 `scan_control_homepage` 的完整命令 JSON 回执。主机回读时间与同一 run 的控制源、
观察记录、正文版本和 SHA-256 要能串起来。每次推进一个场景，顺序为创业、任职、无变化。先证明初始基线，变化
场景还要查询事实审核结果。无法取得实际定时运行引用时继续保留待验。临时控制扫描走**原**任务并到期停止，既有任务
频次保持原样。成功门槛是 `control_acceptance_ready=true`。

## 4. 沙箱真实投递与自然出刊

控制页专门验证发现、确认、审核和排除合成事件。另用隔离状态根、隔离飞书名单、测试文档目录和测试群走正常周报管线。
使用普通合成测试人物作为隔离输入，通过正常名单、事实审核及投递桥回填，实读文档和测试群消息。验证未来事件、
未知或月精度、晚批跨周、重复来源，模拟文档成功回填前中断并重跑。重复运行的对象数应为一份文档和一条通知。
无可用隔离目标时将真实投递标记待验，继续完成其他检查。

重跑后用原安装 launcher（仍绑定生产路径）执行
`grokbot-delivery-check --sandbox-config-root TEST_CONFIG --sandbox-state-root TEST_STATE --receipt FILE --json`。
检测入口只读沙箱账本。凭据含该期 `report_key/doc_url/message_id/folder_token/target_id`、实读统计
`documents/messages`、带时区的 `observed_at` 及 `evidence_ref`。隔离对象和生产对象重叠、真实回执不吻合、
重复文档或空报告均不能通过。

登记安装通过、原任务自然触发、控制主页通过、隔离投递通过和正式周报首期实际回执，分别报告。
当期按发现及确认进入报告，措辞保留生效日期原精度；来源公告和系统发现的时间分别记。首期尚未到期时，让原任务
在下次到期按真实结果给出后续验收结论，勿以隔离模拟替代。
新周报的职业覆盖在冻结时保存。职业栏没有已核实事实且覆盖不足时，周报注明还存在覆盖缺口。
展开明细可从脱敏状态、职业检索和私有运维单回读。旧报告仍保留冻结内容。

## 5. 私有 GitHub 运维与重要飞书告警

- 运维仓为 `Davidjohns142857/people-tracking-ops`。用 Grokbot 现有 GitHub 授权，权限限定目标仓 Issues
  写入和读取必要元数据。用 `operations flush-github --json` 尝试已登录的 GitHub CLI；宿主原生工具可消费
  `operations_github_issue`，其权限和私有性必须实际验证。无 GitHub 授权时保留待发送记录并集中报缺口。
- 在部署时执行 `operations verify-github --json`。只有实际执行身份在私有仓写入并回读同一条验收 Issue 后
  才确认权限。重复验收使用原单。403 表示 GitHub 拒绝当前操作，404 表示目标在当前身份不可访问或不存在；
  具体处理也参考返回的阶段与授权结果。定时任务有待发故障时尝试有限时和退避的自动发送，仍未送达的
  动作继续交给已授权的宿主原生 GitHub 工具。
- 每个故障使用持久故障键，先查目标仓同一标记，调用 `operations claim` 后按动作执行并回填
  `operations apply --input FILE`。只能执行 `can_write=true` 的新写入。对提交结果未知状态先回读原对象。
  回执包使用 `{"schema":"people-tracking-operations-receipt-v1","receipts":[...]}`。GitHub 项含
  `operation/incident_key/repository/repository_visibility/issue_number`（可见性填实际回读的 `private`）。
  飞书项含 `operation/incident_key/target_kind/target_id/message_id`。使用相应动作的真实值。
- `operations_feishu_alert` 只发送重要故障摘要，使用已配置且与正式报告分开的固定飞书目标。
  日常覆盖与审核明细保存在私有开发证据，不写入业务周报。消息附实际 Issue 引用（已取得时）。
- 独立监控可用时，在与主任务分开的既有监控中运行 `operations heartbeat-check --max-age-seconds N --json`，
  N 按原调度周期设定。主任务完成时记录其真实心跳，独立检查发现停跑后继续处理同一故障动作。
  GitHub 和飞书分别回填。报障不等待 GitHub 恢复。缺少独立检查时反馈停跑监控的待验状态。

验收的私有汇总包含版本、旧任务 ID 的脱敏引用、通过/失败/待验、下一次到期、需操作者处理的阻塞，以及证据位置。
实际人物、源链接、网页原文、凭证和原始错误只留在受控运行环境。
