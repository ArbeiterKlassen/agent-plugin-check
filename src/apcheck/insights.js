// Data projected by catalog.py has already passed file, size and schema checks.
// All DOM labels in this module are text. A locator never opens a file or URI.

const stamp = row => Date.parse(row.started_utc || row.stamp);
const runOrder = (a, b) => stamp(a) - stamp(b) || a.slot - b.slot;
const number = n => Number(n.toPrecision(8)).toString();
const keys = ["errors", "reviews", "blockers", "files"];

// Driver reason codes are diagnostic labels, never a signature assertion.
const phases = new Map(Object.entries({
  discover:["发现安装","Discover"], preflight:["预检","Preflight"], launch:["启动","Launch"],
  initialize:["初始化","Initialize"], register:["工具注册","Register tools"],
  seed:["准备合成历史","Create test history"], restore:["恢复历史","Restore history"], switch:["切换会话","Switch sessions"],
  history:["逐轮核对","Check every turn"], return:["返回原会话","Return to session"], reload:["刷新","Reload"],
  cleanup:["结束测试","Cleanup"], complete:["完成","Complete"]
}));
const reasons = new Map(Object.entries({
  ready:["前置条件满足。计划仍需执行。","Prerequisites met. Execution is still required."],
  verified:["计划范围内的检查已完成。","The planned checks completed."],
  "not-found":["未发现宿主。请核对安装位置。","Host not found. Check the installation path."],
  "multiple-installations":["发现多个安装位置，请先确认目标版本。","Multiple installations. Confirm the intended version."],
  "unsupported-version":["宿主版本不符合配置或无法识别。","The host version does not match the profile or could not be determined."],
  "unsupported-platform":["当前驱动不支持此操作系统。","This driver does not support the current OS."],
  "invalid-installation":["安装不完整或身份不匹配。请核对安装包。","Check installation integrity and identity."],
  "missing-dependency":["缺少依赖。请按驱动文档检查执行环境。","Check required dependencies in the driver documentation."],
  "plan-changed":["执行环境发生变化，请重新生成并核对计划。","The plan changed. Generate and review it again."],
  timeout:["阶段超时。请确认该步骤实际完成后再重试。","Timed out. Check the stage outcome before retrying."],
  "protocol-error":["响应格式不符合预期，请核对宿主和驱动版本。","Unexpected response. Compare host and driver versions."],
  "tool-unavailable":["未确认工具可用，请核对注册记录。","Tool availability was not confirmed. Inspect registration."],
  "history-changed":["历史一致性检查未通过。请核对合成样本、界面和测试断言。","History check failed. Verify the fixture, UI and test assertion."],
  "unsafe-state":["运行条件不安全。请核对测试隔离与宿主状态。","Unsafe state. Check isolation and host state before proceeding."],
  "unexpected-exit":["宿主提前退出。请核对本地启动记录。","The host exited unexpectedly. Check the local launch log."],
  "cleanup-failed":["测试清理未完成。请检查残留进程和临时目录。","Cleanup incomplete. Check remaining processes and temporary folders."],
  "run-error":["运行异常，请核对失败阶段和原始报告。","Inspect the failed stage and original report."]
}));

function findingKey(row) {
  // A v1 id by itself cannot disambiguate a corrupt or reused record.
  return JSON.stringify([row.target, row.rule, row.file, row.id]);
}

function issueDiff(current, previous) {
  const prior = new Map(previous.map(f => [findingKey(f), f]));
  const result = current.map(row => {
    const key = findingKey(row);
    const old = prior.get(key);
    prior.delete(key);
    if (!old) return {row, change:"appeared"};
    const changed = ["severity","line","waived","blocks"].filter(k => row[k] !== old[k]);
    if (row.content !== old.content || row.message !== old.message || row.ignored !== old.ignored) {
      changed.push("content");
    }
    return {row, old, changed, change:changed.length ? "changed" : "same"};
  });
  for (const row of prior.values()) result.push({row, change:"absent"});
  return result;
}

function membership(item, target) {
  if (item.live) return "live";
  if (item.issue) return item.issue;
  if (!target.build) return "identity";
  return "";
}

// Raw data stays available, but a broken or partial report cannot promote a
// "verified" claim in an inventory, comparison, or version history.
export function incomplete(item) {
  if (item.truncated) return true;
  switch (item.kind) {
    case "audit": return !!item.issue && item.issue !== "unbound";
    case "hosts": return item.runs.some(run => !run.series);
    case "soak": return !item.series;
    case "benchmark": return !item.series || !item.comparisons.some(row=>row.measured);
    default: return true;
  }
}

export function evidence(item,row) {
  return incomplete(item) ? "incomplete" : row.evidence;
}

export function buildHistory(items, report, row) {
  const issue = membership(report, row);
  const versions = [], eligible = [];
  if (row.series) {
    for (const other of items) {
      if (other.collection !== report.collection || other.kind !== "audit") continue;
      const match = other.inventory.find(target => target.series === row.series);
      if (!match) continue;
      const excluded = membership(other, match) || issue ||
        (report.context !== other.context ? "different" : "");
      const run = {report:other, row:match, excluded};
      versions.push(run);
      if (!excluded) eligible.push(run);
    }
  }
  // The catalog is newest file first. Do not silently choose a newer or same-time report.
  const alternatives = eligible.filter(x => x.report !== report);
  const previous = alternatives.find(x => x.report.stamp < report.stamp);
  const multiple = row.build && versions.some(x =>
    x.row.version === row.version && x.row.build && x.row.build !== row.build);
  return {issue, versions, eligible, alternatives, previous, multiple};
}

function svg(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k,v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

function bars(points) {
  const width = 900, height = 114, step = width / points.length;
  const graph = svg("svg", {
    viewBox:`0 -4 ${width} ${height + 14}`, preserveAspectRatio:"none", "aria-hidden":"true"
  });
  let lo = 0, hi = 0;
  for (const {value} of points) {
    lo = Math.min(lo, value);
    hi = Math.max(hi, value);
  }
  const y = v => (hi - v) / (hi - lo || 1) * height + (hi === lo ? height : 0);
  for (const pos of [0, height / 2, height]) {
    graph.append(svg("line",{x1:0,x2:width,y1:pos,y2:pos,class:"guide"}));
  }
  graph.append(svg("line",{x1:0,x2:width,y1:y(0),y2:y(0),class:"zero"}));
  const barWidth = Math.min(step * 0.62, 58);
  const marks = points.map((point,i) => {
    const x = step * (i + 0.5);
    const top = y(point.value), bottom = y(0);
    const group = svg("g",{class:point.active ? "active" : point.reference ? "reference" : ""});
    const marker = svg("rect",{
      x:x-barWidth/2, y:Math.min(bottom, top) - (top === bottom ? 1 : 0),
      width:barWidth, height:Math.max(Math.abs(top - bottom), 2)
    });
    group.append(marker);
    if (point.active) {
      group.append(svg("line",{class:"selected-tick", x1:x-barWidth/2,x2:x+barWidth/2,y1:height+6,y2:height+6}));
    }
    graph.append(group);
    return group;
  });
  return {graph, marks, hi, lo};
}

export function inspector({node, t, tr, badge, table, choice, date, view, place, openRun}) {
  const empty = (parent, zh, en) => parent.append(node("p", t(zh,en), "note"));

  // Equally spaced runs. Missing observations are never turned into zeros.
  function trend(parent, caption, points, note, selectReference = null) {
    if (points.length < 2) {
      empty(parent,"此项没有其他可比的完整记录。","No other complete runs match this measurement.");
      return;
    }
    const figure = node("figure","","trend");
    const header = node("figcaption","","row");
    const value = node("strong");
    const selected = points.findIndex(p => p.active);
    const size = points.length + t(" 份记录"," runs");
    const excluded = selected < 0 ? t(" · 本次未计入"," · selected run excluded") : "";
    header.append(node("span",caption+" · "+size+excluded), value);
    const plot = node("div","","plot");
    const axis = node("div","","axis");
    const {graph, marks, hi, lo} = bars(points);
    axis.append(node("span",hi === lo ? "" : number(hi)), node("span",number(lo)));
    const dates = node("div","","row axis-dates");
    dates.append(node("small",points[0].date), node("small",points.at(-1).date));
    const toolbar = node("div","","row cursor-tools");
    const details = node("p","","readout");
    toolbar.append(details);
    const referenceButton = node("button",t("设为对照","Use as reference"),"link-button");
    if (selectReference) toolbar.append(referenceButton);
    const track = node("div","","track");
    track.append(graph);
    track.tabIndex = 0;
    track.setAttribute("role","slider");
    track.setAttribute("aria-label",caption);
    track.setAttribute("aria-valuemin","1");
    track.setAttribute("aria-valuemax",String(points.length));
    track.title = t("点击或用左右方向键查看各次记录。","Click or use arrow keys to inspect each observation.");
    let index = -1;
    function inspect(i) {
      const next = Math.max(0, Math.min(points.length - 1, i));
      if (next === index) return;
      if (index >= 0) marks[index].classList.remove("cursor");
      index = next;
      marks[index].classList.add("cursor");
      const point = points[index];
      const role = point.active ? t("本次","Selected") : point.reference ? t("对照","Reference") : t("历史","History");
      value.textContent = number(point.value);
      details.textContent = [role,point.label,point.date].filter(Boolean).join(" · ");
      referenceButton.disabled = !!(point.active || point.reference);
      track.setAttribute("aria-valuenow",String(index+1));
      track.setAttribute("aria-valuetext",details.textContent+" · "+value.textContent);
    }
    track.onkeydown = e => {
      const next = new Map([
        ["ArrowLeft",index-1],["ArrowDown",index-1],["ArrowRight",index+1],["ArrowUp",index+1],
        ["Home",0],["End",points.length-1]
      ]);
      if (next.has(e.key)) {e.preventDefault(); inspect(next.get(e.key));}
    };
    if (selectReference) referenceButton.onclick = () => selectReference(points[index].run);
    track.onclick = e => {
      const rect = track.getBoundingClientRect();
      inspect(Math.floor((e.clientX-rect.left)/rect.width*points.length));
      track.focus({preventScroll:true});
    };
    inspect(selected < 0 ? points.length-1 : selected);
    plot.append(axis, track);
    figure.append(header,plot,dates,toolbar,node("p",note,"dim"));
    parent.append(figure);
  }

  function buildTrend(parent, report, row, comparable, previous, selectReference) {
    const state = view(report), controls = node("div","","changes");
    const stage = node("div");
    const multiple = comparable.length > 1;
    parent.append(controls,stage);
    function draw(key) {
      state.buildMetric = key;
      for (const button of controls.querySelectorAll("button")) {
        button.setAttribute("aria-pressed",String(key === button.dataset.measure));
      }
      stage.replaceChildren();
      const points = comparable.slice().reverse().map(run => ({
        run, label:run.row.version+" · "+place(run.report), date:date(run.report),
        value:Number(run.row[key]), active:run.report === report, reference:run === previous
      }));
      trend(stage, tr(key), points, t(
        "按文件修改时间从早到晚排列。点击柱形或按方向键查看数值。下划线为本次，空心为对照。",
        "Oldest file first. Click or use arrow keys. The selected run is underlined and the reference outlined."),selectReference);
    }
    for (const key of keys) {
      const cell = node(multiple ? "button" : "div");
      const current = row[key], old = previous?.row[key];
      const line = node("div","","delta");
      const present = current === "" ? "—" : current;
      line.append(node("b",previous ? old+" → "+present : present));
      if (previous) {
        const delta = Number(current) - Number(old);
        line.append(node("span",(delta > 0 ? "+" : "")+delta,
          !delta || key === "files" ? "dim" : delta > 0 ? "bad" : "ok"));
      }
      cell.append(node("small",tr(key)), line);
      if (multiple) {
        cell.dataset.measure = key;
        cell.onclick = () => draw(key);
      }
      controls.append(cell);
    }
    if (multiple) draw(state.buildMetric || "errors");
  }

  function buildVersions(parent, report, history) {
    if (history.versions.length < 2) return;
    const rows = history.versions.map(run => ({
      ...run.row, evidence:evidence(run.report,run.row), modified:date(run.report), report:place(run.report),
      digest:run.row.artifact_sha256.slice(0,12), matched:run.excluded ? tr(run.excluded) :
        run.report === report ? t("本次","Selected") : t("可比","Matched")
    }));
    const group = node("details","","fold");
    group.append(node("summary",t("全部版本与排除原因","All versions and exclusions")+" · "+rows.length));
    table(group,t("版本记录","Build history"),rows,
      ["modified","version","digest","errors","reviews","evidence","matched","report"]);
    parent.append(group);
  }

  function comparison(parent, report, row, history, previous, selectReference) {
    parent.replaceChildren();
    if (history.issue) parent.append(node("p",tr(history.issue),"note warn"));
    else if (!history.alternatives.length) {
      empty(parent,"同一报告目录内还没有范围匹配的完整对照。",
        "No complete runs match this check scope in this report root.");
    }
    buildTrend(parent, report, row, history.eligible, previous,selectReference);
    if (previous) {
      parent.append(node("p",t(
        "箭头从对照指向本次。比较只匹配报告中可见的检查范围，未记录的策略可能有差异。",
        "Reference → selected. Only visible settings are matched. Unreported policies can differ."
      ), "note"));
      if (previous.row.evidence !== row.evidence) {
        parent.append(node("p",tr("evidence")+" · "+tr(previous.row.evidence)+" → "+tr(row.evidence),"note warn"));
      }
    }
    buildVersions(parent,report,history);
    findings(parent, report, row, previous?.report);
    const observations = report.compatibility.filter(r=>r.target === row.name).map(observation=>{
      const before = previous?.report.compatibility.find(r=>r.target === observation.target &&
        r.host === observation.host && r.host_version === observation.host_version);
      return {...observation,
        requirement:observation.required === null ? "" : observation.required ? t("必需","Required") : t("可选","Optional"),
        prior:before ? tr(before.status)+" · "+tr(before.authentication) : ""};
    });
    table(parent,t("宿主记录","Host observations"),observations,
      ["host","host_version","requirement",...(previous ? ["prior"] : []),
        "status","authentication","source","observed_at","reason"]);
  }

  function issueBody(entry, previous = false) {
    const row = entry.row;
    const box = node("div","","issue-body");
    const line = node("div","","issue-line");
    if (previous) line.append(node("strong",t("对照","Reference")));
    if (entry.change && !previous) line.append(node("span",tr(entry.change),"change "+entry.change));
    line.append(node("code",row.rule || "—"), badge(row.severity));
    if (row.waived) line.append(node("span",t("已豁免","Waived"),"dim"));
    else if (row.blocks) {
      const text = entry.change === "absent" || previous ? t("对照时阻断","Blocked reference") : t("阻断","Blocking");
      line.append(node("span",text,"bad"));
    }
    const location = [row.file, row.file && row.line].filter(Boolean).join(":");
    box.append(line,node("p",row.message || "—"));
    const locator = node("code",[row.target,location].filter(Boolean).join(" · "),"location");
    if (/^[0-9a-f]{20}$/.test(row.id)) locator.title = "ID "+row.id;
    box.append(locator);
    if (row.ignored) box.append(node("p",t("豁免依据　","Waiver　")+row.ignored, "dim"));
    if (row.clipped) box.append(node("p",t("字段超长，原文见本地报告。","Long field clipped. Check the original report."),"warn"));
    return box;
  }

  function findings(parent, report, row, reference) {
    const section = node("section","","findings");
    section.tabIndex = -1;
    const counts = node("span","","dim");
    const heading = node("h3",t("问题定位","Findings"));
    heading.append(counts);
    section.append(heading);
    const all = report.findings.map(row => ({row}));
    const matches = finding => !row || finding.target === row.name;
    const current = report.findings.filter(matches);
    const relevant = reference ? issueDiff(current,reference.findings.filter(matches)) :
      current.map(row => ({row}));
    if (!all.length && !relevant.length) {
      empty(section,report.truncated ? "明细不完整，需查看原报告。" : "报告未列出问题。",
        report.truncated ? "Partial report. Check the original." : "No findings listed in this report.");
      parent.append(section);
      return;
    }
    const filters = node("div","","filters");
    const options = [["current",row ? t("本次该插件","Selected plugin") : t("本次报告","Selected report")]];
    if (reference) {
      for (const change of ["appeared","changed","absent","same"]) {
        const n = relevant.filter(entry=>entry.change === change).length;
        options.push([change, tr(change)+" · "+n]);
      }
    }
    const others = all.filter(entry=> !matches(entry.row));
    if (others.length) options.push(["report",t("整份报告","Whole report")]);
    const modes = new Map([
      ["any",()=>true],["blocking",entry=>entry.blocks],
      ["error",entry=>entry.severity === "error"],["review",entry=>entry.severity === "review" && !entry.waived],
      ["waived",entry=>entry.waived]
    ]);
    const tabs = node("div","","scopes");
    tabs.id = "issue-scope";
    tabs.setAttribute("role","group");
    tabs.setAttribute("aria-label",t("查看范围","Show"));
    const saved = view(report).filters.get(row);
    const defaultScope = reference && !current.length && relevant.length ? "absent" : "current";
    let active = options.some(([k])=>k === saved?.active) ? saved.active : defaultScope;
    for (const [mode,label] of options) {
      const tab = node("button",label);
      tab.dataset.scope = mode;
      tab.onclick = () => {
        active = mode;
        draw();
      };
      tabs.append(tab);
    }
    const category = choice(filters,t("等级或处置","Severity or disposition"),Array.from(modes.keys(),k=>[k,tr(k)]),draw);
    category.id = "issue-state";
    const search = node("label",t("查找位置","Find location"));
    const query = node("input");
    query.id = "issue-query";
    query.type = "search";
    query.autocomplete = "off";
    if (saved) {
      category.value = saved.state;
      query.value = saved.query;
    }
    query.placeholder = t("规则、文件、行号或说明","Rule, file, line or message");
    query.oninput = () => draw();
    search.append(query);
    filters.append(search);
    const otherBlocks = others.filter(entry=>entry.row.blocks).length;
    if (otherBlocks) {
      const button = node("button",t("另有 "+otherBlocks+" 条阻断，查看整份报告的阻断项",
        otherBlocks+" more blockers · show all blocking findings"),"link-button");
      button.onclick = () => {
        active = "report";
        category.value = "blocking";
        query.value = "";
        draw();
        tabs.querySelector('[aria-pressed=true]').focus();
      };
      section.append(button);
    }
    const list = node("div","","issue-list");
    const reset = node("button",t("清除筛选","Clear filters"),"link-button");
    reset.onclick = () => {
      query.value = "";
      active = "current";
      category.selectedIndex = 0;
      draw();
      query.focus();
    };
    if (tabs.children.length > 1) section.append(tabs);
    if (defaultScope === "absent") {
      empty(section,"本次未列出该插件的问题。对照中的记录仍需复核。",
        "No findings for this plugin in the selected report. Verify the reference findings.");
    }
    section.append(filters,reset,list);
    if (reference) {
      section.append(node("p",t(
        "按发现标识、目标、规则和文件匹配。仅对照中出现的记录仍需验证。命中次序变化也可能影响标识。",
        "Matched by id, target, rule and file. Reference-only findings still need verification. Order can affect ids."
      ),"note"));
    }
    function draw() {
      const needle = query.value.trim().toLowerCase();
      view(report).filters.set(row,{active, state:category.value, query:query.value});
      const test = modes.get(category.value);
      for (const tab of tabs.children) tab.setAttribute("aria-pressed",String(tab.dataset.scope === active));
      const subset = active === "report" ? all :
        active === "current" ? relevant.filter(entry=>entry.change !== "absent") :
        relevant.filter(entry=>entry.change === active);
      const includes = r => [r.target,r.rule,r.file,r.file+":"+r.line,r.message,r.ignored,r.id]
        .join(" ").toLowerCase().includes(needle);
      const hits = subset.filter(({row:r,old})=>test(r) && (!needle || includes(r) || (old && includes(old))));
      const priority = r => r.blocks ? 0 : r.severity === "error" ? 1 : r.waived ? 3 : 2;
      hits.sort((a,b)=>priority(a.row)-priority(b.row));
      list.replaceChildren();
      reset.hidden = !needle && active === "current" && !category.selectedIndex;
      counts.textContent = " "+hits.length+" / "+subset.length;
      if (!hits.length) empty(list,"此条件下没有已载入的问题。","No loaded findings match the filters.");
      for (const entry of hits) {
        const block = node("div","","finding");
        block.append(issueBody(entry));
        if (entry.change === "changed") {
          const detail = node("details");
          const reasons = entry.changed.map(key=>tr(key)).join(t("、",", "));
          detail.append(node("summary",t("对照原记录　","Compare original　")+reasons), issueBody({row:entry.old},true));
          block.append(detail);
        }
        list.append(block);
      }
    }
    draw();
    parent.append(section);
  }

  function hosts(area, item, items) {
    const phaseName = code => phases.has(code) ? t(...phases.get(code)) : code || "—";
    const scopeName = code => ["web-ui","app-server"].includes(code) ? tr(code) : code;
    const progress = run => run.completed_cycles === undefined ? "—" : run.completed_cycles+" / "+run.cycles;
    const buttons = node("div","","drivers");
    const detail = node("section","","driver-detail");
    const state = view(item);
    const profile = node("p",t(
      "独立回归记录。只反映列出的驱动与范围，不替代真实桌面的插件验签。",
      "Independent checks of the named driver and scope. Desktop plugin verification is separate."
    ), "note");
    area.append(profile,buttons,detail);
    for (const [i,run] of item.runs.entries()) {
      const button = node("button","","driver");
      const info = node("span");
      info.append(node("b",run.host+" "+run.host_version),
        node("small", run.driver+" · "+scopeName(run.scope)));
      const measurement = ["pass","fail"].includes(run.status) ? number(run.duration_ms)+" ms" : "—";
      button.append(info, node("span",phaseName(run.phase)), badge(run.status), node("code",measurement));
      button.onclick = () => show(i);
      buttons.append(button);
    }
    function show(i) {
      state.driver = i;
      for (const [index,el] of [...buttons.children].entries()) el.setAttribute("aria-pressed",String(index === i));
      const current = item.runs[i];
      detail.replaceChildren();
      const heading = node("div","","row");
      const cycles = current.completed_cycles === undefined ?
        t("计划轮数 ","Planned cycles ")+current.cycles : tr("cycleProgress")+" "+progress(current);
      heading.append(node("h3",current.host+" · "+current.driver),
        node("small",cycles));
      detail.append(heading);
      if (reasons.has(current.reason)) detail.append(node("p",t(...reasons.get(current.reason)),"reason"));
      detail.append(node("p",[tr("scope")+" · "+scopeName(current.scope),
        tr("phase")+" · "+phaseName(current.phase),
        phases.has(current.phase) && current.phase, current.reason,
        current.turns && t("合成历史 ","Test history ")+current.turns+t(" 轮"," turns"),
        current.timeout_s && t("超时 ","Timeout ")+current.timeout_s+" s"].filter(Boolean).join("　"),"note"));
      const fingerprint = node("details","","fold");
      fingerprint.append(node("summary",t("计划摘要","Plan digest")),node("code",current.plan_sha256,"location"));
      detail.append(fingerprint);
      if (!current.series) {
        empty(detail,"缺少唯一计划、已知宿主版本或完整明细，未生成趋势。",
          "A unique plan, known host version and complete details are required for trends.");
        return;
      }
      const history = items.filter(other=>other.kind === "hosts" && !other.duplicate && other.collection === item.collection)
        .sort(runOrder).flatMap(report=>report.runs.filter(r=>r.series === current.series).map(run=>({report,run})));
      const completed = history.filter(({run})=>["pass","fail"].includes(run.status));
      const passed = completed.filter(({run})=>run.status === "pass");
      const counts = t("同计划历史已判定 ","History · evaluated ")+completed.length+t(" 次，未通过 "," · Failed ")+(completed.length-passed.length);
      detail.append(node("p",counts,"summary"));
      const latestFailure = completed.findLast(({run})=>run.status === "fail");
      if (latestFailure) {
        const {report,run} = latestFailure;
        const line = node("div","","row");
        line.append(node("p",[t("最近失败","Latest failure"),date(report,true),
          phaseName(run.phase),run.reason,place(report)].filter(Boolean).join(" · "),"note warn"));
        if (report !== item) {
          const jump = node("button",t("查看失败记录","Open failed run"),"link-button");
          jump.onclick = () => openRun(report,run);
          line.append(jump);
        }
        detail.append(line);
      }
      const points = passed.map(({report,run})=>({
        label:place(report), value:run.duration_ms, active:report === item, date:date(report,true)
      }));
      trend(detail,t("通过记录用时 · ms","Passed runs · ms"),points,t(
        "只统计相同工具版本、宿主版本、驱动、范围、轮数和计划摘要的通过记录。按开始时间排列，环境负载会影响耗时。",
        "Passed runs with matching runner, host version, driver, scope, cycles and plan. Ordered by start. Load affects elapsed time."
      ));
      const rows = history.reverse().map(({report,run})=>({
        ...run, phase:phaseName(run.phase), started:date(report,true), report:place(report), cycleProgress:progress(run),
        elapsed:["planned","skipped"].includes(run.status) ? "—" : run.duration_ms
      }));
      table(detail,t("同计划记录","Same-plan runs"),rows,["started","status","phase","reason","cycleProgress","elapsed","report"]);
    }
    show(state.driver ?? 0);
  }

  function benchmark(area, item, items) {
    area.append(node("p",[item.lane,item.workload].filter(Boolean).join(" · "),"dim"));
    const history = items.filter(other=>other.kind === "benchmark" && other.collection === item.collection &&
      other.series && other.series === item.series && other.version === item.version).sort(runOrder);
    if (!item.comparisons.length || !item.series || !item.comparisons.some(row=>row.measured)) {
      empty(area,"未检测到范围完整的有效指标。","No complete, measured metric was found.");
    } else {
      const section = node("section","","build");
      const stage = node("div");
      const control = choice(section,t("选择性能指标","Benchmark metric"),item.comparisons.map((row,i)=>[
        i, [row.probe,row.metric,row.statistic].join(" · ")
      ]),draw);
      control.id = "metric";
      control.selectedIndex = view(item).metric;
      section.append(stage);
      area.append(section);
      function draw(index) {
        view(item).metric = Number(index);
        const selected = item.comparisons[index];
        stage.replaceChildren();
        if (!selected.measured) {
          empty(stage,"此指标缺少有效样本或数据不明确，无法绘制趋势。",
            "Missing or ambiguous samples. This metric is excluded from trends.");
          return;
        }
        const points = [], rows = [];
        // A re-evaluation against another baseline is still the same sample.
        // Prefer the selected view, then the most recently written comparison.
        const unique = new Map();
        for (const run of history) {
          const entry = run.comparisons.find(r=>r.measured &&
            ["probe","metric","statistic"].every(k=>r[k] === selected[k]));
          if (!entry) continue;
          const previous = unique.get(run.measurement);
          if (!previous || run === item || (previous.run !== item && run.stamp > previous.run.stamp)) {
            unique.set(run.measurement,{run,entry});
          }
        }
        for (const {run,entry} of unique.values()) {
          points.push({label:run.revision+" · n="+entry.samples,date:date(run,true),value:Number(entry.value),active:run===item});
          rows.push({...entry,started:date(run,true),revision:run.revision,report:place(run)});
        }
        trend(stage,selected.metric+" · "+selected.statistic,points,t(
          "按开始时间排列。协议与输入一致，各次判定沿用各自策略和基线。",
          "Ordered by start with matched protocol and inputs. Verdicts use each run’s own policy and baseline."
        ));
        if (rows.length >= 2) {
          const group = node("details","","fold");
          group.append(node("summary",t("同指标样本","Matched samples")+" · "+rows.length));
          table(group,t("性能记录","Benchmark history"),rows.reverse(),["started","revision","value","samples","status","report"]);
          stage.append(group);
        }
      }
      draw(control.selectedIndex);
    }
    table(area,t("性能对照","Performance comparison"),item.comparisons,
      ["probe","metric","statistic","samples","baseline","value","delta","tolerance","status"]);
  }

  function soak(area,item,items) {
    const history = items.filter(other=>other.kind === "soak" && !other.duplicate && other.collection === item.collection &&
      item.series && other.series === item.series).sort(runOrder);
    if (history.length > 1) {
      const points = history.map(report=>({
        label:place(report), value:Number(report.summary.failed), active:report === item, date:date(report,true)
      }));
      trend(area,t("失败次数","Failed attempts"),points,t(
        "同套件、同计划的完整运行，按开始时间排列。重试成功仍保留首次失败。报告未标明机器环境。",
        "Complete runs of the same suite and plan, ordered by start. Retries do not erase failures. Machine identity is not recorded."
      ));
    } else {
      empty(area,"需要至少两份同套件、同计划且完整执行的报告。",
        "Trends require two complete runs of the same suite and plan.");
    }
    const rows = [...item.runs].sort((a,b)=>Number(a.status === "pass")-Number(b.status === "pass"));
    table(area,t("运行明细","Runs"),rows,["worker","cycle","name","kind","status","reason"]);
  }

  return {comparison,findings,hosts,benchmark,soak};
}
