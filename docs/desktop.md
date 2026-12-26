# 本机验收工作台 · Local workbench

[离线手册](index.html) / [签名验收](attest.md) / [基准策略](benchmark.md)

## 打开工作台

Windows 用户可双击已安装环境的 `Scripts/apcheck-workbench.exe`，选择报告目录或 TOML 配置文件。在启动器里可重新打开浏览器、停止本次工作台或切换目录。关闭启动器将停止本次服务，关闭浏览器标签页会丢弃该页的标记。图形入口需要有 Tk 的 Python 和可用桌面。

也可在终端运行以下命令。命令使用本机默认浏览器，按 Ctrl+C 退出服务。

```sh
apcheck-desktop --reports ./results --plugin ./my-plugin
apcheck-desktop --config catalog.toml
```

两种启动方式任选一种。命令行的 `--reports` 和 `--plugin` 可分别重复传入，指向已有目录。使用 `--port 0` 自动选择本机回环端口。无图形启动时使用 `--no-open`，输出的链接含临时访问凭据，请勿分享。目录只由命令行或配置文件指定，报告内容无法指示服务读取其他路径。

## 比较版本与证据

1. 用稳定的插件名称和来源生成报告。示例命令为 `apcheck ./my-plugin --fingerprint -o results/build-a`。升级前后分别保留报告，换用新目录如 `results/build-b`。
2. 打开插件报告。多插件报告可选择具体目标，再选择同来源、同名的另一条记录作对照。箭头左侧为对照值，右侧为选中值。检查范围、规则和文件内容都可能改变发现数量。相同名称和来源不保证两个包同源，跨项目应分开选择报告目录。
3. 同一版本出现不同产物摘要时，逐一核对构建来源。工作台展示摘要、文件量、错误数、未豁免复核数和宿主证据。记录按文件修改时间排序，复制文件可能改变次序。报告整体通过不表示其中每个插件都已在实机运行。
4. 查看具体宿主版本、采集方式和验签情况。“已验签”要求该插件所有可见宿主记录均来自实机，报告声明验证成功，且版本和产物摘要一致。缺证、未确认、记录不匹配和明细不完整均需复核。工作台不会重新验签，也无法判断未列出的宿主是否受支持。正式发布仍需对原始证据执行[独立验签](attest.md)。

## 记录处置意向

选择保留、复测、暂缓升级、评估回滚或计划停用。标记绑定到来源、插件名、版本及完整产物摘要。缺少必要字段或报告已截断时无法标记。同一构建的多份报告共享一个标记。顶部清单支持移除和导出，后续更改不会覆盖已下载的文件。

清单仅存于当前页面内存。工作台的刷新按钮会重读报告并保留标记，浏览器重载、关闭页面或重新打开会清空。导出的 `apcheck.plan/1` JSON 包含标记时的版本、插件名、来源、摘要、证据状态、报告判定和时间。导出后请本地保管。标记不改变门禁结论，也不会安装、停用、回滚、删除插件或编辑配置。

## 性能趋势与复查

选择性能报告后按指标查看历次测量。趋势只组合相同的测量环境、工作负载、输入、测试套件、进程计数类型、并发度和预热设置，再按探针、指标和统计量匹配。丢弃的轮数也须相同。图示给出每批样本数和历史值。每批可能选择不同的策略与基线，需用[基准比较命令](benchmark.md)重新判定。

仅当配置了插件目录时出现静态复查按钮。结果只在内存展示。刷新报告后回到历史记录。需要留档时运行 `apcheck`。工作台不会加载报告中的 HTML、运行插件或调用动态探针。

## 配置与读取范围

```toml
reports = ["results"]
plugins = ["my-plugin"]
depth = 4
max_entries = 5000
max_reports = 100
max_bytes = 8388608
detail_limit = 100
```

配置文件中的相对路径从配置文件所在目录解析，命令行路径从当前目录解析。只指定可信本地目录，避免扫描磁盘根目录和正在改动的文件树。工作台只读取 `report.json`、`soak.json`、`benchmark.json`，略过嵌套链接和硬链接报告。上例给出默认扫描预算，`max_bytes` 限制单份报告，`detail_limit` 分别限制各类明细行。调大预算会增加内存消耗。目录统计只反映当前载入的报告与可见插件。

## English quick start

Open `apcheck-workbench` in a desktop Python environment with Tk, or run `apcheck-desktop --reports ./results`. Select **English** in the header. Do not share the launch URL. Stop the local server from the launcher or with Ctrl+C in the terminal.

Generate separate reports with `apcheck ./my-plugin --fingerprint -o results/build-a` and another output path for the next build. Select a plugin and a reference report to compare counts and digests. Source and name are grouping hints. Check the original scope and evidence before acting. A verified badge reflects the report's claims only. Benchmark charts group matching workloads and measurement environments. Historical policies and baselines may differ.

Build decisions are notes for this page only. Export the JSON locally before closing or reloading. The workbench cannot install, remove, disable, or roll back a plugin. Static scans are temporary. Report content stays in its original language.
