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

## 从版本变化定位到文件

1. 用稳定的插件名称和来源生成报告。示例命令为 `apcheck ./my-plugin --fingerprint -o results/build-a`。升级前后分别保留报告，换用新目录如 `results/build-b`。
2. 选一份插件报告，再选具体插件。默认对照是文件修改时间严格早于本次、范围匹配的最近一份报告。箭头从对照指向本次。选择错误、复核、阻断或文件数可切换趋势。点击柱形或用方向键逐次查看，Home 和 End 跳到两端。选中历史柱后按“设为对照”。文件复制会改变时间顺序，必要时手选对照。
3. 点击“定位问题”，按阻断状态、等级、豁免或 `entry.py:7` 这类位置筛选。选“有变化”后展开原记录，核对行号、严重度、说明和豁免依据。仅对照中出现的发现仍需验证。工作台按发现 ID、目标、规则与文件匹配，命中次序或路径变化都可能改变分组。其他插件和探针的阻断项可从“整份报告”查看。
4. 展开“全部版本与排除原因”。工作台仅比较同一报告根目录、同名、同来源且有版本和完整产物摘要的插件。还会匹配可见的门禁、工具版本（若有）、自定义规则摘要、目标集合、探针名及类型、宿主版本和必需标记。报告未记录的执行条件或策略仍可能不同。相同版本出现多个摘要时，请逐包核对。
5. 查看具体宿主版本、采集方式和验签情况。“已验签”要求该插件所有可见宿主记录均来自实机，报告声明验证成功，且版本和产物摘要一致。工作台不会重新验签，也无法判断未列出的宿主是否受支持。正式发布仍需对原始证据执行[独立验签](attest.md)。

增量门禁 `new` 缺少可核对的基线标识，因此不计算版本差异。明细截断、有文件跳过、发现 ID 缺失或重复、统计与明细矛盾时也会停止比较。遇到“原判通过 · 需复核”请查看原始报告。报告判定始终保留。

## 查看宿主回归

把 `hosts.json` 放入独立的运行子目录，刷新后选择“宿主回归”。选择驱动可查看宿主版本、检查范围、轮次进度、合成历史规模、超时时间、失败阶段和原因代码。“查看失败记录”会跳到同计划最近一次失败的报告并选中对应驱动。早期报告如缺少完成轮数，页面仅给出计划轮数。浏览器界面与应用服务分别统计，回归结果不计入单个插件的实机验签。

“计划”含未执行项。“完成”只计算通过和失败，预检失败也占一项。请对照“完成轮数”核实实际进度。跳过项的耗时显示为横线，有跳过且无失败的执行记为不完整。计划模式只记录可用性。趋势要求工具、宿主及版本、驱动、范围、轮数、合成历史规模、超时设置和计划摘要相同。版本未知、明细截断或计划不唯一时只列原记录。用时图只显示通过项，失败次数和最近失败保留在下方明细中。

## 记录处置意向

选择保留、复测、暂缓升级、评估回滚或计划停用。标记绑定到来源、插件名、版本及完整产物摘要。缺少必要字段或报告已截断时无法标记。同一构建的多份报告共享一个标记。顶部清单支持移除和导出，后续更改不会覆盖已下载的文件。

清单仅存于当前页面内存。工作台的刷新按钮会重读报告并保留标记，浏览器重载、关闭页面或重新打开会清空。导出的 `apcheck.plan/1` JSON 包含标记时的版本、插件名、来源、摘要、证据状态、报告判定和时间。导出后请本地保管。标记不改变门禁结论，也不会安装、停用、回滚、删除插件或编辑配置。

## 性能、稳定性与复查

性能趋势要求相同的工具版本、测量环境、工作负载、输入、测试套件、进程计数类型、并发度、预热设置和丢弃轮数，再按探针、指标和统计量匹配。仅显示完整运行中样本有效的指标。展开“同指标样本”查看批次和样本量。同一 `run_id` 的多份比较只计一批，优先保留所选记录。各次判定可能使用不同策略与基线，需用[基准比较命令](benchmark.md)重新判定。

稳定性趋势统计同工具版本、同套件、同计划、同计数类型的首次失败次数。每个探针的进程组和轮次都须齐全，重试恢复仍保留原始失败。中断、超时或明细缺失的报告仅供查看。稳定性报告未绑定机器身份。

每组趋势至少需要两份可比记录。宿主回归、性能与稳定性按报告开始时间从早到晚等距排列，刻度不表示时间间隔。缺测不补零。宿主回归和稳定性报告的逐字节重复副本仍可打开，趋势只计一份。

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

配置文件中的相对路径从配置文件所在目录解析，命令行路径从当前目录解析。只指定可信本地目录，避免扫描磁盘根目录和正在改动的文件树。工作台只读取 `report.json`、`hosts.json`、`soak.json`、`benchmark.json`，略过嵌套链接和硬链接报告。内容损坏、数字非有限值、键重复、读取时大小或修改时间变化的报告会触发目录提示。报告根目录按配置顺序编号。如果相互嵌套，每份报告归入最具体的目录，不跨目录生成趋势。不同项目请指定不同的报告根目录。

上例给出默认扫描预算。`max_bytes` 限制单份报告，`detail_limit` 分别限制各类明细行。调大预算会增加内存消耗。目录统计只反映当前载入的报告与可见插件。筛选历史列表不会缩小已载入记录的比较范围。页面脚本与样式均来自本机，不加载外部资源。禁用标签页存储时，重载网页须重新使用启动链接。

## 浏览器回归

在源码环境安装本项目、Playwright 和对应 Chromium 浏览器后，运行 `python tests/browser_desktop.py --channel msedge`。可用 `--screenshots ./new-folder` 将合成画面保存到尚不存在的本地目录。测试启动临时回环服务和隔离浏览器，只使用临时生成的报告与插件，检查主视图、对照、搜索、临时复查、标记导出、窄屏与禁用标签页存储的行为，并比对样本文件是否发生改变。

## English quick start

Open `apcheck-workbench` in a desktop Python environment with Tk, or run `apcheck-desktop --reports ./results`. Select **English** in the header. Do not share the launch URL. Stop the local server from the launcher or with Ctrl+C in the terminal.

Generate separate reports with `apcheck ./my-plugin --fingerprint -o results/build-a` and another output path for the next build. Set a separate report root for each project. Pick a plugin, then click a bar or use the arrow keys and choose **Use as reference**. Search by rule or `file:line` and expand changed findings. Check exclusions, scope and evidence before acting. A verified badge reflects the report's claims only.

Open **Hosts** to inspect `hosts.json` by driver, phase and reason. Only successful same-plan executions enter duration charts. Failures stay visible. Plans and skips never count as executions. Benchmark trends match workloads and measurement environments, counting each run once. Soak charts require complete runs and preserve initial failures after recovery. Missing values are excluded. Historical policies and baselines may differ.

Build decisions are notes for this page only. Export the JSON locally before closing or reloading. The workbench cannot install, remove, disable, or roll back a plugin. Static scans are temporary. Report content stays in its original language.
