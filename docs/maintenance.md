# 宿主维护保护与恢复

## 日常检查

```powershell
$r = Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness\resources'
apcheck --electron $r --dsh-tasks -o reports/before
if ($LASTEXITCODE -ne 0) { throw '检查未通过，停止维护' }
```

`--electron` 接受实际的 resources 目录。先检查 app.asar，若不存在则检查 app。只读清单和入口文件，不运行 JavaScript。要求 name、version 和非空的明确入口文件，省略 main 时检查 index.js。不推断目录、扩展名或复杂模块解析。ASAR 校验头部、清单、主入口范围和外置文件长度。无法判定时阻塞。检查无法证明 JS 可执行、依赖完整、签名可信或会话可用。备份、旧目录和 default_app.asar 都不能代替入口。

`--dsh-tasks` 显式调用本机 Windows PowerShell，通过 Task Scheduler COM 接口读取根文件夹可见任务状态。仅匹配 DSH 或 DeepSeek Harness 开头且名称含 Install、Update、Upgrade、Apply、Restart、Patch 或 Repair 的任务。不会导出任务命令、启动或改写任务。运行中、排队、状态未知或仍有触发时间均阻塞。历史同秒启动按最近一次运行时间分组，仅作线索。任务名称不同、子目录、事件触发器、其他用户或绕开平台的脚本可能漏检。快照不能锁住外部程序。读取失败返回 2，请勿沿用旧报告。

`--update-log` 用于单独回放历史日志。支持最多 4 MB 的 UTF-8 文件，按文件顺序匹配带 [HH:MM:SS] 的英文 DSH 安装、退出、启动和入口缺失记录。跨午夜无需排序。保留文件名和行号，省略原始行。旧失败即使已经修复也会在该报告阻塞。没有可识别事件或安装没有结束记录时返回阻塞。混合语言、未知格式和日志缺段可能导致漏报，不能证明进程之间的因果关系。

## 受保护执行

先确认没有其他更新器或未保存工作，准备与宿主版本匹配且已核验的回滚副本。只执行已审查并获授权的同步程序。以下为参数示意，不随仓库提供真实安装脚本。

```powershell
apcheck --electron $r --dsh-tasks --operation desktop-123-r1 --expect-version 1.2.3 --suite ./trusted.local.toml --execute -o reports/change
if ($LASTEXITCODE -ne 0) { throw '停止后续步骤，检查报告与备份' }
```

- 同一批次在计划任务和手动入口共用固定 ID。不要用当前时间、随机数或进程号。推荐只保留一个调用入口。即使是一次性计划任务，手动运行后也要核对下次执行时间。
- 同一用户目录和同一规范化宿主路径共用系统文件锁与批次记录。记录位于 `~/.apcheck/hosts/<路径摘要>/`，独立于报告。锁覆盖检查和全部命令。在首条命令前记录批次。已用 ID 永久拒绝重放，未开始的预检失败不消耗 ID。
- 使用[动态套件](probes.md)的格式。首步须同步完成目标版本安装。之后每步返回时都必须保持原应用名称、目标版本、有效入口和正常任务状态。静态阻塞、超时、非零退出或任一检查失败都会阻止后续步骤。禁止把安装、改写、重启串在同一条命令里。执行器会尝试回收后代进程，不负责托管常驻程序。不要启动脱离监控的后台更新器。
- HTML 动态测试页和 JSON 的 skipped_probes 列出未执行项。退出 0 表示所选检查通过，1 表示阻塞，2 表示参数或检查环境错误。UPDATE 错误无法通过旧基线或复核豁免放行。
- 文件锁只约束经过同一平台的调用。宿主已在运行、任务被其他用户调起、应用商店自动更新等情况仍需独立核查。

## 失败后的恢复

1. 保留错误日志，确认安装进程已退出。不要继续重启、反复安装或删除 pending。进程意外退出会释放系统锁，未完成记录仍会阻止新批次。
2. 核对原应用、版本和备份校验值。按宿主恢复流程修复入口，保留损坏副本和会话目录。平台不自动覆盖安装文件。仅在已完成恢复并核验入口后受控冷启动。
3. 打开已有长会话，检查历史末条、侧栏和输入框。切换另一条会话再返回，核对原会话 ID、末条和输入框可编辑状态。不要发送消息。未核验项单列。
4. 用原批次 ID 和恢复后的实际版本确认。确认不能附带执行套件。应用名称、版本或 ID 不符时保留挂起记录。原 ID 不会恢复可用。

```powershell
apcheck --electron $r --dsh-tasks --resolve desktop-123-r1 --expect-version 1.2.2 -o reports/recovered
```

## 故障回归

运行 `python -m pytest tests/test_maintenance.py`。测试用临时目录模拟双触发、跨进程锁竞争、异常退出、伪成功、错误版本、计划任务插入和恢复。不会修改真实计划任务、安装目录或会话。
