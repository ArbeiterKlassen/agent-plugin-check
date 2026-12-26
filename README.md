# Agent Plugin Check 0.8.0

[宿主回归](docs/hosts.md)可以发现本机安装，按核准的计划在 DSH WebUI 和 Codex app-server 里反复恢复合成长会话。`apcheck-hosts --show-paths` 只检查安装文件。执行结果可在[验收工作台](docs/desktop.md)查看，也可交给 CI 读取 JUnit。要接入自己的 UI 控制器，请看[跨宿主自动化](docs/automation.md)。

[离线手册](docs/index.html) · [验收工作台](docs/desktop.md) · [性能基准](docs/benchmark.md) · [签名验收](docs/attest.md) · [SDK 示例](examples/sdk/README.md)

Local acceptance testing for agent plugins, skills and stdio MCP servers. Python 3.11+. The dashboard and rule explanations are in Chinese.

插件升级前后，可以用同一批样本检查安装包、技能说明、工具清单和运行成本。先跑静态检查，确认测试命令可信后再执行动态验收。默认不启动被测插件。

## 五分钟上手

安装后可运行 `apcheck-workbench` 选择本地报告，按版本比较结果并导出处理计划。团队可以用 [TOML 规则](docs/rules.md) 复用检查项。需要独立验收端核销一次冷启动实测时，参见[回切凭据](docs/recovery.md)。

使用 Python 3.11 及以上版本和独立环境。在解压后的源码包或仓库根目录执行以下命令。示例与离线手册随源码提供。仅安装 wheel 时，将 `examples/echo` 换成本机插件目录。

```sh
python -m pip install .
apcheck --version
apcheck examples/echo -o reports/static
apcheck-desktop --reports reports
```

工作台在默认浏览器中打开，可查看多份报告。链接含本机临时访问凭据，请勿分享。按 Ctrl+C 退出服务。也可直接用浏览器打开 `reports/static/index.html` 阅读[离线报告](docs/dashboard.md)。

需要验证工具调用时，先审查[测试套件](examples/suite.toml)及其调用的程序，再运行下列命令。`--execute` 会用当前账户执行测试代码。

```sh
apcheck examples/echo --suite examples/suite.toml --execute -o reports/trial
apcheck examples/echo --suite examples/suite.toml --execute --baseline reports/trial/report.json --gate new -o reports/next
```

打开 `reports/trial/index.html`。离线页面可以搜索、切换检查对象和动态测试。每次运行还会写出 `report.json`、`report.sarif` 和 `junit.xml`。建议每次使用单独输出目录，包括 CI 的临时目录。输出中的文件名、插件名及手工填写的豁免理由可能含私有信息。

## 升级前后的核验

| 问题 | 方法 | 结论边界 |
| --- | --- | --- |
| 重复启动和并发调用会失败吗 | [稳定性测试](docs/soak.md) | 只覆盖指定的轮数、时长、进程与输入 |
| 新版是否变慢 | [性能基准](docs/benchmark.md) | 固定环境、套件和输入，按独立策略比较两批样本。样本不足或环境不符时不作通过判定 |
| 对话能在冷启动后恢复吗 | [采集宿主证据](docs/compatibility.md#采集命令) | 实际打开长会话，切换并返回，核对侧栏、历史和输入。合成测试无法代替此步骤 |
| 怎样核对采集来源 | [独立验签](docs/attest.md) | 使用预先配置的公钥、宿主摘要与批次验证原始记录，仍须信任采集环境 |

发布检查使用 `--require-host 宿主@版本`。仅提供 `--host-evidence` 时可浏览[兼容矩阵](docs/compatibility.md)，未要求的宿主不会阻塞发布。

## 宿主维护

Windows 上先只读检查 DSH，再单独回放历史日志。两份报告分别回答当前入口是否完整，以及上次更新在哪一步失败。

```powershell
$resources = Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness\resources'
apcheck --electron $resources --dsh-tasks -o reports/host
apcheck --update-log .\dsh-update.log -o reports/incident
```

执行升级前请看[维护保护与恢复](docs/maintenance.md)。0.2.0 增加了跨进程互斥、批次防重放、逐步入口检查和失败挂起。普通套件也会先检查静态阻塞项。平台无法约束直接运行的外部脚本。

## 选择输入

```sh
apcheck ./my-plugin ./my-build.tgz ./skills.zip -o reports/release
apcheck --codex ~/.codex --dsh ~/.dsh/profiles/desktop --skills ~/.dsh/skills -o reports/hosts
apcheck ./my-plugin --policy examples/policy.toml --gate review -o reports/strict
```

- 可传多个不同名称的目录或发布包。支持 npm 的 tgz、tar.gz 与 ZIP。发布包暂存到独立临时目录，拒绝链接、重复成员和越界名称，压缩前后分别限制 128 MiB。目录不需要打包。
- `--codex` 查找缓存中的 `.codex-plugin/plugin.json` 及个人技能。版本目录用于盘点，无法证明宿主已启用。若有独立 `.agents/skills` 可另加 `--skills`。
- `--dsh` 读取指定 profile 的直接依赖，区分是否出现在 dsh.profile.bundles。外部链接仅提示。要检查指向的工作副本，可显式传入该目录。
- 技能目录可以重复传入。多个顶层路径同名时，Python API 的 Target.name 可指定稳定标识。基线比较要求标识相同。
- 对于发布包，建议先运行 `npm pack --ignore-scripts` 再检查实际产物。对必须构建的项目，先在可信环境中完成构建。

## 判断是否通过

| 策略 | 阻塞条件 |
| --- | --- |
| error（默认） | 任意错误、动态测试失败或基线中的对象缺席 |
| review | 额外阻塞未豁免的复核项 |
| new | 仅阻塞新增错误，以及所有运行失败、扫描范围错误。需要基线 |

退出码 0 表示符合所选策略，1 表示有阻塞项，2 表示调用或配置错误。静态通过只覆盖实际扫描部分。超大脚本、外部链接、动态导入、宿主映射与未知构建步骤需要另行验证。基线采用对象名、规则、相对文件、语义锚点和出现序号，不含绝对路径与行号。改名和版本目录变化会影响身份，建议用固定逻辑名核对升级。

## 作为库使用

```python
from pathlib import Path
from apcheck import Target, assess, write_reports

result = assess([Target(Path("examples/echo"), name="demo")])
write_reports(result, Path("reports/api"))
print(result["summary"])
```

## 让其他 Agent 查阅结果

```sh
apcheck-report reports/trial/report.json
```

这是 stdio MCP 进程，启动后等待客户端请求。客户端配置中以 `apcheck-report` 为 command，args 只填指定报告的绝对路径。进程启动时装入该快照。唯一工具 `quality_report` 支持 section 为 summary、findings、inventory、probes、compatibility。默认一次 10 条，最多 20 条，按 nextOffset 翻页。可用 blockers=true 只看阻塞问题。更换报告需重新启动读取器。读取器不执行动态套件，也不接受调用方指定文件。

## 扩展与发布

- [规则和证据边界](docs/rules.md)
- [动态测试、成本测量和 CI](docs/probes.md)
- [移植与发布清单](docs/release.md)
- [可选的 Agent 技能](integrations/agent-plugin-check/SKILL.md)

项目采用 [MITNC-1.1 许可](LICENSE)。依赖项遵循各自的许可。启用仓库工作流后，推送 `v*` 标签会触发 GitHub Release 流程。发布前请复核[发布条件](docs/release.md#github-actions-发布边界)和[贡献说明](CONTRIBUTING.md)。

本仓库自 v0.5.1 起采用 [MIT + No Capture](LICENSE) 源码可用许可（`LicenseRef-MITNC-1.1`）。使用和再分发受第 2 节限制。已发布的 v0.5.0 仍按该版本随附的 MIT 许可分发。
