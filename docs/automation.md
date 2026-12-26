# 自动验证长会话恢复

## 先试真实 WebUI

DSH 的 Windows 桌面安装包包含 WebUI 服务。示例按 0.3.0-rc.3 中文界面编写，需要已安装的 Edge、支持 zstd 的 Node（本地测试用 23.10）和 Python Playwright。从下载的源码根目录运行。

```powershell
python -m pip install playwright
python examples/drivers/dsh_web.py --install "$env:LOCALAPPDATA/Programs/DeepSeek Harness"
```

脚本只适合受信任的本机安装包。每次运行使用全新的临时 DSH_HOME 和工作区，调用宿主自己的格式目录和日志校验器。v4 压缩日志的首帧必须只有一行会话头。脚本读入本地临时登录地址，只在回环地址启动服务，浏览器使用空白临时配置。不要把登录地址写进命令行、截图或报告。浏览器限制外站页面请求，宿主进程本身仍继承本机网络权限。

同一份临时数据连续启动两次。每次打开 128 轮会话，切到 3 轮，切回原会话并刷新。核对侧栏、ID、轮数、末条回复和可编辑的空输入框。脚本不发送对话。选择器、欢迎层或布局随版本变化时，先确认具体失败步骤。用临时数据验证的范围仅含 WebUI 恢复路径，未覆盖用户的桌面配置、插件注册或 Electron 启动器。

## 接入其他宿主

```python
from apcheck.automation import Plan, SessionDriver
from apcheck.bridge import BridgePort

def make_observer(exchange):
    plan = Plan("original", "alternate", "sample-plugin", frozenset({"sample.read"}),
                min_turns=100, timeout=60, interval=0.25, stable_frames=2)
    return SessionDriver(BridgePort(exchange), plan).observe
```

在自有可信控制器中实现同步的 exchange。它接收带有 nonce 和 action 的字典，并原样回传 nonce 与 result 两个字段。通信层自行限制单次调用时长。随机值用于关联响应，传输身份仍由控制器负责。

- sample 返回一帧，过渡时可返回 None。字段见 [Frame](../src/apcheck/automation.py)。sidebar 和 tools 在桥上传输为无重复的列表。pid 来自进程监视器，thread 和 last 用会话身份及回复的临时摘要。sent 是控制器观测的累计发送数。插件身份、注册工具、错误、草稿、可编辑和空闲状态必须来自独立观测。
- restart 和 select 携带 expected，后者另带目标会话。控制器须在实际操作前逐项复核当前帧，遇到变化立即拒绝。仅确认动作已执行才返回 True。重启必须保护未保存工作，核实原进程退出及新主进程身份。
- [DSH 中文辅助功能树映射](../integrations/dsh-driver.mjs)每次检查创建一个 dshProbe，贯穿全部阶段。控制器提供两个无歧义标题、可信的进程和注册表观测。临时密钥在内存中生成。不要记录原树或对话文本。备用会话只校验身份及界面状态。
- 自有测试外壳可使用 [BrowserPort](../src/apcheck/webdriver.py)。由外壳提供独立的本地 HTTP 地址、可见的 data-apcheck 控件、真实进程和重启回调。运行 `python examples/drivers/browser.py --channel msedge` 体验合成演练，包括草稿和末条变更反例。禁止从被测插件读取自报的就绪状态。

## 签发与复核

按[会话恢复流程](recovery.md)绑定目标、驱动文件散列和最低轮数。传入控制器的插件标识、最低轮数和预期工具应与受检安装一致。将 make_observer 的返回值作为 recovery.capture 的 observe 参数。阶段依次是 before、loaded、away、returned。每次动作前重新读取稳定帧。进程不变、意外发送、历史改变、异常或超时均使本次驱动失效，必须重新开始。返回原会话后检查同一身份、轮数及末条标记。复核端保管公钥、上下文与一次性消费记录。脚本输出的演练成功不能单独用作签名证据。

不同宿主分别出具观察记录。若只能打开 WebUI，就将桌面冷启动和真实插件注册列为未验证。
