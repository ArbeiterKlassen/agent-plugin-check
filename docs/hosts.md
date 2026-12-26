# 宿主发现与无人值守回归

[工作台](desktop.md) · [可扩展驱动](automation.md) · [真实宿主验收](compatibility.md) · [完整配置](../examples/drivers/hosts.toml)

先检查本机安装，再对核准的安装重复运行。每次执行都在独立临时配置里准备一长一短两条合成会话。默认每个宿主冷启动两次，每次打开长会话、切到短会话、返回长会话。个人工作区、账户和已安装的插件配置不作为测试输入。

| 驱动 | 实际运行的组件 | 通过需要满足的条件 | 仍需单独验证 |
|---|---|---|---|
| `dsh-web` | Windows DSH 安装包自带的 WebUI，使用 Edge 或指定的 Chromium 系浏览器 | 侧栏选中唯一目标，会话 ID、轮数和末条回复相符，逐页上翻并核对每轮问答，输入框为空且可编辑，刷新后仍可定位两条会话 | 原生 Electron 窗口、用户登录状态、个人插件加载 |
| `codex-stdio` | 本机 Codex 的 [app-server](https://developers.openai.com/codex/app-server/) | 临时配置生效，测试 MCP 工具注册，列表包含合成会话，回切后逐页核对每轮 ID 和内容 | 桌面侧栏、输入框、真实供应商、个人插件注册 |

## 首次操作

安装 Python 3.11 或更高版本。下面从受信任的源码目录运行。已安装基础 wheel 时，只需为 DSH 补装 `python -m pip install "playwright>=1.49,<2"`。浏览器也须已安装。

```powershell
python -m pip install ".[web]"
apcheck-hosts --show-paths --output reports/discovery-01
```

核对本机路径、来源、可执行文件摘要、驱动、测试范围和预算。`--show-paths` 仅把路径写入当前控制台，勿将此输出上传到公开日志。发现阶段不启动被测程序，Codex 版本此时显示为 `unknown`。确认安装可信后手动保留这一版的 `plan_sha256`。以下示例把已审阅的 64 位小写十六进制摘要存到变量中。

```powershell
$reviewed = Read-Host "Approved plan SHA-256"
apcheck-hosts --approve $reviewed --output reports/run-01
if ($LASTEXITCODE -ne 0) { throw "Host regression did not pass" }
apcheck-desktop --reports reports
```

重复运行时给出同一份配置、相同的 `--host` 筛选和此前核准的摘要，每次使用新目录。无人值守任务可从受控的 CI 配置读取该摘要。不要把现场发现的值直接传给 `--approve`。程序或配置升级后重新审核。只测一个宿主时，在**发现与执行两步**都加 `--host codex` 或 `--host dsh`。发现结果有多个安装时，用 `--host codex --executable 'C:\Trusted\Codex\codex.exe'` 明确选择单一文件。该选项与配置文件互斥。

## 可调项

复制[示例](../examples/drivers/hosts.toml)到仓库外，按本机实际位置修改。以下配置将回归规模缩小到一次。DSH 与 Codex 的命令参数由内置驱动设置，配置不接受额外启动命令。

```toml
hosts = ["dsh", "codex"]
cycles = 1
turns = 64
timeout_s = 180

[codex]
timeout_s = 240
```

使用 `apcheck-hosts --config local.toml --show-paths` 列计划，再使用 `apcheck-hosts --config local.toml --approve <摘要> --output reports/run-02`。只启用所需宿主。`--host` 只能在配置中缩小范围。

- `cycles` 为 1 至 10，默认 2。`turns` 为 32 至 512，默认 128，短会话固定 3 轮。`timeout_s` 为每个驱动进程的时限，15 至 3600 秒，默认 240。发现、前后文件检查和清理另计。各宿主可以覆盖全局预算。
- `executable` 和 DSH 的 `browser` 都是本地绝对文件路径。Windows 默认检查常见安装目录及 Codex 版本子目录，Unix 检查 `/usr/local/bin/codex`、`/usr/bin/codex` 和 `~/.local/bin/codex`。不遍历 PATH。发现多份安装或路径含重定向时请明确选择受信任的真实文件。
- `version` 精确匹配。DSH 读取展开安装包的元数据，Codex 在核准后调用 `--version`。已验证的 Windows 组合为 DSH 0.3.0-rc.3 中文 WebUI 和 Codex 0.180.0-alpha.5.1。其他版本的布局、选择器和 RPC 结构可能不同。
- `track` 可追加最多 32 个相对可执行文件所在目录的普通文件。摘要覆盖配置、选定路径和组件，包括解释器、驱动代码、宿主可执行文件、DSH 入口及顶层 WebUI 脚本样式、浏览器可执行文件和 Playwright 版本。系统依赖、完整浏览器和整棵依赖树未做穷举。发现、运行前和运行后比对可发现选定文件的变化。它不能验证软件来源或排除运行中临时替换。

## 回归如何工作

DSH 使用自带的 Electron Node 运行时及会话格式校验器生成临时压缩日志，在回环地址启动服务。浏览器使用全新配置，限制页面访问其他来源。脚本只观察输入框，不输入或发送消息。Codex 通过本地回环服务向临时会话提供固定回复，使用只读模式和专用的无操作 MCP 测试工具。测试会创建和恢复合成轮次。无需个人历史、云端密钥或在线模型。

DSH WebUI 会按需呈现较早的消息。每次冷启动后，驱动借助浏览器滚轮回到开头，核对已呈现的轮号、角色、问题和答复顺序，再回到末尾。短会话也要完整核对。切回长会话和刷新时复查当前载入的连续末段。如有变化，先看 `history` 阶段是否缺页，或核对新版 WebUI 是否更改了渲染结构。仅测试观察逻辑时，可以在安装了该 wheel 和 Playwright 的环境里从源码根目录运行 `python tests/browser_hosts.py --channel msedge`。合成页面测试不会启动 DSH。

程序只管理自己的进程树，在 Windows 使用 Job Object，在 Unix 使用进程组。临时用户目录、工作目录、配置和代理环境与日常会话分开。宿主仍具有当前系统账户的权限。仅执行已信任的软件。需要强制断网时，请使用限制外网的隔离测试机，保留回环访问。

## 判断结果

每个新输出目录包含 `hosts.json`（`apcheck.hosts/1`）和 `junit.xml`。路径、聊天正文及临时登录链接均不写入这两份报告。摘要和版本仍可能识别安装组合，分享前请审阅。工作台的“宿主回归”按驱动、范围和同一计划对照各次执行。

| 状态 | 退出码 | 含义 |
|---|---:|---|
| `planned` | 0 | 列出可用性，未执行。检查每行原因，JUnit 标为跳过。 |
| `pass` | 0 | 选择的驱动均完成指定轮数。 |
| `incomplete` | 1 | 有宿主不可用或被跳过，其余未失败。 |
| `fail` | 1 | 至少一项失败，例如摘要变化、历史不一致或清理失败。 |
| 参数或文件错误 | 2 | 检查配置和输出目录。请勿使用未完整写出的报告。 |

CI 同时检查退出码与 `status == "pass"`，不要用 JUnit 的零失败数推断执行完成。`phase`、`reason` 和 `completed_cycles` 分别指出最后阶段、原因和已完成的冷启动次数。`plan-changed` 需要重新审阅，`multiple-installations` 需要明确路径，`missing-dependency` 先检查浏览器与 Playwright。Windows 若在启动阶段因临时目录不可写而失败，可为当前进程设置独立、可写、限制其他用户访问的本机 `TMPDIR`，避免改动系统权限。`cleanup-failed` 要先检查残留临时目录及进程。

真实插件发布前，另用受控环境里的目标安装进行实际长会话恢复，并按[验签流程](attest.md)核对原始证据。此处的 JSON 与 JUnit 不可代替签名凭据。
