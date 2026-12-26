# 性能基准与回归判定

使用已安装的 Python 包，从本项目根目录运行。基准是独立的性能观察，不代表安全审计或宿主兼容。只选已审查、允许反复启动的本机套件，命令会以当前账户执行。缺少 `--execute` 时拒绝运行。

## 使用真实报告读取器

[样例套件](../examples/benchmark/suite.toml) 在子进程中使用当前解释器的 `-I` 隔离模式，调用其安装的 `apcheck.reader.main`。请先核对 `python -I -m apcheck --version`。若仅设置 PYTHONPATH，子进程可能找不到包或使用先前安装的版本。

[输入构造器](../examples/benchmark/fixture.py) 只创建临时合成数据，启动只读报告 MCP，完成初始化、工具枚举和 24 次读取。每轮为新进程。下例使用 10 轮，按[策略](../examples/benchmark/policy.toml)舍弃每个工作进程的首轮，保留 9 个样本。耗时涵盖启动、合成数据准备、协议交互、退出与清理。

```sh
python -m apcheck.benchmark run --suite examples/benchmark/suite.toml --input examples/benchmark/fixture.py --lane lab-a --workload reader-v1 --revision build-1 --rounds 10 --policy examples/benchmark/policy.toml --execute -o reports/history/a
python -m apcheck.benchmark run --suite examples/benchmark/suite.toml --input examples/benchmark/fixture.py --lane lab-a --workload reader-v1 --revision build-2 --rounds 10 --policy examples/benchmark/policy.toml --execute --baseline reports/history/a/benchmark.json -o reports/history/b
python -m apcheck.benchmark compare reports/history/b/benchmark.json --baseline reports/history/a/benchmark.json --policy examples/benchmark/policy.toml
python -m apcheck.benchmark history reports/history --limit 20
```

两次运行之间选择对应的实际安装版本，替换 `--revision`。同版复测时两次应填相同标签。比较条目时应由可信作业显式指定经复核的基线，绝不把最新一批自动提升为基线。离线 compare 和 history 不执行命令，不改变历史记录。

每批使用新的子目录。保留 `benchmark.json` 和相邻的 `soak.json`，一并归档到本机长期存储。`index.html` 展示性能判定，链接至运行明细 `soak.html`。历史命令按 UTC 时间倒序扫描一级子目录的清单，只加载并核验 `--limit` 范围内的原始报告，缺少清单的中断目录不参与。清单保存原始报告的 SHA-256。摘要只能检测意外变化，无法认证来源。查看或对外提供任何结果前应先检查标签、路径和原始报告。

## 哪些条件需要一致

- `--lane` 使用稳定的匿名机器与资源配置标签。硬件、虚拟机配额、能源策略或后台负载显著变化时请更换标签。工具另比较操作系统版本、平台、CPU 特征、Python 和 psutil 版本构成的运行环境摘要。没有设备 ID 或主机名，不能识别同配置的不同机器。
- `--workload` 标记数据和协议。必须保持套件文件、并发数、进程预热参数、系统资源计数器和探针集合一致。同一批不能与自身比较。总轮数允许不同，两侧均需满足最低样本数。
- 每个资料文件或外部测试脚本都应显式指定 `--input`，按参数顺序绑定内容摘要。不要列入正在比较的插件二进制，否则升级后将判为不可比。无输入时只绑定套件本身。第三方服务行为和运行中的外部配置仍需自行固定。
- `--revision` 是被测构建标记，`version` 是采集工具版本。比较不同插件版本时建议始终使用同一采集工具与解释器。标签不会自动验证二进制身份，发布前需另外绑定插件指纹。

## 可调策略

可替换整个 TOML 策略。顶层 `discard_rounds` 为每个并发组按次序丢弃的整轮数，默认 0。它与 `--warmup-ms` 不同，后者只决定单个进程内的资源趋势起算时刻。运行限额沿用[稳定性测试](soak.md)。默认 1 组、6 轮、90 秒。

每个 `[[rule]]` 对每个探针单独生效。混合能力不同的探针时，应拆成独立套件。未传入策略时仅检查耗时中位数，最低 5 份样本，容差取 20%、25 毫秒、3 倍基线中位绝对偏差三者的最大值。

| 参数 | 含义 |
|---|---|
| metric | `duration_ms`、`output_bytes`、`reply_bytes`、`text_chars`、`sampled_rss_mib`、`sampled_children`、`sampled_processes`、`sampled_read_bytes`、`sampled_write_bytes`、`growth_mib`、`growth_handles` |
| statistic | 默认 median。p95 使用升序排列的第 ceil(0.95 × 样本数) 项，建议配合足够多的启动样本 |
| min_samples | 两批各自所需的最低有效启动样本数，默认 5 |
| percent | 基线统计值绝对值的百分比容差，必填 |
| noise_floor | 指标原单位的绝对容差，必填，可为 0 |
| mad_factor | 基线中位绝对偏差的倍数，默认 0 |

单一指标的容差取百分比容差、绝对容差、MAD 容差中的最大值。差值为本轮统计值减基线值，严格超过容差才判退化。每个元组由探针名、指标、统计方法确定。原始差值和容差均使用原单位，展示时仅做四舍五入。先重复同一构建估计噪声，再固定发布要求。单轮异常可能不会改变中位数，可另设 p95 或使用套件硬上限。

RSS、句柄和 I/O 数据来自采样，可能漏掉短命子进程。回复长度为每次进程内最大值。增长量是每次启动后的首末两段差值，不是跨重启的内存泄漏证明。没有足够采样时间时增长量不可用。任何要求的指标在保留轮次中缺失都阻断判定。默认不计入因启动过短而无法采集的增长值。

| status | 含义 |
|---|---|
| baseline | 记录了有效样本，尚未对比 |
| pass | 全部已选指标在预算内 |
| regression | 至少一项超出容差，可能另有样本不足项 |
| insufficient | 无退化结论但存在缺样本或缺指标 |
| incompatible | 比较条件不一致，差异字段在 differences |
| failed | 本次或原始基线的稳定性检查失败 |

写入基线或对比通过时退出码 0，其他判定为 1，参数、文件或格式错误为 2。CI 须传基线并要求 status 为 pass。原始运行失败不能通过更改比较规则消除。

## Python 接口

```python
from pathlib import Path
from apcheck.benchmark import Measurement, Policy, compare, history

root = Path("reports/history")
old = Measurement.load(root / "a/benchmark.json")
new = Measurement.load(root / "b/benchmark.json")
policy = Policy.load(Path("examples/benchmark/policy.toml"))
result = compare(new, old, policy)
print(result["status"], result["comparisons"])
print(history(root, limit=10))
```

如需自定义统计插件，先扩展明确的成本指标集或统计函数表，并添加方向、缺失样本和边界测试。不要执行策略文件中的表达式。
