# 本机验收与重新部署

## 先选执行范围

本机预验收在全新隔离目录进行。来源使用测试页、测试名单和本地 HTTP；可用模拟工具验证安装、调度契约、消息回执。开发者把两类证据分开标注。实际飞书 Base、生产调度、公开 origin 与真实飞书消息需要各自的线上证据。用户要求先做本机时，不发起飞书登录、登记、升级或投递。

## 安装包验收

1. 取得同版本 ZIP 和同名 `.zip.sha256`，在仅有下载资产的目录以 `sha256sum -c` 或 `shasum -a 256 -c` 核对。外部校验成功后再解压。
2. 进入解压目录，明确选 Python 3.12 或 3.11。先用 `python3.12 --version` 确认；若只有 3.11，把本节的 `python3.12` 替换成相应解释器。macOS 的裸 `python3` 可能是 3.9。运行 `python3.12 -B verify_release.py` 确认 `ok=true`，然后读 `AGENT_START_HERE.md`。
3. 运行 `python3.12 -B offline_self_test.py`，要求 `passed=total`、`synthetic_only=true`。它验证便携运行时与合成桥接。所有包内命令用 `-B`，保持解压目录可再次做完整性校验。
4. 验证安装流程时，为 `--home` 使用单独的新目录，并将配置根、状态根和测试工具都绑定到该目录。已有部署走 `--upgrade --doctor`、`--upgrade --dry-run`、`--upgrade --apply`，重载后执行安装结果的 `resume_argv`。本地模拟工具只能给出模拟回执。人工核对旧配置字节、名单/基线、报告游标、调度任务 ID、周期、时区、Agent 和消息目的地得以保留。只允许更新自己的宿主动作说明。

快速复跑单次全流程时，在外部校验并解压后执行 `python3.12 -B local_preflight.py --root /path/to/new-isolated-root`，ROOT 填一个尚不存在的路径。脚本使用模拟宿主与隔离运行时执行 manifest、doctor、dry-run、实际隔离安装、本机 HTTP 与两种缺证据反例。以 `preflight-result.json` 和分步骤 JSON 为准。真实部署时，即使 doctor 退出码为 0，也必须确认 `plan.ready_to_apply=true` 才能应用。

手工模拟安装时，用 `--home` 选隔离安装目录，用安装器的 `--config-root` 与 `--state-root` 明确指定运行根，并让 PATH 上的 OpenClaw/Lark 命令指向隔离模拟器。新版 launcher 默认绑定安装时的两个根。裸调用之前仍要核实实际路径来自本次安装；直接调用源码 CLI 或旧 launcher 时显式传两个根。源码环境已有的真实生产环境变量不用于模拟安装。

## 真链路本机 HTTP 回归

从项目源码执行时，使用该项目已有的 `.venv/bin/python` 和 `PYTHONPATH=src`。从隔离安装副本执行时用安装器返回的 launcher。每次以北京时间和独立标识准备新目录。标准输出必须重定向到目录外或由父进程捕获，CLI 初次打开的 ROOT 必须为空。

```bash
umask 077
stamp=$(TZ=Asia/Shanghai date '+%Y%m%dT%H%M%S%z')
run_dir=$(mktemp -d "$PWD/validation-${stamp}-XXXXXX")
people-tracking-feishu validation-profile smoke --root "$run_dir" \
  --subject-name '本机验收测试人' --json > "$run_dir.json"
```

保留命令退出码、JSON 输出、`validation-result.json`、`observations.jsonl` 和 `injections.jsonl`。下列结果应同时成立：

- `local_http_verified=true`；实际启动本机 HTTP server，观察器读取其响应。直接用内存 HTML 跑解析器只能作为另一个单元测试。
- 按顺序得到 `baseline, candidate, changed, candidate, changed, candidate, changed, unchanged, unchanged`。
- 当期、旧事实补录、日期未知、无变化四个场景通过。检查旧事实的原有日期仍在，未知日期保留为空，最后的无变化对照存在健康比较。
- result 的 `evidence_source=local`，生产任务与线上登记校验状态仍为 false。

## 缺线上证据的反例

用刚完成本机 smoke 的 ROOT 执行下列校验，记录命令实际返回。没有生产证据时，远端检查和严格对账均应提示未就绪；CLI 返回 incomplete（退出码 4），本机证据无法替代。

```bash
people-tracking-feishu validation-profile check --root "$run_dir" --evidence-source remote --json
people-tracking-feishu validation-profile reconcile --root "$run_dir" --json
```

目标飞书的实际验收见[控制主页契约](controlled-profile-validation.md)。升级成功不自动登记测试人或绑定其公开主页；已选定的控制来源与高频计划需有正确的目标名单回读。

## 交付给另一个 Agent 时

给出 ZIP、checksum、隔离输出位置和本文件入口。要求 Agent 只依据包内说明完成校验、离线自检、本机 HTTP 和远端未接入反例，保留机器可读证据。若提供旧版隔离配置/调度模拟器，再验收已有系统的升级续跑。只在设备实际加载过新版、名单与生产运行回执齐全时报告线上通过。
