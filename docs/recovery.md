# 独立验收端的一次性回切凭据

当插件会影响会话加载、工具注册或聊天界面时，先保留原始日志和可回退版本。取得重启授权，确认没有运行中的任务或草稿。DSH 的 Electron 入口和计划任务必须先通过[维护检查](maintenance.md)。

## 准备一次验收

沿用[签名采集](attest.md)的密钥隔离要求。验收端从自己的安装清单选择插件目录、宿主程序、宿主版本、公钥和受保护的新目录。可重复传入 `--component`，按相同顺序绑定外部服务文件。Electron 参数按需传入。下面用 Python 组织三步，变量由可信调度器提供，路径使用 pathlib.Path。

```python
from apcheck.recovery import Installation, issue, capture, drive, accept

target = Installation(plugin, exe, host, version, electron, (service_file,))
issue(target, public_key, ticket_dir, seconds=900, min_turns=100)
capture(target, public_key, ticket_dir, signing_key, drive(adapter), output)
report = accept(target, public_key, ticket_dir, output)
```

正式部署时分开采集与验收权限。采集器只读凭据，私钥仅在采集环境可读。验收端另可用两条 CLI 命令。下例省略可选组件，在两条命令之间执行同参数的采集。

```sh
python -I -m apcheck.recovery "$PLUGIN" --host "$HOST_VERSION" --exe "$EXE" --trusted-key "$PUBLIC" --ticket "$TICKET" issue --seconds 900 --min-turns 100
python -I -m apcheck.recovery "$PLUGIN" --host "$HOST_VERSION" --exe "$EXE" --trusted-key "$PUBLIC" --ticket "$TICKET" accept "$EVIDENCE"
```

`HOST_VERSION` 采用 `host@version` 格式。凭据目录必须尚不存在，证据输出文件要在该目录和被测插件外部。采集器与验收端需要看到相同的受控安装内容。首次成功会独占创建 accepted.json。保留凭据和回执，核查产物时用回执中的 evidence_sha256 对照签名文件。过期、已核销、组件变化或未通过均应查明原因，重新签发新批次。不要靠删除回执重试。

## 实现 adapter

宿主界面驱动由部署方提供。按[四阶段观察协议](compatibility.md)实现以下回调。每次动作后由 read(phase) 返回刚观测到的事件字典。也可将独立驱动的 observe(phase) 直接传给 capture。

| 阶段 | 动作 | 完成条件 |
|---|---|---|
| before | check_idle() | 打开已有长会话，确认历史、末条回复、侧栏与输入状态 |
| loaded | restart() | 旧进程退出，新主进程加载原会话、插件和工具 |
| away | switch_away() | 另一个真实会话可见 |
| returned | switch_back() | 返回原会话的聊天页，复核历史、末条、侧栏和输入框，全程未发送消息 |

会话和回复使用本次运行内稳定的匿名标识。不得把正文或截图写入证据。遇到只显示统计页、窗口遮挡、无法确认末条或输入框的情形，先恢复可观测状态，否则中止采集。签名只认证受信驱动提交的观察结果。具有修改验收目录权限的进程可以破坏防重放机制。未绑定的服务、跨设备状态、进程内篡改和驱动本身的真实性超出这一机制的验证范围。
