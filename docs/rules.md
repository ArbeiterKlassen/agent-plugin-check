# 检查依据与已知边界

| 规则族 | 检查内容 | 后续验证 |
|---|---|---|
| PKG.JSON、ENTRY、BIN、ASSET | JSON 清单、main、bin、Codex 相对资源是否存在 | 在空目录安装发布包，验证实际入口 |
| JS.IMPORT | 通过 Tree-sitter 解析 ES 静态导入与再导出，忽略注释、示例字符串 | 检查生成文件、宿主虚拟路由与扩展名映射。服务端常见目录的包内缺失按错误处理，浏览器路径保留复核 |
| SKILL.HEADER、YAML、META、DRIFT | 头部分隔、YAML 语法、名称与描述、同一来源同名不同内容 | 对照宿主的发现结果和自定义版本。未能解析的条目不参与重复比对 |
| PY.SYNTAX、JS.PARSE | 当前 Python 语法及 JavaScript 解析树 | 按发布物目标解释器复测 |
| JS.TIMER、POLL、IO、BUFFER | 定时清理、慢响应重叠、全量同步读取、先缓冲再压缩 | 仅提示同一文件中的模式。通过延迟、取消、卸载、增量追加、大响应测试确证 |
| SCOPE | 不可读文件、跳过项、路径缺失、预算、基线对象消失 | 检查遗漏。不要把未覆盖视为已验证 |
| RUN.FAIL | 命令失败、超时、工具断言、协议、预算 | 在同一环境下重放失败用例 |

每个目标默认最多检查 8,000 项候选文件，每个文件最多 2,000,000 字节。源码目录默认略过依赖、版本控制、测试、示例和第三方目录。具体列表见 src/apcheck/checks.py 的 SKIP。统计的脚本为 Python 和 JavaScript 系列，未分析 TypeScript 源码、内嵌 HTML、二进制、动态 require 或完整 npm exports。推荐在编译后的发布物上运行。

signals 为语法节点计数。循环里的一次同步调用可能比一百处启动时代码更昂贵。没有依据静态计数给作者、模型或仓库打分。文件路径和规则定位供人工回看，报告不摘录源代码。

只允许对 review 级别的精确目标、文件和规则写明理由后豁免。参见 examples/policy.toml。基线中未再次出现的条目记录为 absent，可能源于重命名、升级或者扫描范围变化。

## 在多个项目中复用规则

把 [示例目录](../examples/rules/quality.toml) 复制到团队维护的位置。先核对规则摘要，再在一个已知目标上试跑。以下命令从仓库根执行。

~~~sh
apcheck --rules examples/rules --list-rules
apcheck examples/echo --rules examples/rules -o reports/rules
apcheck examples/echo --rules examples/rules --baseline reports/rules/report.json --gate new -o reports/next
~~~

每个 --rules 参数指定一个本地 TOML 文件或一个平铺目录。可以重复传参。目录只选第一层扩展名为小写 .toml 的普通文件，按文件名排序。规则 ID 在整批中唯一，执行顺序按 ID 排列。空目录、重复 ID、含未知字段的文件或链接形式的规则文件均会使整批加载失败。--list-rules 仅作清点，不扫描、不执行、不写报告。配置错误返回 2，验收未通过返回 1，通过返回 0。

程序不会从目标中自动发现规则，也不导入 Python 扩展。规则只处理内置扫描器已经读取的文本，不支持正则表达式、命令、文件引用或模板插值。把规则目录放在待查包之外，避免包作者改写检查要求。加载后的同一份规则快照用于本次运行中的全部目标与复查。若另行使用 --suite 和 --execute，测试计划的执行权限仍由原有机制控制。

## TOML 格式

~~~toml
schema = 1

[[rules]]
id = "LOCAL.SYNC_WRITE"
scope = "javascript"
under = "src/"
severity = "review"
check = "forbid"
value = "writeFileSync("
message = "确认同步写入是否阻塞界面。"
~~~

| 字段 | 允许值和含义 |
|---|---|
| id | LOCAL. 后接大写字母开头的 1 至 48 个大写字母、数字或下划线。保留内置规则命名空间。 |
| scope | python 选 .py，javascript 选 .js、.jsx、.mjs、.cjs，skill 选 SKILL.md，manifest 选包根的 package.json、dsh-plugin.json、.codex-plugin/plugin.json、.mcp.json。 |
| under | 可选。相对目录以 / 结尾，如 src/。按大小写精确匹配整个目录前缀，不接受绝对路径、通配符、反斜线和上级目录。默认不限目录。 |
| severity | review 供人工复核，error 在默认门槛下阻止通过。 |
| check 与 value | forbid 在找到字面量时报告首个命中行，require 对每个不含字面量的文件报告第 1 行。二者区分大小写，接受至多 256 个可打印字符。max_bytes 接受正整数，文件字节数超过该值才报告第 1 行。 |
| message | 1 至 320 个可打印字符。写清需要复核或纠正的操作。该文字会显示在报告中。 |

字面量可以匹配注释或字符串。每条规则对每个文件最多报告一次。require 只检查已经选中的文件，不能断言某个文件存在。目录与压缩包共用内置文件范围、排除目录和读取限制。选中的文件超限或因链接无法扫描时，SCOPE.SKIP 升为错误。没有选中任何文件时，检查计数为零。执行结果不能证明宿主可加载插件。

## 预算、豁免和基线

每次最多指定 32 个输入，共读取至多 32 个规则文件。每个目录最多 128 个直接条目，每个文件最多 64 KiB，全部规则最多 128 条。扫描预算按目标单独计算。以下为 --policy 文件可覆盖的默认值。

~~~toml
rule_work_bytes = 134217728
rule_findings = 500
~~~

每次规则匹配按文件原始字节数计费，含 UTF-8 BOM。同一文件命中两条规则的选择范围，工作量按两次算。下一次检查或新增报告会超额时，停止当前目标的自定义检查并发出 SCOPE.RULE_LIMIT 错误。内置检查继续，--gate new 也会阻止通过。report.json 的 inventory[].rule_stats 列出检查数、工作字节数、命中数与预算耗尽标志。

自定义规则沿用原有门槛、精确豁免、SARIF 定位和指纹。report.json 的 custom_rules 与 --list-rules 输出相同，仅含规则 ID、范围类别、级别、操作和语义摘要。摘要覆盖判断条件和级别，调整提示文案或行号不会产生新问题。修改判断条件后再次命中会作为新增问题。缺少基线中曾使用的规则 ID 时拒绝比较，请补齐规则或重新建立基线。规则值不写入报告，但摘要并不隐藏容易猜测的值，请勿在规则中保存凭据或私密内容。

## Python SDK

~~~python
from pathlib import Path

from apcheck import Target, assess, write_reports
from apcheck.rules import Rule, RuleSet

pack = RuleSet.load([Path("examples/rules")])
entry = Rule(
    id="LOCAL.STDIN",
    scope="python",
    severity="review",
    check="require",
    value="sys.stdin",
    message="检查示例脚本的输入方式。",
)
rules = RuleSet((*pack.rules, entry))
report = assess([Target(Path("examples/echo"))], rules=rules, gate="review")
write_reports(report, Path("reports/sdk-rules"))
~~~

RuleSet 使用冻结的规则元组，可在多个目标之间复用。每个目标的预算和统计独立。未传 rules 的调用沿用原有行为。
