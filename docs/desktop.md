# 本机验收工作台

使用 `apcheck-desktop --reports ./results --plugin ./my-plugin` 在默认浏览器中打开。可重复传入两个参数指定多个现有目录。在终端按 Ctrl+C 退出服务。无图形启动时使用 --no-open，输出链接含临时访问凭据，请勿分享。使用 --port 0 自动选择回环端口。

```toml
reports = ["results"]
plugins = ["my-plugin"]
depth = 4
max_entries = 5000
max_reports = 100
max_bytes = 8388608
detail_limit = 100
```

保存为 catalog.toml 后运行 `apcheck-desktop --config catalog.toml`。相对路径从配置文件所在目录解析，命令行路径从当前目录解析。调大目录、文件与行数预算会增加内存消耗。只选择可信本地目录，避免扫描磁盘根目录和正在改动的文件树。

工作台读取 report.json、soak.json、benchmark.json。按修改时间显示，支持按类型、版本和名称过滤。同名版本历史显示报告级判定，摘要前缀用于辨别构建。宿主签名状态取自历史报告，界面不独立验签。缺失签名的旧证据归入需关注。构建未通过、需复核、截断或非通过状态也计入。插件名称计数仅涵盖可见明细。

静态复查只在内存中显示本次扫描结果。刷新后回到已保存的历史。要持久留档请使用 apcheck 命令。工作台不会加载报告中的 HTML、运行插件、安装或删除插件。仅有文件扫描无法确认宿主会话恢复。
