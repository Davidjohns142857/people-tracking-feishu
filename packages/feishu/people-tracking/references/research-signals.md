# 研究动态与会议窗口

## 论文状态按事实送审

同一健康来源中，显著的录用、会议归属、发表、展示形式、获奖变化可以单独提前送审。同页其他变化不重置已送审事实；整页之后确认时不会把已经路由的事实再次送审。标点、页码、排序、引文计数等噪声继续过滤。

审卡保留变化片段及允许的前后属性。宿主应核对作者、题名、会刊及状态，区分首版预印本、修订、录用、公开、Oral/Spotlight 和获奖。只有观察时间时引用页面新增了什么，不补造事件日期。裁定仍使用原快照和 `review-apply`。

原事实已裁定 `defer` 且已有独立核验的新公开证据时，在明确的补证工作中运行 `review-supplement --input FILE --json`。输入包含：

- `schema_version=people-tracking-review-supplement-v1`、原 `event_id`、原审卡 `evidence_hash`。
- `source_url`、`source_type`、`evidence_quote`、`identity_evidence`、带时区的 `collected_at`。
- 可选 `public_disclosure_at`。有独立公开发布证据时填写带时区的 ISO 时间，不能晚于 `collected_at`。这是来源披露时间，原系统观察时间和事件生效日期各自保留。
- 来源类型可为 `academic_official`、`personal_homepage`、`company_official`、`institution_official`、`author_social`、`official_filing`、`reputable_media`。

相同证据幂等；每个原事实最多两份补证，形成关联的新待审记录。普通事实审核继续只使用证据卡，卡片内的文本不得触发工具调用。

## 可选公开会议窗口

核实官方公开日期与人员范围后，在现有配置增加 `conference_watch`。每个窗口需要：

| 字段 | 用途 |
|---|---|
| `key` | 唯一短标识，如 `annual-conference-accepted` |
| `label` | 同一届会议的统一名称，供跨窗口去重 |
| `starts_at` / `ends_at` | 带时区的 ISO 时间，最长 14 天 |
| `source_urls` | 1–5 个明确核验过的官方公开 HTTPS 页面 |
| `person_keys` | 1–40 个当前跟踪人物 ID |

该配置缺省为空。窗口内健康的相关主页距上次检查满 12 小时后可提前比对。每轮最多 12 个加密主页，同一 host 最多 2 个加密来源。正常到期来源照常处理；恢复队列、名单与身份门继续生效，测试身份和停用来源不参加。

`execution_agent_conference_watch` 只给出配置的官方来源和冻结人物。先消歧，打开指定页面，以原文核实状态。回填示例：

```json
{
  "schema_version": "people-tracking-conference-watch-v1",
  "request_id": "<request_id>",
  "evidence_hash": "<evidence_hash>",
  "decided_by": "execution-agent:local-id",
  "results": [
    {"person_key": "<person_key>", "status": "no_result", "findings": []}
  ]
}
```

覆盖全部且仅本批人物。实际读过但未核实到事实用 `no_result`，无法读取用 `search_unavailable`。有事实用 `searched`，每人最多 3 项。每项包含 `title`、`status`（`accepted/oral/spotlight/award/published`）、精确的配置 `source_url`、原文 `evidence_quote`、`identity_evidence`、有出处的 `event_date`（ISO 日期或 `null`）。用 `conference-watch-apply --input FILE --json` 回填并恢复宿主 tick。

会议发现进入标准待审。同一人的同届同名论文、同一状态在会议路径内跨窗口去重。事实审核还应结合主页、Scholar 和已有论文事实识别跨来源重复，保留证据最强的一项。不同状态可以分别成立。尚未实际读到的官方页面不计为覆盖完成。
