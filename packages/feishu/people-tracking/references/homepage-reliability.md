# Homepage 可靠性

## 问题来源

Homepage 异常分成六类，不能统一写成“来源不可用”：

| 类别 | 常见现象 | 处理 |
| --- | --- | --- |
| URL 失效或迁移 | 404、非 `www` 无 DNS、旧路径、停放域名 | 核验 canonical；`replace` 新来源并软退役旧来源 |
| 访问受限 | 403、WAF、Cloudflare、HTTP 200 CAPTCHA/authwall | 保留旧基线；不重试、不登录；登记匿名公开 fallback |
| 传输抖动 | timeout、EOF、reset、DNS 暂时失败、502/503/504 | 最多重试一次，稳定退避；仍失败则记录暂时不可达 |
| TLS 配置 | 过期、hostname mismatch、漏中间证书、旧 cipher | 不关闭验证；换安全来源，只有 exact-host cipher 兼容可进代码 |
| 可访问但无正文 | React/Notion 壳、meta refresh、正文藏在 inline data | 使用已登记静态页、raw HTML 或严格静态 projection；不执行 JS |
| 解析或比较噪声 | HTTP 200 零条目、`www` ID 迁移、Privacy 页脚、旧 304 候选 | 严格质量门；当前比较器重验；不推进假候选 |

## 来源路由

在配置顶层维护 `source_routes[]`。每项以 exact `url` 定位现有来源：

```json
{
  "source_routes": [
    {
      "action": "configure",
      "url": "https://example.org/profile",
      "alternate_routes": [
        {"route": "raw_html", "url": "https://raw.githubusercontent.com/example/site/main/index.html"}
      ],
      "curation_note": "原入口偶发 503；使用本人仓库静态镜像"
    },
    {
      "action": "replace",
      "url": "https://old.example.org/person",
      "replacement_url": "https://www.example.edu/people/person/",
      "curation_note": "学校 canonical 已迁移并有身份回链"
    }
  ]
}
```

允许的路由字段是 `preferred_route`、`alternate_routes`、`alternate_urls`、
`follow_meta_refresh`、`wordpress_endpoint` 和 `site_name`。URL 必须是匿名公开
HTTP(S)，不得含 credentials、token query、私网/本机 host 或非 80/443 端口。

先运行 `source-routes --json` 检查 exact match、动作与安全校验，再运行
`source-routes --apply --json`。`replace` 与 `soft_retire` 必须有 `curation_note`；所有动作均保留
旧来源、观察、候选和基线。

备用路由按配置顺序尝试。候选只有在传输、身份、正文质量与可比性通过后才会被采用；
空壳、错人或残缺页会继续尝试下一个已配置地址。同一人物的完整静态 HTML 直读与备用
路由可以继续对比可靠基线，JSON 投影和其他局部视野仍作为显式的迁移重建基线处理。
成功路由不会自行改写现有优先顺序。配置变更后需应用路由，再做有界复查。

一次请求遇到 HTTP 429 后，本轮跳过同一站点的备用地址。已经登记在独立站点的公开来源仍可尝试。对有多个正文表示的主页，读取使用完整内容，避免备用地址的条件请求标记被拿到原站确认旧正文。未发送条件请求却收到 304 时保留基线并继续合格的登记路由。每条主页观察的运行证据包含有序的路由类型、状态码和结果码，不包含地址、网页内容和请求头。路由读回后仍走原来的人物身份及内容比较门。

## 严格复扫

每个批次默认执行周中网络恢复：DNS/代理解析错误先限频刷新本机 resolver 缓存，再重试
原固定 URL。缓存刷新仅使用固定无提权 OS 命令，结果需健康解析验证；无法处理的配置问题
进入开发者队列，不猜测系统 DNS、代理或新 URL。DNS 故障仅提前 next_check_at 并保留原
基线、候选和健康计数；连续五个域名失败时停止该轮后续访问。暂时传输失败在有界重试后
也进入持久恢复队列，五轮耗尽转 needs_attention。调度每 15 分钟检查到期恢复任务，不受
常规每周扫描间隔限制；禁用来源、Scholar 限额、429/证书/authwall 安全边界继续生效。

```bash
python3 scripts/skill_entry.py scan --force-all --force-full-fetch \
  --source-kind homepage --homepage-retries 1 \
  --homepage-backoff-seconds 1.0 --max-error-rate 0.10 --json
```

验收同时检查：全部已启用 Homepage 已计划且已观察；正文抓取 planned 与 attempted 一致；
失败按 blocked、gone、rate_limited、transport_error、degraded、binding review/conflict 分类；错误率
不超过门限；失败来源的旧 baseline 未改变；首次成功只标 baseline。任一项不满足时不得宣称
“严格复扫成功”，并把诊断写入开发者报告。自动调度还有名单、扫描校验及事实审核的交付门。

查看开发者 debug 的按来源类型覆盖时，分别核对当前启用、窗口内应查、实际尝试、健康可比较、
候选、待审及抑制。失败或延后的来源还要核对健康状态、原因和下次到期。扫描错误率的分母是
实际尝试来源；必须另看覆盖分母才能知道是否漏扫。
