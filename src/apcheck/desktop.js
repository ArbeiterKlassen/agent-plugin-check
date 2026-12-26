"use strict";
const $ = selector => document.querySelector(selector);
const root = document.documentElement;
const token = location.hash.slice(1) || sessionStorage.getItem("console-token");
if (location.hash) {
  sessionStorage.setItem("console-token", token);
  history.replaceState(null, "", "/");
}
root.dataset.theme = matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light";
let items = [], kind = "all", selected;
const types = {audit:"插件", soak:"稳定性", benchmark:"性能"};
const labels = new Map(Object.entries({
  pass:"通过", fail:"未通过", failed:"失败", baseline:"基线", insufficient:"样本不足",
  incompatible:"不可比", regression:"回退", unconfirmed:"未确认", review:"需复核",
  unsigned:"未验签", verified:"已验签", missing:"缺失", error:"错误"
}));
const totals = {
  targets:"目标", files:"文件", errors:"错误", reviews:"复核", blockers:"阻断", ignored:"忽略",
  planned:"计划", completed:"完成", probes:"探针", regressions:"回退", insufficient:"样本不足",
  failed:"失败", retries:"重试", recovered:"恢复"
};
const needsReview = item => item.status !== "pass" || Number(item.summary.reviews) > 0 ||
  item.truncated || item.compatibility?.some(row => row.status !== "pass" || row.authentication !== "verified");
const date = item => new Date(item.stamp).toLocaleString("zh-CN", {hour12:false});
const measurements = new Set(["value","baseline","delta","tolerance"]);
function display(key, value) {
  if (!value) return "—";
  if (!measurements.has(key) || !Number.isFinite(Number(value))) return value;
  return String(Number(Number(value).toPrecision(8)));
}
function node(tag, value = "", css = "") {
  const el = document.createElement(tag);
  el.textContent = value;
  el.className = css;
  return el;
}
function badge(status) {
  const tone = ["pass","verified"].includes(status) ? "ok" :
    ["regression","fail","failed","error"].includes(status) ? "bad" : "warn";
  return node("span", labels.get(status) || status || "未验签", "badge " + tone);
}
function title(item) {
  if (item.kind === "benchmark") return item.workload + " · " + item.revision;
  if (item.kind === "soak") return item.source.split("/")[0] + " · 稳定性";
  const first = item.inventory[0];
  return first ? first.name + (item.inventory.length > 1 ? " 等 " + item.summary.targets + " 项" :
    " " + first.version) : item.source;
}
function table(heading, rows, columns) {
  if (!rows?.length) return;
  const wrap = node("div","","table"), grid = node("table"), head = grid.createTHead().insertRow();
  for (const label of Object.values(columns)) head.append(node("th", label));
  const body = grid.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const key of Object.keys(columns)) {
      const td = tr.insertCell();
      if (["status","authentication","severity"].includes(key)) td.append(badge(row[key]));
      else td.textContent = display(key, row[key]);
    }
  }
  wrap.append(grid);
  $("#details").append(node("h3", heading), wrap);
}
function detail(item) {
  const area = $("#details");
  area.replaceChildren();
  if (!item) {
    area.append(node("h2", items.length ? "没有匹配的记录" : "尚无报告"),
      node("p", items.length ? "更换搜索词或取消筛选。" : "选择静态复查，或将报告放入指定目录并刷新。","dim"));
    return;
  }
  const header = node("div","","row");
  header.append(node("h2",title(item)),badge(item.status));
  area.append(header, node("p",item.source + "  ·  " + date(item),"dim"));
  if (item.truncated) area.append(node("p","明细已截断，完整结果见原始报告。","warn"));
  area.append(node("h3", Object.entries(item.summary).map(([k,v]) => totals[k]+" "+v).join("　")));
  if (item.kind === "audit") {
    table("插件清单",item.inventory,{name:"插件",host:"来源",version:"版本",files:"文件"});
    table("宿主记录",item.compatibility,{target:"插件",host:"宿主",host_version:"版本",status:"判定",authentication:"证据",reason:"说明"});
    if (!item.compatibility.length) area.append(node("p","未提供宿主兼容记录。","dim"));
    table("发现",item.findings,{severity:"等级",target:"插件",rule:"规则",file:"位置",line:"行",message:"说明",ignored:"忽略原因"});
    table("探针",item.probes,{name:"名称",status:"状态",reason:"说明"});
    const targets = new Set(item.inventory.map(r=>r.name));
    const timeline = items.filter(r=>r.kind==="audit").flatMap(r=>
      r.inventory.filter(p=>targets.has(p.name)).map(p=>({...p, date:date(r),
        digest:p.artifact_sha256.slice(0,12), status:r.status})));
    if (timeline.length > targets.size) table("同名插件版本历史 · 判定属于整份报告",timeline,
      {date:"时间",name:"插件",version:"版本",digest:"摘要前缀",status:"报告"});
  } else if (item.kind === "benchmark") {
    area.append(node("p",item.lane + " · " + item.workload,"dim"));
    table("性能对照",item.comparisons,{probe:"探针",metric:"指标",statistic:"统计量",baseline:"基线",value:"本次",delta:"变化",tolerance:"容差",status:"判定"});
  } else {
    table("运行明细",item.runs,{cycle:"轮次",name:"探针",kind:"类型",status:"结果",reason:"说明"});
  }
}
function render() {
  const query = $("#query").value.toLowerCase().trim();
  const shown = items.filter(r=>(kind==="all" || kind===r.kind) &&
    (!$("#attention").checked || needsReview(r)) &&
    (!query || JSON.stringify(r).toLowerCase().includes(query)));
  if (!shown.includes(selected)) selected = shown[0];
  $("#count").textContent = shown.length + " / " + items.length;
  $("#history").replaceChildren(...shown.map(item=>{
    const button = node("button"), line = node("div","","row");
    button.setAttribute("aria-pressed", String(item===selected));
    line.append(node("small",types[item.kind]),badge(item.status));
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
async function load(path) {
  $("#sync").textContent = "正在读取…";
  $("#refresh").disabled = $("#scan").disabled = true;
  try {
    const res = await fetch(path,{method:"POST",headers:{Authorization:"Bearer "+token}});
    if (!res.ok) throw new Error();
    const data = await res.json();
    items = data.items;
    $("#warnings").replaceChildren(...data.warnings.map(w=>node("p",w)));
    $("#scan").hidden = !data.plugins.length;
    $("#scan").title = data.plugins.join(" · ");
    $("#sync").textContent = "更新于 " + new Date().toLocaleTimeString("zh-CN");
    const names = new Set(items.flatMap(r=>r.inventory?.map(p=>p.name) || []));
    const metrics = [["报告总数",items.length],["插件名称",names.size],
      ["需关注的报告",items.filter(needsReview).length,"warn"],
      ["性能回退报告",items.filter(r=>r.kind==="benchmark" && r.status==="regression").length,"bad"]];
    $("#metrics").replaceChildren(...metrics.map(([label,value,tone])=>{
      const cell = node("div","","metric");
      cell.append(node("div",label,"dim"),node("b",value,value ? tone || "" : ""));
      return cell;
    }));
    render();
  } catch {
    $("#sync").textContent = "读取失败，检查本机服务并重新打开启动链接";
  } finally {
    $("#refresh").disabled = $("#scan").disabled = false;
  }
}
$("#refresh").onclick = ()=>load("/catalog");
$("#scan").onclick = ()=>load("/scan");
$("#theme").onclick = ()=>{root.dataset.theme = root.dataset.theme==="light" ? "dark" : "light";};
$("#query").oninput = $("#attention").onchange = render;
for (const tab of document.querySelectorAll("nav button")) tab.onclick = ()=>{
  kind = tab.dataset.kind;
  for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-pressed",String(tab===b));
  render();
};
load("/catalog");
