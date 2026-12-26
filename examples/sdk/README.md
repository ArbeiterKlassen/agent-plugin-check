# 用 Python 调用验收平台

将本目录复制到安装了 agent-plugin-check 的 Python 3.11 及以上环境。选择一个尚不存在的输出目录。

```sh
python check.py ./sample-reports
```

脚本在临时目录中写入一个合成插件，调用公开函数生成三份离线报告。它不运行插件，不连接桌面宿主，不读取聊天。每个子目录里可打开 index.html。

| 目录 | 应看到的结论 |
| --- | --- |
| baseline | 静态扫描通过，产物带内容摘要 |
| missing-evidence | 同一份产物要求宿主记录后，HOST.MISSING 阻塞 |
| regression | 清单指向不存在的入口，PKG.ENTRY 阻塞 |

示例会核对三个结果。脚本退出 0 代表演示符合预期。接入项目时，请用 `result["status"]` 决定实际退出码。

```python
from pathlib import Path
from apcheck import Target, assess, write_reports
from apcheck.compatibility import Compatibility

policy = Compatibility.load(Path("evidence/host.json"), ["dsh@0.4.2"], 14)
targets = [Target(Path("bundle"), name="sample")]
result = assess(targets, compatibility=policy)
write_reports(result, Path("reports/release"))
raise SystemExit(0 if result["status"] == "pass" else 1)
```

真实接入时替换宿主和版本，使用由独立可信采集器提供的记录。上例的固定对象名是 local/sample，采集阶段也要用同一名称。将报告与证据放在 bundle 之外。让配置和读取异常直接中止任务，禁止在证据缺失后自动降级成静态检查。
