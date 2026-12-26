# 宿主回归与兼容矩阵

## 发布流程

在独立、只读的发布目录扫描。下面假设插件在 `dist/sample` 下，清单版本为 `1.0.0`。报告和证据应放在发布目录外。

```sh
apcheck dist/sample --fingerprint -o reports/identity
apcheck dist/sample --host-evidence evidence/host.json -o reports/review
apcheck dist/sample --host-evidence evidence/host.json --require-host dsh@0.4.2 --max-evidence-days 14 -o reports/gate
```

1. 从 `reports/identity/report.json` 的 `inventory` 取 `name`、`version`、`artifact_sha256`。名称包含扫描来源，例如 `local/sample`。使用同一来源复验。归档文件的目标名可能与解包目录不同。
2. 由独立记录器在已加载这份产物的真实桌面宿主上采集。保留宿主日志和回滚点，证据文件只放下方白名单字段。先核对安装产物和版本，再记录现有长会话、关闭并冷启动宿主、恢复历史、等待工具注册完成，切换到另一条会话后切回。两次都核对侧栏、历史、末条回复和输入框。可输入后撤销，勿发送验证消息。
3. 先用第二条命令预览矩阵。第三条命令强制所有插件目标满足指定宿主，可重复 `--require-host` 指定其他版本。不同插件支持的宿主不同时分批运行。只有 `--require-host` 且无证据时也会对每个目标报缺证。

以上命令处理无签名的 schema 1 记录，仅检查内容和一致性。发布流程需要认证来源时，使用[签名采集与独立验签](attest.md)。CI 应由受保护的作业配置密钥、宿主摘要和验收策略。PR 内附的样例只能用于解析器测试。检查器不会执行证据中的任何代码。手动启用动态套件属于独立操作。

## 证据格式

下例为**模拟数据**，摘要均为占位值，无法通过实机门禁。每次测试须由记录器根据实际观察值生成全新记录。

```json
{
  "schema": 1,
  "records": [
    {
      "target": "local/sample",
      "plugin_version": "1.0.0",
      "artifact_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "host": "dsh",
      "host_version": "0.4.2",
      "source": "simulated",
      "observed_at": "2025-01-01T10:00:00Z",
      "checks": {
        "cold_start": true,
        "plugin_loaded": true,
        "tools_ready": true,
        "long_history": true,
        "history_loaded": true,
        "sidebar_present": true,
        "input_editable": true,
        "no_message": true,
        "no_errors": true
      },
      "trace": {
        "process_before": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "process_after": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
        "away_thread": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
        "before": {
          "thread": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
          "last": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
          "turns": 240
        },
        "loaded": {
          "thread": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
          "last": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
          "turns": 240
        },
        "returned": {
          "thread": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
          "last": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
          "turns": 240
        }
      }
    }
  ]
}
```

- 文件为 UTF-8 JSON，最多 2 MiB、1024 条。禁止重复键、未知字段、未扫描的目标和重复的目标与宿主版本组合。`schema` 是整数 1。每条记录除 `trace` 外均必填。宿主名 `host` 符合 `[a-z][a-z0-9_-]{0,47}`，两个版本号符合 `[A-Za-z0-9][A-Za-z0-9._+~-]{0,59}`。时间精确到秒，UTC，以 Z 结尾，不得在未来。
- `source` 取 `recorded`、`manual` 或 `simulated`，分别表示外部实机记录、人工声明或模拟。九个布尔值必须逐项填写。缺少工具或 UI 观察能力时应记为人工声明、明确记录失败或暂缺此记录，不能推断通过。长会话阈值由记录方制定并留存，平台只核验 `long_history` 和轮数一致性。
- 每个摘要须为非全零的 64 位小写十六进制。建议每次使用单独的随机密钥，对进程身份（PID 和启动时间）、会话 ID、末条回复分别计算 HMAC-SHA256。同一轮内同类数据使用相同规范化方式与密钥。不要写入原文、路径、原始 ID 或密钥。报告省略全部轨迹。
- `before`、`loaded`、`returned` 分别表示退出前、冷启恢复后、回切后。三个快照需完全一致，`turns` 为正整数且小于 2^53。`away_thread` 须不同于原会话，两个进程身份必须不同。

## 采集命令

使用独立 Python 进程，让受信任的 UI 驱动将观察结果逐行写入标准输入。采集器不启动或退出宿主，不向会话发送消息。可通过应用接口或本机辅助功能读取控件。

```sh
python -m apcheck.collector ./plugin --host dsh@0.4.2 --exe /path/to/host --electron /path/to/resources --min-turns 100 --out evidence/run.json
```

选择实际的宿主主进程和精确的安装清单版本。Electron 宿主加上相邻的 resources 路径，可逐阶段复核清单。版本标签不能仅凭窗口中插件的文本推断。采集前后不得修改被测目录。禁用会将标准输入记录到日志的中间工具。外部控制器负责超时与退出，失去 UI 观察能力时关闭输入管道。禁止为缺失的观测填写成功。

采集器在标准错误输出 `ready 阶段名`，一次读取一行 UTF-8 JSON，最多 1 MiB。必须依次完成以下步骤。

| 阶段 | 采样及字段 |
|---|---|
| before | 退出前读取 phase、pid、thread、last、turns、sidebar_present、input_editable、no_errors |
| loaded | 旧进程退出并冷启，新进程加载完毕后再次读取上述字段 |
| away | 切到另一条已存会话后只提交 phase、pid、thread |
| returned | 从侧栏切回，重复 before 的字段，另加 plugin_loaded、tools_ready、no_message |

phase 为表中英文阶段名。用同步的布尔观察记录控件和工具状态，不能用字符串代替。thread 与 last 可使用同一次采集中稳定的不可逆标签，避免传递会话原文。采集器再用临时密钥计算摘要。脚本会检查进程路径、启动时间、旧进程退出、会话和末条可见回复一致性、插件版本和产物摘要。权限异常、管道中断或顺序错误生成不通过的记录。预检或写入失败时没有可交付证据。输出路径必须全新。通过为退出码 0，实测失败为 1，参数或文件错误为 2。

[DSH 中文辅助功能适配器](../integrations/dsh-observation.mjs) 在一次运行内复用同一个 `dshObserver()` 返回的函数，传入当前的可访问性树、阶段名和进程号。适配器只提取已完成回复的可见文本节点，忽略折叠内容、附件和图片。控件命名或布局变化时要先重新核对。返回阶段的三个附加检查由驱动依据实测另外提供。未提供自动操作客户端的权限或插件签名认证。

## 可信采集器接入

在独立于宿主的本机 Python 测试进程中创建 `apcheck.trace.RecoveryTrace()`。同一轮依次调用下列方法，参数从实际宿主读取。

| 阶段 | 方法 |
|---|---|
| 退出前 | `before(pid, thread, last, turns)` |
| 冷启并恢复 | `loaded(pid, thread, last, turns)` |
| 切到另一条会话 | `away(pid, thread)` |
| 切回原会话 | `returned(pid, thread, last, turns)` 返回可写入 trace 的字典 |

传桌面宿主主进程 PID、会话 ID、末条回复和轮数。不要将原始参数放进命令行、环境变量或日志。辅助类读取 PID 的创建时间，以临时随机密钥生成各类摘要，完成后释放密钥引用。它不读聊天数据库、不判断 UI 状态，也不生成 `recorded` 声明。采集器须另行确认旧进程已退出、插件加载和九项检查的真实结果。发生异常或宿主中途更换时不可补造缺失步骤。重复使用同一进程或会话未切换会在验收时失败。

## 判定与 CI

兼容矩阵另含 `authentication`。值为 `verified` 表示公钥、批次和宿主程序摘要验证成功，`unsigned` 表示未验签，`missing` 表示无对应记录。旧报告缺少此字段时不能视为已验签。验收方可以额外传 `--min-recorded-turns N` 检查实际轮数，独立于采集阶段的 `--min-turns`。签名通过后仍需复核版本、产物摘要、时间和各项实机检查。

`report.json` 的 `compatibility` 每行列出 `target`、`host`、`host_version`、本次扫描的 `plugin_version` 与 `artifact_sha256`、`source`、`observed_at`、`required`、`status`、`reason`。同一批最多要求 32 个宿主版本，目标和要求的笛卡尔积最多 4096 行。计划任务、Electron 入口、更新日志和自动发现的技能不作为插件行。

| 状态 | 所需处理 |
|---|---|
| `missing` | 未提交该目标与宿主版本的观察，来源显示 `none` |
| `mismatch` | 更新插件版本或产物后重新采集 |
| `fail` | 存在失败检查或实机轨迹矛盾，保留日志，启停对照，必要时回滚并复验 |
| `unverified` | 仅有人工或模拟声明、缺轨迹或超出可选有效期 |
| `pass` | 提交的外部实机记录满足版本、摘要、检查与轨迹要求，来源真实性仍依赖记录方 |

未指定 `--require-host` 时矩阵仅供复核。必需行未通过时写入 `HOST.MISSING`、`HOST.MISMATCH`、`HOST.FAIL` 或 `HOST.UNVERIFIED` 错误。无法完整计算要求的产物摘要会报 `HOST.ARTIFACT`。这些错误不接受基线 `--gate new` 和忽略规则豁免。`--max-evidence-days` 要求同时提供证据，允许 1 到 36500 天，省略时不限制历史记录的年龄。

退出码 0 表示没有阻断项，1 表示有阻断项，2 表示参数或输入有误。调用方须检查本次退出码，不能将遗留的报告当作本次结果。

Python 接口从 `apcheck.compatibility` 导入 `Compatibility`，以 `Compatibility.load(path, ["dsh@0.4.2"], 14)` 构造检查配置，再传给 `assess(targets, compatibility=config)`。单独取摘要可用 `assess(targets, fingerprint=True)`。

## 产物边界

默认静态检查沿用原读取范围。显式请求上述证据、门禁或摘要时才遍历完整发布树，含静态规则跳过的资产、依赖和隐藏文件。请勿直接传入带私有数据或工作缓存的大仓库。清单的版本优先级依次为 `.codex-plugin/plugin.json`、`dsh-plugin.json`、`package.json`。缺少可比较的版本时无法通过门禁。

摘要使用 `apcheck-tree-v1` 加一个 NUL 字节为前缀，按相对路径排序。逐文件追加 UTF-8 路径字节数（4 字节大端）、路径字节（用 / 分隔）和 32 字节文件 SHA-256，最后对整体计算 SHA-256。归档使用安全解包后扫描的根目录，摘要不覆盖压缩容器、文件权限、时间或空目录。目录不能为空。树内链接、重解析点、特殊文件、读取失败和检测到的中途变更均阻断绑定。上限 128 MiB、8000 个文件（可由策略进一步收紧）、文件数上限两倍的目录项和 48 层相对路径。归档还要满足原解包限制。检查不能替代文件系统快照，建议发布期间冻结目录。
