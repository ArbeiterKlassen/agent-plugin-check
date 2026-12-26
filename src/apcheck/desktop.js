"use strict";

const $ = selector => document.querySelector(selector);
const root = document.documentElement;
const token = location.hash.slice(1) || sessionStorage.getItem("console-token");
if (location.hash) {
  sessionStorage.setItem("console-token", token);
  history.replaceState(null, "", "/");
}
root.dataset.theme = matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light";

let english = !navigator.language.toLowerCase().startsWith("zh");
const t = (zh, en) => english ? en : zh;
const labels = new Map(Object.entries({
  all:["全部","All"], audit:["插件","Plugins"], soak:["稳定性","Soak"], benchmark:["性能","Benchmark"],
  pass:["通过","Pass"], fail:["未通过","Fail"], failed:["失败","Failed"], error:["错误","Error"],
  review:["需复核","Review"], baseline:["基线","Baseline"], incompatible:["不可比","Incompatible"],
  insufficient:["样本不足","Insufficient"], regression:["退化","Regression"], missing:["缺失","Missing"],
  unconfirmed:["未确认","Unconfirmed"], mismatch:["不匹配","Mismatch"], incomplete:["不完整","Incomplete"],
  unsigned:["未验签","Unsigned"], verified:["已验签","Verified"], recorded:["实机","Recorded"],
  simulated:["模拟","Simulated"], manual:["手工","Manual"], none:["无","None"],
  targets:["目标","Targets"], files:["文件","Files"], errors:["错误","Errors"], reviews:["复核","Reviews"],
  blockers:["阻断","Blockers"], ignored:["忽略","Ignored"], planned:["计划","Planned"],
  completed:["完成","Completed"], probes:["探针","Probes"], regressions:["退化","Regressions"],
  retries:["重试","Retries"], recovered:["恢复","Recovered"], evidence:["宿主证据","Host evidence"],
  name:["名称","Name"], target:["插件","Plugin"], version:["版本","Version"], host:["宿主","Host"],
  host_version:["宿主版本","Host version"], source:["来源","Source"], status:["判定","Result"],
  reason:["说明","Reason"], rule:["规则","Rule"], file:["位置","File"], line:["行","Line"],
  severity:["等级","Severity"], message:["说明","Message"], authentication:["验签","Signature"],
  observed_at:["采集时间","Observed"], cycle:["轮次","Round"], probe:["探针","Probe"],
  metric:["指标","Metric"], samples:["样本","Samples"], statistic:["统计量","Statistic"],
  value:["本次","Value"], delta:["变化","Delta"], tolerance:["容差","Tolerance"],
  modified:["修改时间","Modified"], digest:["摘要前缀","Digest"], revision:["构建","Revision"],
  retain:["保留","Retain"], retest:["安排复测","Retest"], hold:["暂缓升级","Hold upgrade"],
  rollback:["评估回滚","Review rollback"], retire:["计划停用","Plan retirement"]
}));
const tr = key => labels.get(key)?.[Number(english)] || key || "—";
const area = $("#details");
const plan = new Map();
const selections = new WeakMap();
function view(report) {
  if (!selections.has(report)) selections.set(report,{target:0, references:new Map(), metric:0});
  return selections.get(report);
}
let items = [], kind = "all", selected, warnings = [], updated, failed = false, busy = false;

function node(tag, value = "", css = "") {
  const el = document.createElement(tag);
  el.textContent = value;
  el.className = css;
  return el;
}
function badge(status) {
  const tone = ["pass","verified"].includes(status) ? "ok" :
    ["regression","fail","failed","error","mismatch"].includes(status) ? "bad" : "warn";
  return node("span", tr(status), "badge " + tone);
}
function date(item) {
  return new Date(item.stamp).toLocaleString(english ? "en-GB" : "zh-CN", {hour12:false});
}
function title(item) {
  if (item.kind === "benchmark") return item.workload + " · " + item.revision;
  if (item.kind === "soak") return item.source.split("/")[0] + " · " + tr("soak");
  const first = item.inventory[0];
  return first ? first.name + (item.inventory.length > 1 ? "  × " + item.summary.targets :
    " " + first.version) : item.source;
}
function needsReview(item) {
  return item.status !== "pass" || Number(item.summary.reviews) > 0 || item.truncated ||
    item.inventory?.some(row => row.errors || row.evidence !== "verified");
}

const numeric = new Set(["value","baseline","delta","tolerance"]);
const states = new Set(["status","evidence","authentication","severity"]);
function table(parent, heading, rows, columns) {
  if (!rows.length) return;
  const wrap = node("div","","table"), grid = node("table"), head = grid.createTHead().insertRow();
  wrap.tabIndex = 0;
  wrap.setAttribute("aria-label", heading);
  for (const key of columns) head.append(node("th", tr(key)));
  const body = grid.createTBody();
  for (const row of rows) {
    const cells = body.insertRow();
    for (const key of columns) {
      const td = cells.insertCell(), value = row[key];
      if (states.has(key)) td.append(badge(value));
      else if (numeric.has(key) && value && Number.isFinite(Number(value)))
        td.textContent = String(Number(Number(value).toPrecision(8)));
      else td.textContent = key === "source" ? tr(value) : (value === 0 ? 0 : value || "—");
    }
  }
  wrap.append(grid);
  parent.append(node("h3", heading), wrap);
}
function choice(parent, label, options, change) {
  const field = node("label", label), input = node("select");
  for (const [value,text] of options) input.add(new Option(text, value));
  input.onchange = () => change(input.value);
  field.append(input);
  parent.append(field);
  return input;
}

function renderPlan() {
  $("#pending").textContent = plan.size;
  $("#export").disabled = plan.size === 0;
  const queue = $("#queue");
  queue.replaceChildren();
  for (const [id, row] of plan) {
    const line = node("div","","row");
    const button = node("button",t("移除标记","Remove"));
    button.onclick = () => {plan.delete(id); renderPlan();};
    line.append(node("strong", row.name + " " + row.version),
      node("code",row.host + " · " + row.artifact_sha256.slice(0,12)),
      node("span",tr(row.action)), button);
    queue.append(line);
  }
  const action = $("#action");
  if (action) action.value = plan.get(action.dataset.build)?.action || "";
}
$("#export").onclick = () => {
  const payload = {schema:"apcheck.plan/1", decisions:[...plan.values()]};
  const link = node("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)], {type:"application/json"}));
  link.download = "apcheck-plan.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
};

function disposition(parent, row, report) {
  if (!row.build || report.truncated) {
    parent.append(node("p", t("需完整报告、版本及产物摘要才能标记。可重新运行 apcheck --fingerprint。",
      "Marking requires a complete report, version and digest. Rerun apcheck --fingerprint."), "dim"));
    return;
  }
  const actions = ["retain","retest","hold","rollback","retire"];
  const options = [["",t("未标记","No decision")], ...actions.map(key => [key, tr(key)])];
  const control = choice(parent,t("处置意向 · 只做标记","Decision · notes only"), options, action => {
    if (action) {
      const {name,host,version,artifact_sha256,evidence} = row;
      plan.set(row.build,{name,host,version,artifact_sha256,evidence,action,
        report_status:report.status, report_stamp:report.stamp, noted_at:new Date().toISOString()});
    } else plan.delete(row.build);
    renderPlan();
  });
  control.id = "action";
  control.dataset.build = row.build;
  control.value = plan.get(row.build)?.action || "";
}
function compareBuild(parent, report, row) {
  parent.replaceChildren();
  const timeline = [];
  if (row.series) {
    for (const other of items) {
      const match = other.inventory?.find(p => p.series === row.series);
      if (match) timeline.push({report:other, row:match});
    }
  }
  const header = node("div","","row");
  header.append(node("strong", row.name + " " + (row.version || "—")), badge(row.evidence));
  const subtitle = node("p", (row.host || "—") + " · " + (row.artifact_sha256 || t("无摘要","No digest")), "dim digest");
  parent.append(header, subtitle);
  const controls = node("div","","controls"), changes = node("div","","changes");
  parent.append(controls, changes);
  const alternatives = timeline.filter(x => x.report !== report && !x.report.truncated);
  if (alternatives.length && !report.truncated) {
    const options = alternatives.map(({row,report},i) =>
      [i, [row.version || "—", row.artifact_sha256.slice(0,10), date(report), report.source].join(" · ")]);
    const baseline = choice(controls, t("对照记录","Reference report"), options, update);
    baseline.id = "baseline";
    const references = view(report).references;
    const previous = references.get(row) ?? alternatives.findIndex(x => x.report.stamp < report.stamp);
    if (previous >= 0) baseline.selectedIndex = previous;
    function update() {
      references.set(row,baseline.selectedIndex);
      const prior = alternatives[baseline.selectedIndex].row;
      changes.replaceChildren();
      for (const key of ["errors","reviews","files"]) {
        const card = node("div"), current = row[key], old = prior[key];
        const diff = Number(current) - Number(old);
        const delta = current === "" || old === "" || !Number.isFinite(diff) ? "—" : (diff > 0 ? "+" : "") + diff;
        card.append(node("small",tr(key)),node("b",(old === "" ? "—" : old) + " → " + (current === "" ? "—" : current)),
          node("span",delta, key !== "files" && diff > 0 ? "bad" : "dim"));
        changes.append(card);
      }
    }
    update();
  }
  disposition(controls, row, report);
  if (row.version && row.build && timeline.some(x =>
    x.row.version === row.version && x.row.build && x.row.build !== row.build)) {
    parent.append(node("p",t("同一版本出现多个产物摘要。请核对构建来源，逐包复测。",
      "Several builds share this version. Check provenance and retest each digest."),"warn"));
  }
  parent.append(node("p",t("同来源、同名记录按修改时间排列。比较的是发现数量，检查范围可能不同。证据取自原报告，工作台不重新验签。",
    "Matched by source and name, ordered by modification time. Counts may reflect different scopes. Signatures are reported, not rechecked."),"dim"));
  if (timeline.length > 1) {
    const history = timeline.map(({row,report}) => ({
      ...row, modified:date(report), digest:row.artifact_sha256.slice(0,12)
    }));
    table(parent,t("版本趋势","Version history"),history,["modified","version","digest","errors","reviews","evidence"]);
  }
  table(parent,t("宿主记录","Host observations"),report.compatibility.filter(r=>r.target===row.name),
    ["host","host_version","status","authentication","source","observed_at","reason"]);
}

function audit(item) {
  if (item.inventory.length) {
    const panel = node("section","","build"), content = node("div");
    const options = item.inventory.map((row,i)=>[i,row.name+" · "+(row.version || "—")]);
    const selection = view(item);
    if (options.length > 1) {
      const target = choice(panel,t("查看插件","Inspect plugin"), options, i => {
        selection.target = Number(i);
        compareBuild(content,item,item.inventory[i]);
      });
      target.id = "target";
      target.selectedIndex = selection.target;
    }
    panel.append(content);
    area.append(panel);
    compareBuild(content,item,item.inventory[selection.target]);
  }
  table(area,t("插件清单","Inventory"),item.inventory,["name","host","version","files","errors","reviews","evidence"]);
  table(area,t("报告发现","Report findings"),item.findings,["severity","target","rule","file","line","message","ignored"]);
  table(area,t("探针","Probes"),item.probes,["name","status","reason"]);
}

function benchmark(item) {
  area.append(node("p",item.lane + " · " + item.workload,"dim"));
  table(area,t("性能对照","Performance comparison"),item.comparisons,
    ["probe","metric","statistic","samples","baseline","value","delta","tolerance","status"]);
  const comparable = data => data.kind === "benchmark" && data.series === item.series &&
    ["baseline","pass","regression"].includes(data.status) && !data.truncated;
  const history = items.filter(comparable);
  if (!item.series || !comparable(item) || !item.comparisons.length || history.length < 2) {
    area.append(node("p",t("缺少相同环境和输入下的完整可比记录。","No complete series with the same environment and inputs."),"dim"));
    return;
  }
  const section = node("section","","build"), trend = node("div");
  section.append(node("h3",t("同环境趋势","Matched runs")));
  const metric = choice(section, t("选择指标","Metric"), item.comparisons.map((row,i)=>
    [i, [row.probe,row.metric,row.statistic].join(" · ")]), draw);
  metric.selectedIndex = view(item).metric;
  section.append(trend);
  area.append(section);
  function draw(index) {
    view(item).metric = Number(index);
    const selected = item.comparisons[index];
    const points = [];
    for (const run of history) {
      const entry = run.comparisons.find(r => ["probe","metric","statistic"].every(k => r[k] === selected[k]));
      if (entry?.value && Number.isFinite(Number(entry.value)) && Number(entry.value) >= 0) {
        points.push({run,entry});
      }
    }
    trend.replaceChildren();
    if (points.length < 2) {
      trend.append(node("p",t("此指标无其他可比记录。","No other runs for this metric."),"dim"));
      return;
    }
    const max = points.reduce((v,p)=>Math.max(v,Number(p.entry.value)),0) || 1;
    for (const {run,entry} of points) {
      const line = node("div","","point" + (item === run ? " current" : ""));
      const bar = node("meter");
      bar.setAttribute("aria-label",run.revision + " · " + entry.metric);
      bar.max = max;
      bar.value = Number(entry.value);
      line.append(node("strong",run.revision), bar, node("code",entry.value),
        node("small",date(run)+" · n="+entry.samples));
      trend.append(line);
    }
    trend.append(node("p",t("图示为历史测量值。各批判定使用各自的策略和基线。","Historical values only. Each run used its own policy and baseline."),"dim"));
  }
  draw(metric.selectedIndex);
}

function detail(item) {
  area.replaceChildren();
  if (!item) {
    area.append(node("h2", items.length ? t("没有匹配的记录","No matches") : t("尚无报告","No reports yet")),
      node("p", items.length ? t("更换搜索词或取消筛选。","Change your search or filters.") :
        t("选择静态复查，或将报告放入指定目录并刷新。","Run a static scan or add reports to the configured folder and refresh."),"dim"));
    return;
  }
  const header = node("div","","row");
  header.append(node("h2",title(item)),badge(item.status));
  area.append(header, node("p",item.source + "  ·  " + date(item) + (item.live ? " · "+t("静态复查","Static scan") : ""),"dim"));
  if (item.truncated) area.append(node("p",t("明细已截断，完整结果见原始报告。","Details truncated. See the original report."),"warn"));
  const counts = Object.entries(item.summary).filter(([,v])=>v).map(([k,v])=>tr(k)+" "+v);
  area.append(node("p", counts.join("　"), "summary"));
  if (item.kind === "audit") audit(item);
  else if (item.kind === "benchmark") benchmark(item);
  else table(area,t("运行明细","Runs"),item.runs,["cycle","name","kind","status","reason"]);
}
function render() {
  const query = $("#query").value.toLowerCase().trim();
  const shown = items.filter(r => (kind === "all" || kind === r.kind) &&
    (!$("#attention").checked || needsReview(r)) &&
    (!query || JSON.stringify(r).toLowerCase().includes(query)));
  if (!shown.includes(selected)) selected = shown[0];
  $("#count").textContent = shown.length + " / " + items.length;
  $("#history").replaceChildren(...shown.map(item=>{
    const button = node("button"), line = node("div","","row");
    button.setAttribute("aria-pressed", String(item===selected));
    line.append(node("small",tr(item.kind)),badge(item.status));
    button.append(line,node("strong",title(item)),node("small",date(item)));
    button.onclick = ()=>{
      selected = item;
      for (const b of $("#history").children) b.setAttribute("aria-pressed", String(b===button));
      detail(item);
    };
    return button;
  }));
  detail(selected);
}

function showWarning(message) {
  if (!english) return message;
  return message.replace(/^达到目录扫描上限，结果可能不完整$/, "Directory scan limit reached. Results may be incomplete.")
    .replace(/^仅展示最近 (\d+) 份报告$/, "Showing the latest $1 reports.")
    .replace(/^无法完整读取目录 · /, "Could not read all entries · ")
    .replace(/^已跳过无法解析或超限的报告 · /, "Skipped an unreadable or oversized report · ")
    .replace(/^无法复查 · /, "Static scan failed · ");
}
function translate() {
  root.lang = english ? "en" : "zh-CN";
  document.title = t("验收工作台","Workbench") + " · Agent Plugin Check";
  for (const el of document.querySelectorAll("[data-en]")) {
    el.dataset.zh ??= el.textContent;
    el.textContent = t(el.dataset.zh,el.dataset.en);
  }
  for (const tab of document.querySelectorAll("nav button")) tab.textContent = tr(tab.dataset.kind);
  $("#language").textContent = t("English","中文");
  $("#language").lang = t("en","zh-CN");
  $("nav").setAttribute("aria-label",t("报告类型","Report type"));
  $("#metrics").setAttribute("aria-label",t("当前目录统计","Catalog overview"));
  $("#theme").setAttribute("aria-label",t("切换明暗主题","Toggle theme"));
  $("#query").setAttribute("aria-label",t("搜索","Search"));
  $("#query").placeholder = t("查插件、版本或报告","Plugin, version or report");
  const names = new Set(items.flatMap(r=>r.inventory?.map(p=>p.series || p.name) || []));
  const metrics = [[t("报告总数","Reports"),items.length],[t("插件","Plugins"),names.size],
    [t("需关注的报告","Needs attention"),items.filter(needsReview).length,"warn"],
    [t("性能退化报告","Regressions"),items.filter(r=>r.kind==="benchmark" && r.status==="regression").length,"bad"]];
  $("#metrics").replaceChildren(...metrics.map(([label,value,tone])=>{
    const cell = node("div","","metric");
    cell.append(node("div",label,"dim"),node("b",value,value ? tone || "" : ""));
    return cell;
  }));
  $("#sync").textContent = busy ? t("正在读取…","Loading…") : failed ?
    t("读取失败，请重新打开启动链接","Could not load reports. Reopen the launch link.") :
    t("更新于 ","Updated ") + updated?.toLocaleTimeString(root.lang);
  $("#warnings").replaceChildren(...warnings.map(w=>node("p",showWarning(w))));
  renderPlan();
  render();
}
async function load(path) {
  busy = true;
  $("#sync").textContent = t("正在读取…","Loading…");
  $("#refresh").disabled = $("#scan").disabled = true;
  try {
    const res = await fetch(path,{method:"POST",headers:{Authorization:"Bearer "+token}});
    if (!res.ok) throw new Error();
    const data = await res.json();
    items = data.items;
    warnings = data.warnings;
    $("#scan").hidden = !data.plugins.length;
    $("#scan").title = data.plugins.join(" · ");
    updated = new Date();
    failed = false;
  } catch {
    failed = true;
    items = [];
    warnings = [];
  } finally {
    busy = false;
    $("#refresh").disabled = $("#scan").disabled = false;
    translate();
  }
}
$("#language").onclick = () => {english = !english; translate();};
$("#refresh").onclick = () => load("/catalog");
$("#scan").onclick = () => load("/scan");
$("#theme").onclick = () => {root.dataset.theme = root.dataset.theme==="light" ? "dark" : "light";};
$("#query").oninput = $("#attention").onchange = render;
for (const tab of document.querySelectorAll("nav button")) tab.onclick = ()=>{
  kind = tab.dataset.kind;
  for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-pressed",String(tab===b));
  render();
};
load("/catalog");
