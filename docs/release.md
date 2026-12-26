# 生成和验收发行包

[离线手册](index.html) / [参与改进](../CONTRIBUTING.md)

使用独立的 Python 3.11 至 3.13 环境。构建需要 setuptools 77.0.3 或更高版本。以下命令从 Agent Plugin Check 项目根运行。每批使用新的输出目录。下面的步骤只在本机生成和检查文件。

## 开发验证

```sh
python -m pip install ".[dev,tokens]"
python -m ruff check --config pyproject.toml src tests examples scripts
python -m mypy src scripts/release_check.py
python -m pytest --cov=apcheck --cov-fail-under=80
python examples/sdk/check.py reports/sdk
python examples/check_host_gate.py
```

详见 [SDK 示例](../examples/sdk/README.md) 和 [贡献说明](../CONTRIBUTING.md)。合成用例验证规则与报告。真实宿主记录需要独立的可信采集过程，详见 [兼容矩阵](compatibility.md)。

## 导出、构建和核对

```sh
python scripts/release_check.py stage --root . --out build/public
python -m build build/public --outdir build/dist
python scripts/release_check.py verify --root . --dist build/dist --tag v0.8.0
```

使用 uv 时，构建命令也可写成 `uv build build/public --out-dir build/dist`。默认构建先生成源码包，再从源码包生成 wheel。将核验结果存到产物目录以外。退出 0 时会显示两个文件的 SHA-256。非零退出时停止使用该候选目录，核查清单与源码，用新的空目录重新生成。

| 阶段 | 核对内容 |
| --- | --- |
| stage | 解析 MANIFEST.in 内逐项列出的路径，附上构建配置。插件项目还会复制已有的忽略规则和检查工作流。拒绝未列出的 Python 模块、缺件、路径穿越、链接、敏感标识及非空目标目录。|
| verify | 独立重读原项目。逐一比对源码包内的文件和 wheel 中的运行时模块与资源，核对安装入口、内外版本、许可、元数据与 RECORD。多余文件、过时版本或记录不符时失败。|

传入 `--tag` 时，核验器要求它与 `v` 加项目版本完全相同。正式流程应使用来自受信任发布作业的实际标签。升级版本时，同步修改 `pyproject.toml`、`src/apcheck/version.py`、使用示例和手册版本。切勿在候选包内直接替换文件。

构建前如需独立仓库，从导出的干净目录另取副本，勿复制开发机的 Git 历史、归档或报告。不要把构建生成的 egg-info 放到仓库中。检查脚本不用安装待检包，也不执行包中代码。Python 构建和安装步骤会运行构建系统，仅限已审阅的可信源码。规则限定 UTF-8 文件、每个成员至多 2 MiB、每个归档至多 16 MiB，面向当前两个项目和 setuptools 生成的纯 Python 包。打包器更改目录结构时须核对变化再更新规则。

同一脚本也能对相邻的 AgentHub Memory 工程执行检查。在导出和核验两步把 `--root .` 换为 `--root ../agenthub-memory`，并为源码和构建产物各建独立目录。Memory 的本机 README、操作记录和客户端配置不随包导出。启动说明在其 docs/release.md。

## 对实际 wheel 复验

另建 Python 环境，在项目目录之外安装审核过的 wheel 及其依赖。示例假定已将候选 wheel 复制到该空目录，并已激活新环境。离线机器需同时携带对应操作系统和 Python 版本的依赖 wheel。

```sh
python -m pip install ./agent_plugin_check-0.8.0-py3-none-any.whl
python -m pip check
python -I -c "import apcheck; print(apcheck.__version__, apcheck.__file__)"
apcheck --version
apcheck-report --help
apcheck-desktop --help
python -I -m apcheck.benchmark --help
```

确认导入位置在新环境的安装目录。使用导出副本中的 `examples/echo` 运行静态检查，浏览生成的报告。启动[验收工作台](desktop.md)，核对资源加载、目录配置和错误展示。使用 [SDK 示例](../examples/sdk/README.md) 和已审查的[性能基准](benchmark.md)测试命令入口及重复运行。发生问题时保留新旧产物、摘要和日志，重新选择已验证的旧环境，复跑相同检查。

## GitHub Actions 发布边界

**推送匹配 `v*` 的标签会触发发布流程。** 只做本地验收时，运行上面的构建和核验命令即可。公开发布前应先限制标签创建与修改权限，复核将要发布的提交、工作流和版本号。

分支推送与拉取请求运行只读检查。Windows 和 Linux 分别在 Python 3.11、3.12、3.13 上构建、检查并安装候选 wheel，随后运行 SDK 示例和仓内合成探针。工作流文件保留在导出的独立仓库，源码包中不携带 CI 设置。

推送版本标签时，Ubuntu 上的 Python 3.12 作业额外核对版本并上传一份候选源码包、wheel 和 `SHA256SUMS`。全部检查通过后，独立发布作业获取 `contents: write` 权限，核对标签格式和包摘要，创建附有这三份文件的 GitHub Release。工作流不发布到 PyPI。校验和用于发现文件变化，无法单独证明发布者身份。

## 公开前的人工核对

源码与文档采用 [MITNC-1.1 许可](../LICENSE)。公开前核实源码归属、依赖许可证、发行目的地、包名可用性和 README 中的链接。人工查看导出目录、CI 配置和实际产物。字符串检测只能识别部分本机路径、访问令牌和私钥标记，不能判断所有敏感内容或认证上游来源。SARIF 中的相对路径与本机报告也可能包含项目名称。不要上传个人日志、宿主记录、私钥或未经复核的工作目录。

检查插件时，可先用 `--gate error`，再逐项解决或说明复核项，最后为严格项目使用 `--gate review`。规则增量检查与性能回归分别使用 `report.json` 和 `benchmark.json`。涉及会话加载、工具注册或对话界面的插件，还需实机冷启动与长会话恢复检查。使用 [独立验签](attest.md) 时，在受保护的作业中核对原始证据，保留失败记录。
