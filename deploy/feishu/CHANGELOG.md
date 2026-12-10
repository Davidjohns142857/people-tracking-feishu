# Changelog

## 0.11.0-portable.6

- 适配现有 Grokbot 定时宿主，升级保留配置、名单、SQLite、审核、报告游标和定时任务。
- 一次发起控制主页创业、任职及无变化验收，按远端正文哈希、真实运行和事实审核记录续证。
- 公开搜索和原文读取提供可校验的备用路径回执；搜索或主页未读到仍显示覆盖缺口。
- 脱敏运维故障写入私有 GitHub Issues，关键故障单独通知私有飞书目标。

## 0.11.0-portable.5

- 周报冻结前补查职业检索尾段，按实际覆盖截止继续分批并补进新符合条件的人。有效的既有请求继续回填。搜索未完成时保留覆盖缺口，限制对其他已批准事实的等待。
- 职业日期按部署时区校验。核实的事实可按月份或未知生效日表述，区分可信公开披露和系统观察。组织标签变化须结合身份锚点与履历核实。
- 开发者回执与只读导出区分各来源的计划、尝试、失败、初建基线和健康比较，单渠道缺口可独立检查。

## 0.11.0-portable.4

- 在已有可靠基线上，明确的融资、并购、产品和开源版本发布、荣誉、学位、专利及学术服务状态可按单条提前送审。同页其他条目继续变化时，已识别的事实保留原送审记录。
- 部分有具体内容但状态不明确的条目，在两次可用观察中重现后独立送审，保留首次观察时间。身份异常、单纯移除和首次基线仍经原有保护。
- 审核卡提供前后摘录、对象、阶段和有限的同人同类记录。Agent 核实人物与事件的关系、日期精度和重复覆盖。默认周报把已核实融资和并购放在优先职业动态之后，具体发布仍走既有审核。
- 以上能力读取现有跟踪来源。职业周搜继续补查创业与工作动态，独立的 GitHub Releases 轮询不在本版范围。

## 0.11.0-portable.3

- 高价值论文状态以事实粒度提前送审，保留变更片段与结构化前后值。未知日期和需人工补充证据的事实仍经过标准审核。
- 可选的会议窗口只读取显式配置的官方来源，按名单有界加密主页检查，核实结果进入正常审核。
- 公开备用主页通过健康、身份和完整性检查后才参与比较。完整 HTML 路由切换继续比对，同步保留原有保护。
- 增加单源控制页扫描、逐次抓取版本与正文指纹回执及跨版本对账。开发者回执区分计划、访问和可比较覆盖。
- 安装包说明包含离线验收与线上验收的分别操作步骤。

## 0.11.0-portable.2 — 2026-11-24

- 已有启用配置自动走原位升级，兼容性检查使用生产数据库的隔离副本。
- 升级后恢复既有运行模式、名单和调度。只刷新原 OpenClaw 任务的动作处理说明，先发送或保存简短 debug 回执。

## 0.11.0-portable.1 — 2026-11-23

- 增加每周职业动态发现：宿主Agent使用已有公开搜索工具处理过去365天有活动证据的
  活跃人物，分批核实创立/加入初创公司、职位与任职单位；精确请求绑定、持久进度及跨周
  事实去重，合格发现进入既有事实审核，不直接发布。搜索未完成不阻断其他已批准事实。
- 区分事件、公告与观察时间，历史事实新发现不冒充本周发生；职业变化交由执行Agent
  判断，不以字符相似度替代任职含义。用户报告只含事实和必要日期边界，诊断独立输出。
- 到期来源按逐源调度继续检查，保留Scholar预算、来源安全门、身份与Agent裁定约束。
- 增加显式测试身份控制主页：真实本地HTTP验证、持久注入与时限检查、独立生产发布和
  runner回执；本地通过不冒称目标飞书名单或生产调度已通过。
- Release随包提供两个仅依赖标准库的只读审计脚本：匿名覆盖漏斗与具体发现证据；不导入
  runtime、不迁移、不联网、不改变数据库，输出拒绝覆盖原文件。
- 升级需安装新版本并重载Skill/runtime，核对已有OpenClaw automation可消费
  `execution_agent_career_search`，不得重复注册作业。此记录不代表已创建tag或上线验收。

## 0.10.0-portable.1 — 2026-10-20

- 默认周报增加最终宿主 Agent 编排：优先突出创立/加入初创公司等 Top10 非论文变化，
  论文按人物紧凑单列并备注有证据的奖项，其余改动按重要性排序。
- 完整报告先创建独立文档，聊天消息最后引用真实 URL；预留长度保证链接完整，
  消息回执必须匹配冻结 hash，成功后才推进游标。
- 每批自动诊断 DNS/代理/临时传输故障、限频刷新本机 DNS 缓存、有界重抓与持久退避；
  周中调度提前处理，五轮耗尽转开发者处理。DNS 故障保留健康计数和确认/候选基线，
  跨域名故障熔断后只延期未请求来源。
- 保持名单、启停、Scholar 预算/circuit、TLS、SSRF 和宿主 Agent 审核门。

## 0.9.0-portable.1 — 2026-09-04

- 现有飞书 Base 成为名单事实源与审核工作台：保留 record_id/version hash，完整分页后才判定
  removed，删除只做 tombstone，恢复复用历史，普通编辑只处理受影响记录。
- 修复 Mono 复数字段映射，并为 People/Sources 写入加入 schema discovery、read-before-write、
  人工/机器字段所有权和单表兼容；缺少的机器管理列安全增补，人工列不改名、不删除、不覆盖。
- 增加 charset 严格解码、U+FFFD/异常年份/arXiv 年份交叉验证、same→same 抑制、稳定 ID
  可解释 diff 和 parser anomaly 隔离；解析失败不推进候选或 baseline。
- Scholar 采用固定周内相位、小批请求预算和持久 host circuit；429/Retry-After 会停止当轮余下
  请求，跨重启等待，恢复后先做 canary。
- 用户报告与开发者报告使用独立事件账本、窗口、幂等键和游标。用户报告只列具体的重要人员
  变化；错误、覆盖率、429、待审核和修复状态只进入单独开发者报告。
- 删除 DeepSeek 运行路径和发布包依赖。所有拟进入用户报告的变化都以
  `people-tracking-agent-review-v1` 交给执行 Skill 的宿主 Agent，用自身 token 最终裁定；决定绑定
  review_snapshot_id/request_id/evidence_hash，拒绝空批、缺项、局部重放和混合快照，以配置上限
  拆分持久顺序批次并整批事务写入；defer 终结当前证据而不留下悬空 pending 事件。
- OpenClaw 无人值守调度改为隔离宿主 Agent automation，由 Agent 循环消费 source/master/review/
  delivery bridge；名单 checkpoint 绑定来源 bridge 身份且租期短于 15 分钟 tick，只允许同一工作流
  立即续跑，未完成总表回写时用户报告 fail closed。
- 总表写入先完成整批 schema/记录预检，再只更新机器字段并逐条回读；短时 live pre-read 有明确 TTL，
  避免进程间沿用陈旧快照。离线发布自测覆盖 Agent 裁定、双报告和权威 Base 的人工字段保护。
- 新增职位、任职单位、论文录用和重要奖项等优先建议发布；纯 UI/字符排版、same→same、异常年份、
  页面移除及年级自然递增等在生成审核包前即抑制。

## 0.8.1-portable.1 — 2026-08-19

- 修复本机 loopback proxy 使用 RFC 2544 Fake-IP DNS 时被公网 URL 安全门误拦截的问题；只允许 `198.18.0.0/15` 全量解析且目标域名未 bypass、匹配代理确为 loopback 的组合，普通私网与非 loopback 代理仍拒绝。
- LinkedIn HTTP 999、authwall/CAPTCHA 和 blocked-canary fallback 现在归类为匿名访问受限而非传输未知，旧基线继续受保护且不得据此推断离职。
- 隔离 `production` 与 `acceptance`/`validation` run：验收不再推进正式 baseline 或候选确认，同一 run 也不能重复计数。
- run 失败与部分失败现在有独立状态和错误审计；CLI 在 partial 时返回非零退出码。
- 主 URL 与每次 redirect 都执行公网 URL/DNS/IP 安全门；拒绝私网、凭据、token query、异常端口和超大响应。
- HTTP 200 SPA 空壳可转入已登记 fallback，软退役 source 不再被扫描，Homepage 功能 query 被保留且跟踪 query 被移除。
- Bridge 必须带一次性 nonce、预期 source refs 和绑定 action/payload 的请求哈希；错误记录容器、缺项或裸 `all_ok=true` 不再能让 bootstrap 误报 ready。
- 人工维护字段冲突时保留原值；严格扫描 0/0 失败；schedule 真正消费 hourly/daily/weekly cadence 并同步可见总库。
- 安装中途失败会如实报告已变更路径并尝试回滚；rollback 可重复调用且不会再次移走已恢复目标。
- Skill 入口禁写包内 bytecode；发布校验拒绝派生缓存和超出完整内容扫描上限的文件。安装顺序为包外 checksum 成功后才解压，再做包内 manifest 校验、doctor 与安装。

## 0.8.0-portable.1 — 2026-08-10

- 同步 8 月 10 日抓取内核：识别 HTTP 200 CAPTCHA/WAF、JS 空壳和零条目页面，失败不覆盖旧基线。
- 保留有意义的 `www`，清除页脚与 URL ID 迁移造成的虚假候选，并在 304 时用当前比较器重验旧候选。
- 新增周期性正文抓取、独立 `--force-full-fetch`、Homepage 最多一次瞬时故障重试及覆盖/错误率指标。
- 新增 exact `source_routes[]`，支持安全公开 fallback、软退役和替换；历史来源、观察、候选与基线不删除。
- 新增 Hugging Face public API、raw HTML、Westlake 静态 inline projection 和 exact-host CUHK TLS 兼容；不登录、不读 Cookie、不执行 JavaScript、不关闭证书验证。
- 严格扫描同时验收 enabled/planned/attempted/full-fetch 覆盖，失败返回非零退出码；meta refresh 重新执行公开 URL 安全校验，致命 TLS 协议错误不做无效重试。
- 版本改由根目录 `VERSION` 单一来源控制，release verifier 同时核对版本、manifest、文件哈希、secret 与本机路径。

## 0.7.0-portable.2 — 2026-08-04

- 双运行时便携安装、一次性 onboarding、可恢复 bootstrap、飞书 Base/Docs/消息桥、调度和离线合成验收。
