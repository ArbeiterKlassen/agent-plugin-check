import {buildHistory, evidence, incomplete, inspector} from "./insights.js";

const $ = selector => document.querySelector(selector);
const root = document.documentElement;
function consumeToken() {
  const fragment = location.hash.slice(1);
  if (fragment) history.replaceState(null, "", "/");
  try {
    if (fragment) sessionStorage.setItem("console-token", fragment);
    return fragment || sessionStorage.getItem("console-token");
  } catch {
    // A browser that disables tab storage can still use the original launch link.
    return fragment;
  }
}
const token = consumeToken();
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
  unverified:["未核实","Unverified"],
  simulated:["模拟","Simulated"], manual:["手工","Manual"], none:["无","None"],
  targets:["目标","Targets"], files:["文件","Files"], errors:["错误","Errors"], reviews:["复核","Reviews"],
  blockers:["阻断","Blockers"], ignored:["忽略","Ignored"], planned:["计划","Planned"],
  completed:["完成","Completed"], probes:["探针","Probes"], regressions:["退化","Regressions"],
  retries:["重试","Retries"], recovered:["恢复","Recovered"], evidence:["宿主证据","Host evidence"],
  name:["名称","Name"], target:["插件","Plugin"], version:["版本","Version"], host:["宿主","Host"],
  host_version:["宿主版本","Host version"], source:["来源","Source"], status:["判定","Result"],
  reason:["说明","Reason"], rule:["规则","Rule"], file:["位置","File"], line:["行号","Line number"],
  severity:["等级","Severity"], message:["说明","Message"], authentication:["验签","Signature"],
  observed_at:["采集时间","Observed"], cycle:["轮次","Round"], probe:["探针","Probe"],
  metric:["指标","Metric"], samples:["样本","Samples"], statistic:["统计量","Statistic"],
  value:["本次","Value"], delta:["变化","Delta"], tolerance:["容差","Tolerance"],
  modified:["修改时间","Modified"], digest:["摘要前缀","Digest"], revision:["构建","Revision"],
  retain:["保留","Retain"], retest:["安排复测","Retest"], hold:["暂缓升级","Hold upgrade"],
  rollback:["评估回滚","Review rollback"], retire:["计划停用","Plan retirement"],
  hosts:["宿主回归","Hosts"], passed:["通过","Passed"], skipped:["跳过","Skipped"],
  phase:["阶段","Phase"], scope:["范围","Scope"],
  cycleProgress:["完成轮数","Completed cycles"],
  started:["开始时间","Started"], elapsed:["用时 (ms)","Time (ms)"], kind:["类型","Type"],
  requirement:["要求","Requirement"], prior:["对照记录","Reference"],
  "web-ui":["浏览器界面","Web UI"], "app-server":["应用服务","App server"],
  worker:["进程组","Worker"], report:["报告","Report"], matched:["可比性","Included"],
  any:["全部等级","All levels"], blocking:["阻断","Blocking"], waived:["已豁免","Waived"],
  blocks:["阻断状态","Blocking"], content:["说明或依据","Message or waiver"],
  appeared:["仅本次","Selected only"], changed:["有变化","Changed"],
  absent:["仅对照","Reference only"], same:["两次相同","Unchanged"],
  live:["临时复查不加入历史。","Temporary scans stay out of history."],
  truncated:["明细已截断。","Detail limit reached."],
  partial:["扫描范围不完整。","Incomplete scan scope."],
  ambiguous:["发现标识缺失或重复。","Missing or duplicate finding ids."],
  unbound:["增量门禁缺少可核对的基线标识。","Baseline identity unavailable for the new-only gate."],
  inconsistent:["计数或判定与明细不一致。","Totals or verdict do not match details."],
  invalid:["检查范围或必要字段不完整。","Incomplete check scope or fields."],
  identity:["缺版本或产物摘要。","Missing version or digest."],
  different:["检查范围不同。","Different check scope."]
}));
const tr = key => labels.get(key)?.[Number(english)] || key || "—";
const area = $("#details");
const plan = new Map();
const selections = new WeakMap();
function view(report) {
  if (!selections.has(report)) selections.set(report,{target:0, references:new Map(), filters:new Map(), metric:0});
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
function date(item, started = false) {
  return new Date((started && item.started_utc) || item.stamp).toLocaleString(
    english ? "en-GB" : "zh-CN", {hour12:false, dateStyle:"short", timeStyle:"medium"});
}
function place(item) {
  return "#"+item.slot+" · "+item.source;
}
function title(item) {
  if (item.kind === "benchmark") return item.workload + " · " + item.revision;
  if (item.kind === "soak") return item.source.split("/")[0] + " · " + tr("soak");
  if (item.kind === "hosts") {
    const hosts = [...new Set(item.runs.map(r=>r.host))].join(" / ");
    return tr("hosts")+" · "+hosts;
  }
  const first = item.inventory[0];
  const extra = Number(item.summary.targets) - 1;
  const suffix = extra > 0 ? t("等 "+(extra+1)+" 项","· "+extra+" more") : "";
  return first ? [first.name,first.version,suffix].filter(Boolean).join(" ") : item.source;
}
function needsReview(item) {
  return !!(item.status !== "pass" || incomplete(item) ||
    Number(item.summary.reviews) > 0 || item.inventory?.some(r => r.errors || r.evidence !== "verified"));
}
function verdict(item) {
  if (item.status === "pass" && incomplete(item)) {
    return node("span", t("原判通过 · 需复核","Reported pass · review"), "badge warn");
  }
  return badge(item.status);
}
function searchable(item) {
  const previous = searchIndex.get(item);
  if (previous?.english === english) return previous.text;
  const tokens = [title(item), place(item), tr(item.kind), item.kind, tr(item.status), item.status,
    item.version, item.gate, item.revision, item.lane];
  for (const key of ["inventory","findings","probes","runs","compatibility","comparisons"]) {
    for (const row of item[key] || []) {
      for (const [field,value] of Object.entries(row)) {
        if (typeof value !== "string" || ["content","series","build"].includes(field)) continue;
        tokens.push(value);
        if (["status","severity","scope","evidence"].includes(field)) tokens.push(tr(value));
      }
    }
  }
  const text = tokens.join(" ").toLowerCase();
  searchIndex.set(item,{english,text});
  return text;
}
const searchIndex = new WeakMap();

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
      else if (key === "source" && ["recorded","manual","simulated","none"].includes(value)) td.textContent = tr(value);
      else td.textContent = value === 0 ? 0 : value || "—";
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
  if (!row.build || incomplete(report)) {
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
function openRun(report,run) {
  const query = $("#query").value.toLowerCase().trim();
  if (query && !searchable(report).includes(query)) $("#query").value = "";
  view(report).driver = report.runs.indexOf(run);
  selected = report;
  render();
  $("#history [aria-pressed=true]").scrollIntoView({block:"nearest"});
  const driver = area.querySelector(".driver[aria-pressed=true]");
  driver.focus({preventScroll:true});
  driver.scrollIntoView({block:"center"});
}
const insights = inspector({node,t,tr,badge,table,choice,date,view,place,openRun});

function compareBuild(parent, report, row) {
  parent.replaceChildren();
  const history = buildHistory(items,report,row);
  const identity = node("div","","row identity");
  if (row.artifact_sha256) {
    const digest = node("details","","digest");
    digest.append(node("summary","SHA-256 · "+row.artifact_sha256.slice(0,12)+"…"),
      node("code",row.artifact_sha256,"location"));
    identity.append(digest);
  } else identity.append(node("small",t("未绑定产物摘要","No artifact digest")));
  identity.append(node("span",tr("evidence")+" · "+tr(evidence(report,row)),"evidence"));
  parent.append(identity);
  if (history.multiple) {
    parent.append(node("p",t("同一版本出现多个产物摘要。请核对构建来源，逐包复测。",
      "Several builds share this version. Check provenance and retest each digest."),"warn"));
  }
  const controls = node("div","","controls"), body = node("div","","comparison");
  parent.append(controls,body);
  const references = view(report).references;
  let previous = null, selectReference;
  if (history.alternatives.length) {
    const options = [["",t("不选对照","No reference")]];
    for (const [i,run] of history.alternatives.entries()) {
      options.push([i,[run.row.version,run.row.artifact_sha256.slice(0,10),date(run.report),place(run.report)].join(" · ")]);
    }
    const input = choice(controls,t("对照记录","Reference report"),options,value=>{
      previous = value === "" ? null : history.alternatives[Number(value)];
      references.set(row,previous?.report);
      insights.comparison(body,report,row,history,previous,selectReference);
    });
    input.id = "baseline";
    selectReference = run => {
      input.selectedIndex = history.alternatives.indexOf(run) + 1;
      input.onchange();
      input.focus({preventScroll:true});
    };
    const saved = references.has(row) ? references.get(row) : history.previous?.report;
    const index = history.alternatives.findIndex(r=>r.report === saved);
    input.selectedIndex = index + 1;
    previous = history.alternatives[index] || null;
  }
  disposition(controls,row,report);
  insights.comparison(body,report,row,history,previous,selectReference);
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
    const fold = node("details","","fold");
    fold.append(node("summary",t("插件清单","Inventory")+" · "+item.inventory.length));
    const inventory = item.inventory.map(row=>({...row, evidence:evidence(item,row)}));
    table(fold,t("报告目标","Report targets"),inventory,["name","host","version","files","skipped","errors","reviews","evidence"]);
    area.append(fold);
  } else {
    insights.findings(area,item);
  }
  table(area,t("探针","Probes"),item.probes,["name","status","reason"]);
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
  header.append(node("h2",title(item)),verdict(item));
  const folder = item.live ? t("静态复查","Static scan") :
    t("目录 ","Root ")+item.collection;
  const stamp = item.started_utc && Number.isFinite(Date.parse(item.started_utc))
    ? t("开始 ","Started ")+date(item,true) : t("修改 ","Modified ")+date(item);
  area.append(header, node("p",[folder,place(item),stamp,item.version].filter(Boolean).join(" · "),"dim"));
  if (item.truncated) area.append(node("p",t("明细已截断，完整结果见原始报告。","Details truncated. See the original report."),"warn"));
  if (item.duplicate) area.append(node("p",t("同目录有完全相同的副本，历史趋势只计一份。",
    "Identical copies in this root count only once in trends."),"warn"));
  const counts = Object.entries(item.summary).filter(([,v])=>v !== "").map(([k,v])=>tr(k)+" "+v);
  const totals = node("div","","row counts");
  totals.append(node("p", counts.join("　"), "summary"));
  if (item.kind === "audit" && (item.inventory.length || item.findings.length)) {
    const jump = node("button",t("定位问题 ↓","Findings ↓"),"link-button");
    jump.onclick = () => {
      const section = area.querySelector(".findings");
      (section.querySelector("#issue-query") || section).focus({preventScroll:true});
      section.scrollIntoView({block:"start"});
    };
    totals.append(jump);
  }
  area.append(totals);
  if (item.kind === "audit") audit(item);
  else if (item.kind === "benchmark") insights.benchmark(area,item,items);
  else if (item.kind === "hosts") insights.hosts(area,item,items);
  else insights.soak(area,item,items);
}
function render() {
  const query = $("#query").value.toLowerCase().trim();
  const shown = items.filter(r => (kind === "all" || kind === r.kind) &&
    (!$("#attention").checked || needsReview(r)) &&
    (!query || searchable(r).includes(query)));
  if (!shown.includes(selected)) selected = shown[0];
  $("#count").textContent = shown.length + " / " + items.length;
  $("#history").replaceChildren(...shown.map(item=>{
    const button = node("button"), line = node("div","","row");
    button.setAttribute("aria-pressed", String(item===selected));
    line.append(node("small","#"+item.slot+"  ·  "+tr(item.kind)),verdict(item));
    button.append(line,node("strong",title(item)),node("small",date(item)));
    button.title = place(item);
    button.onclick = ()=>{
      selected = item;
      for (const b of $("#history").children) b.setAttribute("aria-pressed", String(b===button));
      detail(item);
      if (matchMedia("(max-width:780px)").matches) area.scrollIntoView({block:"start"});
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
  $("#query").placeholder = t("插件、版本、规则或宿主","Plugin, version, rule or host");
  const names = new Set(items.flatMap(r=>r.inventory?.map(p=>r.collection+"/"+(p.series || p.name)) || []));
  const metrics = [[t("报告总数","Reports"),items.length],[t("插件分组","Plugin groups"),names.size],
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
  const warningBox = $("#warnings");
  warningBox.replaceChildren();
  if (warnings.length) {
    const group = node("details");
    group.append(node("summary",t("目录读取提示","Catalog notices")+" · "+warnings.length));
    for (const text of warnings) group.append(node("p",showWarning(text)));
    warningBox.append(group);
  }
  renderPlan();
  render();
}
async function load(path) {
  busy = true;
  $("#sync").textContent = t("正在读取…","Loading…");
  $("#refresh").disabled = $("#scan").disabled = true;
  try {
    if (!token) throw new Error();
    const res = await fetch(path,{method:"POST",headers:{Authorization:"Bearer "+token}});
    if (!res.ok) throw new Error();
    const data = await res.json();
    items = data.items;
    items.forEach((item,i)=>{item.slot = i+1;});
    const scan = path === "/scan" && items.find(item=>item.live);
    if (scan) {
      // Scans are temporary. Keep the requested result visible even when the
      // previous history query or report category would have hidden it.
      selected = scan;
      $("#query").value = "";
      $("#attention").checked = false;
      selectKind("all");
    } else if (selected) {
      const same = items.filter(r => r.collection === selected.collection && r.kind === selected.kind &&
        r.source === selected.source && r.stamp === selected.stamp && r.live === selected.live);
      selected = same.length === 1 ? same[0] : null;
    }
    warnings = data.warnings;
    $("#scan").hidden = !data.plugins.length;
    $("#scan").title = data.plugins.join(" · ");
    updated = new Date();
    failed = false;
  } catch {
    failed = true;
    items = [];
    warnings = [];
    $("#scan").hidden = true;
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
function selectKind(next) {
  kind = next;
  for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-pressed",String(b.dataset.kind === next));
}
for (const tab of document.querySelectorAll("nav button")) tab.onclick = ()=>{
  selectKind(tab.dataset.kind);
  render();
};
load("/catalog");
