import * as clientModule from "./client.js";
import { escapeHtml as esc, icon, sourceHtml } from "./render.js";
import { approvalTarget, bindApprovalLinks } from "./approval-links.js";

const { session, api, login, toggleActive } = clientModule;

async function refreshPublicConfig() {
  if (typeof clientModule.refreshPublicConfig === "function") {
    return clientModule.refreshPublicConfig();
  }
  if (!session.user) return;
  const [result, config] = await Promise.all([api("topics"), api("config/public").catch(() => null)]);
  session.topics = result.topics;
  session.config = config;
  window.dispatchEvent(new Event("configupdated"));
}

export const el = (id) => document.getElementById(id);
const modal = el("modal");
const body = el("dialogBody");
let noticeTimer;
export function toast(text) {
  clearTimeout(noticeTimer);
  el("toast").textContent = text;
  el("toast").hidden = false;
  noticeTimer = setTimeout(() => (el("toast").hidden = true), 2800);
}

export function closeDialog() {
  modal.close();
  body.replaceChildren();
  el("dialogError").hidden = true;
}

export function showDialog(title, html) {
  modal.classList.remove("ops");
  el("modalTitle").textContent = title;
  el("dialogError").hidden = true;
  body.innerHTML = html;
  body.scrollTop = 0;
  if (!modal.open) modal.showModal();
  const first = body.querySelector("input,textarea,select,button");
  first?.focus({ preventScroll: true });
  return body;
}

export function report(error) {
  if (error.name === "AbortError" || (!session.user && !modal.open)) return;
  if (modal.open) {
    el("dialogError").textContent = error.message;
    el("dialogError").hidden = false;
  } else toast(error.message);
}

el("closeDialog").onclick = closeDialog;
modal.oncancel = closeDialog;
modal.onclick = (e) => {
  if (e.target !== modal) return;
  const r = modal.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeDialog();
};

export function profile() {
  const mock = session.mode === "mock";
  const selected = session.mockUsers.find((u) => u.user_id === session.mockId);
  const user = session.user;
  showDialog(
    "账号信息",
    `
    <p class="lead">${user ? esc(user.name + " · " + user.departments.join(" / ")) : "当前未登录"}</p>
    <p class="muted">已收藏的制度条款按账号保留。完整对话在刷新页面或切换账号后清空。</p>
    ${
      mock
        ? `<label class="field">本地调试 · 切换测试账号<select id="mockUserSelect">${session.mockUsers
            .map(
              (u) =>
                `<option value="${esc(u.user_id)}" ${u === selected ? "selected" : ""}>${esc(u.name)} · ${esc(u.departments.join("/"))}${u.is_active ? "" : "（停用）"}</option>`,
            )
            .join("")}</select></label>
      <p class="muted">当前为模拟登录。${esc(session.engine)}</p>
      <button class="secondary" id="btnSimulateOffboard">${selected?.is_active ? "模拟离职停权" : "恢复测试账号"}</button>`
        : "通过钉钉企业工作台登录"
    }
  `,
  );
  if (mock) {
    el("mockUserSelect").onchange = (e) => login(e.target.value);
    el("btnSimulateOffboard").onclick = (e) => {
      e.currentTarget.disabled = true;
      toggleActive().catch(report);
    };
  }
}

export function help() {
  showDialog(
    "使用帮助",
    `
    <h3>提问与追问</h3><p>先在输入框下方选择知识库，再输入问题。点常见问题可先编辑。按 Enter 发送，Shift + Enter 换行。核算时请提供实际数据。</p>
    <h3>查看制度原文</h3><p>点击回答下方的条款编号可核对原句和页码。也可以从侧栏进入制度文库，按条款号或关键词查找。</p>
    <h3>历史与收藏</h3><p>全员制度的最近对话（最多 20 组）会按账号暂存在当前设备，刷新页面不丢失；点星标可跨设备同步收藏制度条款。售后工程对话仅在本页可见。请勿输入身份证号等无关个人信息。</p>
    <h3>反馈与办理</h3><p>点击回答下方的“纠错”可提交给管理员。审批指南供查阅流程，实际申请请在钉钉完成。</p>
    ${session.mode === "mock" ? "<p class='notice'>本地演示环境使用模拟身份。可从侧栏底部的账号菜单切换员工。</p>" : ""}`,
  );
}

export function library() {
  showDialog(
    "制度文库",
    `<form id="lookup" class="inline"><input aria-label="搜索制度" maxlength="200" required placeholder="输入关键词、制度名称或条款号，如 5.2.3.4-B"><button class="primary">查找</button></form>
    <div id="libDocs"></div>
    <div id="results"><p class="muted">常用检索词</p>${["作息时间", "年假", "漏卡", "病假", "加班", "年终奖", "出差", "申诉"].map((k) => `<button class="tag">${k}</button>`).join("")}</div>`,
  );
  const form = el("lookup"),
    results = el("results"),
    libDocs = el("libDocs");
  const bindQuickTags = (root) =>
    root.querySelectorAll("button.tag").forEach(
      (btn) =>
        (btn.onclick = () => {
          form.elements[0].value = btn.dataset.query || btn.textContent;
          form.requestSubmit();
        }),
    );
  bindQuickTags(results);
  api("sources/documents")
    .then((data) => {
      if (!libDocs.isConnected) return;
      const supplements = (data.documents || []).filter((d) => d.kind === "supplement");
      if (!supplements.length) return;
      libDocs.innerHTML =
        `<p class="muted">已收录补充制度（共 ${supplements.length} 份，点击可查全文片段）</p>` +
        supplements
          .map((d) => `<button type="button" class="tag" data-query="${esc(d.title)}">《${esc(d.title)}》</button>`)
          .join("");
      bindQuickTags(libDocs);
    })
    .catch(() => {});
  form.onsubmit = async (e) => {
    e.preventDefault();
    const q = form.elements[0].value.trim();
    if (!q || form.elements[1].disabled) return;
    form.elements[1].disabled = true;
    el("dialogError").hidden = true;
    results.textContent = "正在查找…";
    try {
      const data = await api("sources/lookup?q=" + encodeURIComponent(q));
      results.innerHTML = data.items.map(sourceHtml).join("") || "<p>没有找到相关条款，请换个关键词。</p>";
    } catch (error) {
      results.replaceChildren();
      if (form.isConnected) report(error);
    } finally {
      form.elements[1].disabled = false;
    }
  };
}

export function approval(card) {
  const formTitle = { oa_overtime: "加班申请", oa_business_trip: "出差申请" }[card.card_id] || card.title;
  const link = approvalTarget(card.deeplink, formTitle);
  const options = (card.choices || []).map((c) => approvalTarget(c.deeplink, c.title)).filter((c) => c?.form);
  const annual = card.card_id === "oa_annual_leave";
  const action = (target, label, style) =>
    `<a data-oa-link class="${style}" href="${esc(target.href)}" rel="noopener noreferrer">${esc(label)} ${icon("arrow")}</a>`;
  const controls = options.length
    ? `<h3>按请假时长选择表单</h3>
      <p>${annual ? "进入表单后，请在「请假类型」中选择年假。" : "进入表单后，请选择实际请假类型。"}正好请 3 天时，请先向行政人事部确认适用的表单。</p>
      <div class="oa-options">${options.map((c) => action(c, c.title, "oa-choice")).join("")}</div>`
    : link
      ? action(link, "前往钉钉办理", "primary oa-launch")
      : '<p class="notice">当前账号暂未配置可用的直达入口，请在钉钉工作台查看 OA 审批，或联系行政人事部核实。</p>';
  showDialog(
    card.title,
    `<h3>审批流程</h3><p>${esc(card.approval_chain)}</p>
    <h3>办理提示</h3><p>${esc(card.notice)}</p>
    <div class="oa-controls">${controls}
      <div id="oaHelp" role="status" hidden><span></span><a hidden>直接唤起钉钉</a></div>
      <button class="text-btn" id="allOA">查看全部审批流程</button>
    </div>`,
  );
  bindApprovalLinks(body, options.length ? options : [link]);
  el("allOA").onclick = approvals;
  body.querySelector("[data-oa-link]")?.focus({ preventScroll: true });
}

export async function approvals() {
  showDialog("审批指南", '<p id="oaList">正在加载…</p>');
  const list = el("oaList");
  try {
    const { items } = await api("tools/approvals");
    if (!list.isConnected) return;
    list.innerHTML = items
      .map((c) => `<button class="item">${icon("flow")}<span>${esc(c.title)}</span><small>${c.choices?.length ? "选时长" : c.deeplink ? "可直达" : "指南"}</small>${icon("next")}</button>`)
      .join("");
    Array.from(list.children).forEach((btn, i) => (btn.onclick = () => approval(items[i])));
  } catch (error) {
    if (list.isConnected) {
      list.textContent = "";
      report(error);
    }
  }
}

export async function adminBadge() {
  if (!session.user?.is_admin) return;
  try {
    const { stats } = await api("admin/feedback?limit=1&status=open");
    el("adminPendingBadge").textContent = stats.errors_open || "";
  } catch (error) {
    report(error);
  }
}

const states = {
  hit: "有依据",
  miss: "未命中",
  error: "异常",
  boundary_refusal: "超出资料范围",
  related: "仅相关原文",
  clarify: "待补信息",
  unavailable: "资料未就绪",
  denied: "拦截",
  unknown: "未分类",
};
const actions = {
  chat_query: "问答",
  chat_error: "回答异常",
  chat_interrupted: "中途断开",
  cross_tier_denied: "越权拦截",
  login_success: "成功登录",
  rate_limited: "频次限制",
  admin_settings_update: "修改系统配置",
  admin_settings_reset: "恢复默认配置",
  admin_kb_baseline_reload: "重载知识库基线",
  admin_export_csv: "导出报表",
  admin_doc_upload: "上传待审核文档",
  admin_doc_import: "文档正式入库",
  admin_doc_discard: "放弃文档草稿",
  admin_doc_delete: "删除知识库文档",
};
const engines = { local_fallback: "本地检索", policy_rules: "规则试算", dify_live: "在线问答" };
const topics = {
  general_policy: "企业制度",
  aftersales_tech: "售后工程",
  auth: "身份验证",
  document: "文书",
  admin: "系统配置",
};
function timeLabel(value) {
  const date = new Date(value.replace(" UTC", "Z").replace(" ", "T"));
  return Number.isNaN(date.valueOf())
    ? "—"
    : date.toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
}
function metrics(items, activeFilter = "") {
  return `<div class="metrics">${items
    .map(([name, value, filterKey]) =>
      filterKey
        ? `<button type="button" class="metric-btn ${filterKey === activeFilter ? "active" : ""}" data-feedback-filter="${esc(filterKey)}" aria-pressed="${filterKey === activeFilter}"><span>${esc(name)}</span><b>${esc(value)}</b></button>`
        : `<div><span>${esc(name)}</span><b>${esc(value)}</b></div>`,
    )
    .join("")}</div>`;
}
function topicLabel(q) {
  return topics[q.topic_id] || "其他";
}
function series(data, days) {
  const values = new Map(data.map((row) => [row.day, row.queries]));
  const peak = Math.max(1, ...values.values());
  const today = Date.now() + 8 * 3600000;
  let bars = "";
  for (let i = days - 1; i >= 0; i--) {
    const day = new Date(today - i * 86400000).toISOString().slice(0, 10);
    const count = values.get(day) || 0;
    bars += `<span title="${day}　${count} 次" aria-label="${day} 共 ${count} 次"><i style="height:${Math.max(1, (count / peak) * 100)}%"></i>
      <small>${days <= 7 || i % 7 === 0 ? day.slice(5).replace("-", "/") : ""}</small></span>`;
  }
  return `<div class="trend">${bars}</div>`;
}
function ranking(title, rows) {
  return `<section class="ops-block"><h3>${title}</h3>${
    rows
      .map(
        (q) =>
          `<div class="rank"><div>${esc(q.query_masked)}<small>${topicLabel(q)}　${states[q.last_hit_status || q.hit_status] || "未分类"}</small></div><b>${q.count} 次</b></div>`,
      )
      .join("") || '<p class="ops-empty">此范围内暂无记录</p>'
  }</section>`;
}
function insightsView(ins, days) {
  return (
    metrics([
      ["提问次数", ins.total_queries],
      ["提问人数", ins.active_users],
      ["平均耗时", Math.round(ins.avg_latency_ms) + " ms"],
      ["越权拦截", ins.cross_tier_denied_count],
    ]) +
    `<div class="ops-grid"><section class="ops-block"><h3>提问趋势 <small>按北京时间统计</small></h3>${series(ins.trend, days)}</section>
    <section class="ops-block"><h3>回答情况 <small>有依据不代表回答正确</small></h3>
    <div class="distribution">${Object.entries(ins.by_hit_status)
      .map(([k, n]) => `<span>${states[k] || "其他"}<b>${n}</b></span>`)
      .join("")}</div></section>
    ${ranking("常见提问", ins.top_queries)}${ranking("需要核实的资料与异常", ins.missed_or_refused_queries)}</div>`
  );
}
async function deleteKbDocumentUI(tierId, docName, btn, onDeleted) {
  const tierName =
    tierId === "general_policy" ? "全员行政制度知识库（V1）" : "售后维保与工程运维库（V2）";
  const extraStep =
    tierId === "general_policy"
      ? "3. 自动刷新「制度文库」索引与 V1 版本基线"
      : "3. 同步更新售后工程知识库文档清单";
  const confirmed = window.confirm(
    `确定从「${tierName}」删除文档《${docName}》吗？\n\n` +
      `删除后将同步执行：\n` +
      `1. 从远端 Dify 知识库移除该文档切片（AI 不再检索引用）\n` +
      `2. 本地原文件自动移入 .archived 目录备份（误删可恢复）\n` +
      extraStep,
  );
  if (!confirmed) return;
  const prevHtml = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = "删除中…";
  el("dialogError").hidden = true;
  try {
    const res = await api(
      `admin/kb/documents?tier=${encodeURIComponent(tierId)}&name=${encodeURIComponent(docName)}`,
      { method: "DELETE" },
    );
    if (tierId === "general_policy" && res.baseline_reloaded) {
      toast(`已删除《${docName}》，远端索引与 V1 版本基线已自动同步生效`);
    } else if (tierId === "general_policy") {
      toast(`已删除《${docName}》（已归档），请稍后点击“重载 V1 基线”同步生效`);
    } else {
      toast(`已从售后工程库删除《${docName}》（本地已自动归档备份）`);
    }
    onDeleted();
  } catch (error) {
    if (btn.isConnected) {
      btn.disabled = false;
      btn.innerHTML = prevHtml;
    }
    report(error);
  }
}

function kbView(data) {
  function indexView(remote, isGeneral) {
    if (!remote) return "";
    const ready = ["verified", "remote"].includes(remote.state);
    const canReload = isGeneral && remote.state !== "unconfigured";
    return `<div class="remote-index ${ready ? "ready" : ""}">
      <strong>${esc(remote.label)}</strong>
      ${remote.documents.length ? `<details><summary>远端 ${remote.documents.length} 份文档 · 就绪切片 ${remote.ready} / ${remote.segments}</summary>
      <small>索引版本 ${esc(remote.version)}</small>
      ${remote.documents.map((d) => `<div class="rank"><div>${esc(d.name)}<small>${d.ready} / ${d.segments} 个切片就绪 · ${esc(d.status)}</small></div></div>`).join("")}</details>` : ""}
      ${canReload ? `<div class="kb-reload-bar"><button type="button" class="secondary kb-reload-btn" id="btnReloadBaseline">${icon("refresh")}核验并重载版本基线</button><small>在 Dify 更新文档后点击即可同步生效，无需重启容器。</small></div>` : ""}
      </div>`;
  }
  return `<div class="ops-row"><strong>知识库与审批入口</strong><span>当前账号可直达 ${data.oa_ready} / ${data.oa_total}</span></div>
    <p class="muted">${esc(data.oa_status || "")}</p>
    ${data.shared_key ? '<p class="ops-alert">两套应用使用相同密钥。售后在线查询已停用，请配置独立应用并核对知识库。</p>' : ""}
    <div class="ops-grid">${data.tiers
      .map(
        (t) => `<section class="ops-block"><h3>${esc(t.name)}</h3>
    ${indexView(t.remote, t.topic_id === "general_policy")}
    <p class="kb-state">${esc(t.status)}</p><p class="muted">${t.dify_configured ? "已配置应用凭证" : "无可用应用凭证"}　·　本地索引 ${t.indexed_clauses} 条</p>
    ${
      t.documents
        .map((d) => {
          const meta = d.has_local === false
            ? `仅远端存在　·　${d.remote_ready || 0}/${d.remote_segments || 0} 段 · ${esc(d.remote_status || "remote")}`
            : `${d.chars.toLocaleString()} 字　${d.lines} 行　${timeLabel(d.updated_at)} 更新${d.has_remote && d.remote_segments ? `　·　远端 ${d.remote_ready}/${d.remote_segments} 段` : ""}`;
          const action = d.is_core
            ? `<span class="kb-doc-lock" title="系统核心底稿受保护，不可直接删除；如需更新请在「文档入库」使用覆盖更新">${icon("lock")}核心底稿</span>`
            : `<button type="button" class="danger-ghost kb-doc-del" data-delete-doc="${esc(d.name)}" data-delete-tier="${esc(t.topic_id)}" aria-label="删除 ${esc(d.name)}">${icon("trash")}删除</button>`;
          return `<div class="rank kb-doc-row"><div><span class="kb-doc-name">${esc(d.name)}</span><small>${meta}</small></div>${action}</div>`;
        })
        .join("") || '<p class="ops-empty">尚无本地或远端文件</p>'
    }
    </section>`,
      )
      .join("")}</div><p class="muted">删除非核心文档会同步移除远端 Dify 切片并将本地文件移入 .archived 归档备份；系统核心底稿受保护锁定防误删。</p>`;
}
function feedbackView(data, status) {
  const s = data.stats;
  const emptyHtml =
    status === "open"
      ? `<p class="ops-empty">当前没有待处理的纠错${
          s.errors_resolved > 0
            ? `，<button type="button" class="inline-link-btn" data-feedback-filter="resolved">点击查看已解决的 ${s.errors_resolved} 条记录</button>`
            : ""
        }</p>`
      : `<p class="ops-empty">暂无反馈</p>`;
  return (
    metrics(
      [
        ["待处理", s.errors_open, "open"],
        ["已解决", s.errors_resolved, "resolved"],
        ["标记准确", s.accurate, "accurate"],
        ["累计反馈", s.total, "all"],
      ],
      status,
    ) +
    `<div class="ops-block">${
      data.items
        .map(
          (a) => `<article class="source-card ticket">
      <div class="ops-row"><strong>${a.rating === "accurate" ? "回答准确" : esc(a.error_tag || "内容纠错")}</strong><small>${timeLabel(a.created_at)}</small></div>
      <small>${esc(a.user_name)}　${esc(a.departments)}　·　${topicLabel(a)}</small>
      <p>${esc(a.query)}</p>${a.comment ? `<p class="staff-note">${esc(a.comment)}</p>` : ""}
      <details><summary>查看回答摘要</summary><p>${esc(a.answer_excerpt)}</p></details>
      ${
        a.status === "open"
          ? `<button class="secondary" data-id="${esc(a.id)}">${icon("check")}标记已解决</button>`
          : a.rating === "error"
            ? `<small class="ticket-resolved-meta">已解决　${timeLabel(a.resolved_at)}${a.resolved_by ? `　·　处理人 ${esc(a.resolved_by)}` : ""}</small>`
            : ""
      }</article>`,
        )
        .join("") || emptyHtml
    }</div>`
  );
}

async function exportCsv(kind, query = "") {
  const response = await api("admin/export/" + kind + query, { stream: true });
  const blob = await response.blob();
  const cd = response.headers.get("Content-Disposition") || "";
  const match = /filename="?([^";]+)"?/i.exec(cd);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = match?.[1] || `hxl_${kind}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  toast("已开始下载 CSV 报表");
}

function mountSettings(container, data) {
  const s = data.settings;
  const bootstrapIds = data.bootstrap_admin_ids || [];
  let extraAdmins = (s.extra_admins || []).map((item) => ({ ...item, departments: [...(item.departments || [])] }));
  const generalLines = (s.general_suggestions || []).flat().join("\n");
  const aftersalesLines = (s.aftersales_suggestions || []).join("\n");
  const deptLines = (s.aftersales_departments || []).join("\n");
  const oaOverrides = s.oa_card_overrides || {};

  container.innerHTML = `<form id="cfgForm" class="cfg-stack">
    <section class="ops-block">
      <h3>全局公告与首页文案</h3>
      <label class="cfg-check"><input type="checkbox" id="cfgAnnOn" ${s.announcement_enabled ? "checked" : ""}><span>在员工页顶部展示全局公告横幅</span></label>
      <label class="field">公告内容（最多 300 字）<input id="cfgAnnText" maxlength="300" placeholder="例如：2027 新版考勤制度已生效，欢迎咨询" value="${esc(s.announcement_text)}"></label>
      <div class="cfg-grid">
        <label class="field">全员制度欢迎副标题<input id="cfgPolicySub" maxlength="80" value="${esc(s.policy_subtitle)}"></label>
        <label class="field">售后工程欢迎副标题<input id="cfgAfterSub" maxlength="80" value="${esc(s.aftersales_subtitle)}"></label>
        <label class="field">全员制度底部提醒<input id="cfgPolicyFoot" maxlength="140" value="${esc(s.policy_footer)}"></label>
        <label class="field">售后工程底部提醒<input id="cfgAfterFoot" maxlength="140" value="${esc(s.aftersales_footer)}"></label>
      </div>
    </section>

    <section class="ops-block">
      <h3>首页常见问题配置</h3>
      <div class="cfg-grid">
        <label class="field">企业管理制度常见问题<small>每行 1 条，系统自动每 3 条分组支持“换一批”</small><textarea id="cfgGeneralQ" rows="6">${esc(generalLines)}</textarea></label>
        <label class="field">售后与工程常见问题<small>每行 1 条，最多 12 条</small><textarea id="cfgAfterQ" rows="6">${esc(aftersalesLines)}</textarea></label>
      </div>
    </section>

    <section class="ops-block">
      <h3>管理员名单、部门授权与限流</h3>
      <div class="cfg-sub">
        <strong>初始主管理员（来自环境变量 · 锁定防误删）</strong>
        <div class="admin-chips">${bootstrapIds.map((id) => `<span class="chip locked">${icon("lock")}<span>${esc(id)}</span></span>`).join("") || '<small>无</small>'}</div>
      </div>
      <div class="cfg-sub">
        <strong>在线新增管理员</strong>
        <div class="admin-chips" id="extraAdminChips"></div>
      </div>
      <div class="dir-search">
        <input id="dirQuery" maxlength="60" placeholder="输入同事姓名或部门搜索通讯录…">
        <button type="button" class="secondary" id="btnDirSearch">${icon("search")}搜索通讯录</button>
      </div>
      <p class="muted" id="dirNote"></p>
      <div id="dirResults" class="dir-results"></div>
      <div class="dir-search manual-add">
        <input id="manualAdminId" maxlength="80" placeholder="兜底：直接输入员工 userid">
        <input id="manualAdminName" maxlength="60" placeholder="姓名备注（选填）">
        <button type="button" class="secondary" id="btnManualAdmin">${icon("plus")}手动添加</button>
      </div>
      <div class="cfg-grid cfg-perm-grid">
        <label class="field">售后与工程库授权部门<small>每行或用逗号分隔 1 个部门名称</small><textarea id="cfgAfterDepts" rows="4">${esc(deptLines)}</textarea></label>
        <label class="field">单人每分钟提问限流上限<small>建议 15 ~ 60，允许范围 5 ~ 120</small><input type="number" id="cfgRateLimit" min="5" max="120" value="${esc(s.rate_limit_per_minute)}"></label>
      </div>
    </section>

    <section class="ops-block">
      <details class="cfg-details">
        <summary>OA 审批卡片说明维护（共 ${(data.oa_cards_defaults || []).length} 张卡片 · 留空则使用默认文案）</summary>
        <div class="oa-edit-list">${(data.oa_cards_defaults || [])
          .map((c) => {
            const ov = oaOverrides[c.card_id] || {};
            return `<div class="oa-edit-item" data-card-id="${esc(c.card_id)}">
              <strong>${esc(c.title)} <small>${esc(c.card_id)}</small></strong>
              <label class="field">卡片标题<input data-oa-field="title" maxlength="120" placeholder="${esc(c.title)}" value="${esc(ov.title || "")}"></label>
              <label class="field">审批流程说明<input data-oa-field="approval_chain" maxlength="240" placeholder="${esc(c.approval_chain)}" value="${esc(ov.approval_chain || "")}"></label>
              <label class="field">办理提示与前置材料<textarea data-oa-field="notice" rows="2" maxlength="240" placeholder="${esc(c.notice)}">${esc(ov.notice || "")}</textarea></label>
            </div>`;
          })
          .join("")}</div>
      </details>
    </section>

    <div class="cfg-actions">
      <small>${data.updated_at ? `上次更新：${timeLabel(data.updated_at)} · ${esc(data.updated_by || "管理员")}` : "当前使用默认配置"}</small>
      <div class="cfg-btns">
        <button type="button" class="secondary" id="btnResetSettings">恢复默认配置</button>
        <button type="submit" class="primary" id="btnSaveSettings">保存并立即生效</button>
      </div>
    </div>
  </form>`;

  function renderChips() {
    const box = el("extraAdminChips");
    if (!extraAdmins.length) {
      box.innerHTML = '<small class="muted">暂无在线新增管理员，可在下方搜索通讯录添加。</small>';
      return;
    }
    box.innerHTML = extraAdmins
      .map(
        (u) =>
          `<span class="chip"><span>${esc(u.name)}${u.name !== u.user_id ? ` (${esc(u.user_id)})` : ""}</span><button type="button" data-remove-admin="${esc(u.user_id)}" aria-label="移除 ${esc(u.name)}">${icon("x")}</button></span>`,
      )
      .join("");
    box.querySelectorAll("[data-remove-admin]").forEach((btn) => {
      btn.onclick = () => {
        extraAdmins = extraAdmins.filter((u) => u.user_id !== btn.dataset.removeAdmin);
        renderChips();
      };
    });
  }
  renderChips();

  function addExtraAdmin(item) {
    const uid = (item.user_id || "").trim();
    if (!uid) return;
    if (bootstrapIds.includes(uid)) {
      toast("该账号已是初始主管理员");
      return;
    }
    if (extraAdmins.some((u) => u.user_id === uid)) {
      toast("该同事已在管理员列表中");
      return;
    }
    extraAdmins.push({
      user_id: uid,
      name: (item.name || uid).trim(),
      departments: Array.isArray(item.departments) ? item.departments : [],
    });
    renderChips();
    toast(`已加入待保存列表：${item.name || uid}（记得点底部“保存并立即生效”）`);
  }

  async function runDirSearch() {
    const btn = el("btnDirSearch");
    const q = el("dirQuery").value.trim();
    btn.disabled = true;
    el("dirNote").textContent = "正在查询通讯录…";
    try {
      const res = await api("admin/directory/search?q=" + encodeURIComponent(q));
      if (!container.isConnected) return;
      el("dirNote").textContent = res.note || "";
      const listEl = el("dirResults");
      if (!res.items.length) {
        listEl.innerHTML = '<p class="muted">未找到匹配同事，可换关键词或使用下方手动添加。</p>';
        return;
      }
      listEl.innerHTML = res.items
        .map((u) => {
          const isBoot = bootstrapIds.includes(u.user_id);
          const isAdded = extraAdmins.some((a) => a.user_id === u.user_id);
          const dept = (u.departments || []).join(" / ") || "未分配部门";
          return `<div class="dir-item">
            <div><b>${esc(u.name)}</b><small>${esc(dept)} · ${esc(u.user_id)}</small></div>
            ${
              isBoot
                ? "<small>主管理员</small>"
                : isAdded
                  ? "<small>已添加</small>"
                  : `<button type="button" class="secondary" data-add-uid="${esc(u.user_id)}">设为管理员</button>`
            }
          </div>`;
        })
        .join("");
      listEl.querySelectorAll("[data-add-uid]").forEach((b) => {
        b.onclick = () => {
          const found = res.items.find((u) => u.user_id === b.dataset.addUid);
          if (found) {
            addExtraAdmin(found);
            b.replaceWith(Object.assign(document.createElement("small"), { textContent: "已添加" }));
          }
        };
      });
    } catch (error) {
      if (container.isConnected) {
        el("dirNote").textContent = "";
        report(error);
      }
    } finally {
      if (btn.isConnected) btn.disabled = false;
    }
  }

  el("btnDirSearch").onclick = runDirSearch;
  el("dirQuery").onkeydown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runDirSearch();
    }
  };
  el("btnManualAdmin").onclick = () => {
    const uid = el("manualAdminId").value.trim();
    const name = el("manualAdminName").value.trim() || uid;
    if (!uid) return report(new Error("请输入员工 userid。"));
    addExtraAdmin({ user_id: uid, name, departments: [] });
    el("manualAdminId").value = "";
    el("manualAdminName").value = "";
  };

  el("btnResetSettings").onclick = async () => {
    if (!window.confirm("确定将所有在线配置恢复为系统默认值吗？初始主管理员不受影响。")) return;
    const btn = el("btnResetSettings");
    btn.disabled = true;
    try {
      await api("admin/settings/reset", { method: "POST" });
      await refreshPublicConfig();
      toast("已恢复默认配置并生效");
      if (container.isConnected) admin("settings");
    } catch (error) {
      btn.disabled = false;
      if (container.isConnected) report(error);
    }
  };

  el("cfgForm").onsubmit = async (e) => {
    e.preventDefault();
    const saveBtn = el("btnSaveSettings");
    saveBtn.disabled = true;
    el("dialogError").hidden = true;
    const splitLines = (text) =>
      text
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);
    const depts = el("cfgAfterDepts")
      .value.split(/[\r\n,，、]+/)
      .map((d) => d.trim())
      .filter(Boolean);
    const oa_card_overrides = {};
    container.querySelectorAll(".oa-edit-item").forEach((box) => {
      const cid = box.dataset.cardId;
      const entry = {};
      box.querySelectorAll("[data-oa-field]").forEach((inp) => {
        const val = inp.value.trim();
        if (val) entry[inp.dataset.oaField] = val;
      });
      if (Object.keys(entry).length) oa_card_overrides[cid] = entry;
    });
    const payload = {
      announcement_enabled: el("cfgAnnOn").checked,
      announcement_text: el("cfgAnnText").value.trim(),
      policy_subtitle: el("cfgPolicySub").value.trim(),
      aftersales_subtitle: el("cfgAfterSub").value.trim(),
      policy_footer: el("cfgPolicyFoot").value.trim(),
      aftersales_footer: el("cfgAfterFoot").value.trim(),
      general_suggestions: splitLines(el("cfgGeneralQ").value),
      aftersales_suggestions: splitLines(el("cfgAfterQ").value),
      extra_admins: extraAdmins,
      aftersales_departments: depts,
      oa_card_overrides,
      rate_limit_per_minute: Number(el("cfgRateLimit").value),
    };
    try {
      await api("admin/settings", { method: "PUT", data: payload });
      await refreshPublicConfig();
      toast("系统配置已保存并立即生效");
      if (container.isConnected) admin("settings");
    } catch (error) {
      saveBtn.disabled = false;
      if (container.isConnected) report(error);
    }
  };
}

function mountDocs(container, data) {
  const docTypes = data.doc_types || [];
  const typeMap = Object.fromEntries(docTypes.map((d) => [d.id, d]));
  const tiers = data.tiers || [];
  const tierMap = Object.fromEntries(tiers.map((t) => [t.tier_id, t]));
  const existingDocsByTier = data.existing_docs || { general_policy: [], aftersales_tech: [] };
  const jobs = data.jobs || [];
  const pendingJobs = jobs.filter((j) => ["pending_review", "failed"].includes(j.status));
  const importedJobs = jobs.filter((j) => ["indexing", "completed", "deleted"].includes(j.status));
  const activeDeletable = new Set();
  for (const [tid, listDocs] of Object.entries(existingDocsByTier)) {
    for (const d of listDocs || []) {
      if (!d.is_core) activeDeletable.add(`${tid}::${d.name}`);
    }
  }
  const shownDeleteKeys = new Set();
  const chunkLabels = { auto: "智能段落切分", heading: "按标题章节切分" };
  const formatBytes = (n) => (n >= 1048576 ? (n / 1048576).toFixed(2) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB");
  const buildSupersedeOptions = (tierId, storedName, selected = "") => {
    const list = (existingDocsByTier[tierId] || []).filter((d) => d.name !== storedName);
    return (
      `<option value="">不替换（作为新文档补充入库）</option>` +
      list
        .map(
          (d) =>
            `<option value="${esc(d.name)}" data-core="${d.is_core ? "1" : "0"}" ${d.name === selected ? "selected" : ""}>${esc(d.name)}${d.is_core ? "（核心底稿·慎选）" : ""}</option>`,
        )
        .join("")
    );
  };
  const renderOverlapBox = (j, ov) => {
    if (!ov || !ov.overlap_level) return "";
    const level = ov.overlap_level;
    const docs = Array.isArray(ov.matched_docs) ? ov.matched_docs : [];
    const flagged = Array.isArray(ov.flagged_items) ? ov.flagged_items : null;
    const pairs = flagged && flagged.length ? flagged : Array.isArray(ov.matched_pairs) ? ov.matched_pairs : [];
    const semTop = docs.find((d) => d.match_source === "semantic");
    const dupCnt = Number(ov.duplicate_paragraphs || 0);
    const semCnt = Number(ov.semantic_paragraphs || 0);
    const deltaCnt = Number(ov.delta_paragraphs || 0);
    const dropSet = new Set(Array.isArray(j.drop_block_indices) ? j.drop_block_indices.map(Number) : []);
    const badgeText =
      level === "high"
        ? `高度重复预警 · ${ov.overall_overlap_pct ?? 0}%`
        : level === "medium"
          ? semCnt > 0 && dupCnt === 0
            ? `语义高度相似 · ${semCnt} 段`
            : ov.overall_overlap_pct > 0
              ? `局部内容重叠 · ${ov.overall_overlap_pct}%`
              : semTop
                ? `语义高度相似 · ${semTop.overlap_pct}%`
                : "发现同名文档"
          : `未见明显重复 · ${ov.overall_overlap_pct ?? 0}%`;
    const statText =
      ov.total_paragraphs > 0
        ? `共 ${ov.total_paragraphs} 段 · 文本重复 ${dupCnt} 段 · 语义相似 ${semCnt} 段 · 其余新增 ${deltaCnt} 段`
        : "";
    const needsRescan = level !== "low" && flagged === null;
    return `<div class="doc-overlap-box level-${esc(level)}">
      <div class="doc-ai-head">
        <span class="doc-badge ${level === "high" ? "danger" : level === "medium" ? "warn" : "ok"}">${esc(badgeText)}</span>
        ${statText ? `<small>${esc(statText)}</small>` : ""}
      </div>
      <p class="doc-overlap-summary">${esc(ov.summary || "")}</p>
      ${
        needsRescan
          ? `<p class="doc-rescan-row"><button type="button" class="secondary" data-rescan-overlap>重新全段语义查重（开启逐段舍弃）</button></p>`
          : ""
      }
      ${
        docs.length
          ? `<div class="doc-overlap-docs">${docs
              .map(
                (d) =>
                  `<span class="doc-match-pill">${esc(d.doc_name)} · ${d.match_source === "semantic" ? `语义相似 ${d.overlap_pct}%（${d.matched_paragraphs || 1}段）` : `文本重叠 ${d.overlap_pct}%`}</span>`,
              )
              .join("")}</div>`
          : ""
      }
      ${
        pairs.length
          ? `<details class="doc-diff-details" ${dropSet.size > 0 ? "open" : ""}>
              <summary>${flagged ? `查看并逐段勾选要舍弃的重复/相似内容（${pairs.length} 处${dropSet.size ? ` · 已选舍弃 ${dropSet.size} 段` : ""}）` : `查看重合片段与新旧差异对照（${pairs.length} 处）`}</summary>
              <div class="doc-diff-list">${pairs
                .map((p) => {
                  const hasIdx = p.block_index !== undefined && p.block_index !== null;
                  const idxNum = hasIdx ? Number(p.block_index) : -1;
                  const isDropped = hasIdx && dropSet.has(idxNum);
                  return `<div class="doc-diff-pair ${isDropped ? "dropped" : ""}">
                    <div class="doc-diff-head">
                      <div class="doc-diff-tags">
                        <strong>${esc(p.existing_doc)}</strong>
                        <span class="doc-badge ${p.has_num_diff || p.diff_hint?.startsWith("数值") ? "warn" : ""}">${p.match_source === "semantic" ? "语义相似" : "文本重复"} ${p.similarity_pct}%</span>
                        ${p.has_num_diff ? '<span class="doc-badge warn">疑似数值修订·默认保留</span>' : ""}
                      </div>
                      ${
                        hasIdx
                          ? `<label class="doc-drop-toggle"><input type="checkbox" data-drop-idx="${idxNum}" data-default-drop="${p.default_drop ? "1" : "0"}" ${isDropped ? "checked" : ""}><span>舍弃此段</span></label>`
                          : ""
                      }
                    </div>
                    <p class="doc-diff-hint">${esc(p.diff_hint || "")}</p>
                    <div class="doc-diff-cols">
                      <div><small>本次上传摘录</small><p>${esc(p.new_excerpt || "")}</p></div>
                      <div><small>库内已有原文</small><p>${esc(p.existing_excerpt || "")}</p></div>
                    </div>
                  </div>`;
                })
                .join("")}</div>
            </details>`
          : ""
      }
    </div>`;
  };

  container.innerHTML = `<div class="cfg-stack">
    <section class="ops-block">
      <div class="ops-row">
        <h3>上传文档并 AI 识别类型</h3>
        <span class="doc-badge ${data.classifier_configured ? "ok" : ""}">${data.classifier_configured ? "AI 分类：Dify 大模型" : "AI 分类：本地规则预判"}</span>
      </div>
      <form id="docUploadForm" class="doc-upload-bar">
        <input type="file" id="docFileInput" accept=".docx,.xlsx,.pptx,.md,.txt,.pdf" required>
        <select id="docUploadChunk" aria-label="预切分方式">
          <option value="auto">智能段落切分</option>
          <option value="heading">按标题章节切分</option>
        </select>
        <button type="submit" class="primary" id="btnUploadDoc">${icon("upload")}上传并识别</button>
      </form>
      <p class="muted">支持 Word（.docx）、Excel（.xlsx）、PPT（.pptx）、Markdown（.md）、纯文本（.txt）、文字版 PDF（≤ 10 MB）。上传后自动完成 AI 分类与内容查重，仅进入暂存审核区，经人工确认后才正式入库。</p>
    </section>

    <section class="ops-block">
      <h3>待管理员审核确认（${pendingJobs.length}）</h3>
      ${
        pendingJobs.length
          ? pendingJobs
              .map((j) => {
                const aiType = typeMap[j.ai_doc_type];
                const aiTier = tierMap[j.ai_tier];
                const selectedType = j.final_doc_type || j.ai_doc_type || "other_doc";
                const selectedTier = j.final_tier || j.ai_tier || "general_policy";
                const previews = Array.isArray(j.chunks_preview) ? j.chunks_preview : [];
                const ov = j.overlap_report || {};
                const dupCount = Number(ov.duplicate_paragraphs || 0);
                const semCount = Number(ov.semantic_paragraphs || 0);
                const removableCount = Number(ov.removable_paragraphs ?? dupCount + semCount);
                const deltaCount = Number(ov.delta_paragraphs || 0);
                const droppedNow = Array.isArray(j.drop_block_indices) ? j.drop_block_indices.length : 0;
                const dedupActive = j.dedup_mode && j.dedup_mode !== "keep_all";
                const dedupParts = [];
                if (dupCount > 0) dedupParts.push(`文本重复 ${dupCount} 段`);
                if (semCount > 0) dedupParts.push(`语义相似 ${semCount} 段`);
                return `<article class="doc-card" data-job-id="${esc(j.id)}" data-stored-name="${esc(j.stored_name)}" data-overlap-level="${esc(ov.overlap_level || "low")}" data-overlap-pct="${Number(ov.overall_overlap_pct || 0)}">
                  <div class="ops-row">
                    <strong>${esc(j.filename)} <small>${formatBytes(j.file_size)} · ${j.char_count.toLocaleString()} 字${j.page_count ? ` · ${j.page_count} ${j.file_ext === ".xlsx" ? "个工作表" : "页"}` : ""}</small></strong>
                    <span class="doc-badge ${j.status === "failed" ? "warn" : ""}">${j.status === "failed" ? "上次导入失败" : "待人工确认"}</span>
                  </div>
                  ${j.error_message ? `<p class="ops-alert">${esc(j.error_message)}</p>` : ""}
                  <div class="doc-ai-box">
                    <div class="doc-ai-head">
                      <span>AI 建议类型：<b>${esc(aiType?.label || j.ai_doc_type)}</b></span>
                      <span>建议归属：<b>${esc(aiTier?.label || j.ai_tier)}</b></span>
                      <small>置信度：${esc(j.ai_confidence || "中")} · ${j.ai_source === "dify_llm" ? "大模型判别" : "规则预判"}</small>
                    </div>
                    <p class="doc-ai-summary">摘要：${esc(j.ai_summary || "—")}</p>
                    <small>判断依据：${esc(j.ai_reason || "—")}</small>
                  </div>
                  ${renderOverlapBox(j, ov)}
                  <details class="doc-preview">
                    <summary>预览预切分效果（预计 ${j.segment_count} 段 · ${esc(chunkLabels[j.chunk_mode] || j.chunk_mode)}${dedupActive ? ` · 已舍弃 ${droppedNow || removableCount} 段重复/相似内容` : ""} · 展示前 ${previews.length} 段）</summary>
                    <div class="doc-chunks">${previews
                      .map(
                        (c) => `<div class="doc-chunk"><small>#${c.index} · ${c.chars} 字</small><p>${esc(c.excerpt)}</p></div>`,
                      )
                      .join("")}</div>
                  </details>
                  <div class="doc-confirm-grid">
                    <label class="field">最终文档类型
                      <select data-job-type>
                        ${docTypes
                          .map(
                            (d) =>
                              `<option value="${esc(d.id)}" data-default-tier="${esc(d.default_tier)}" ${d.id === selectedType ? "selected" : ""}>${esc(d.label)}</option>`,
                          )
                          .join("")}
                      </select>
                    </label>
                    <label class="field">目标知识库
                      <select data-job-tier>
                        ${tiers
                          .map(
                            (t) =>
                              `<option value="${esc(t.tier_id)}" ${t.tier_id === selectedTier ? "selected" : ""}>${esc(t.label)}${t.dataset_configured ? "" : "（未配远端库）"}</option>`,
                          )
                          .join("")}
                      </select>
                    </label>
                    <label class="field">切分策略
                      <div class="doc-chunk-row">
                        <select data-job-chunk>
                          <option value="auto" ${j.chunk_mode === "auto" ? "selected" : ""}>智能段落切分</option>
                          <option value="heading" ${j.chunk_mode === "heading" ? "selected" : ""}>按标题章节切分</option>
                        </select>
                        <button type="button" class="secondary" data-rechunk="${esc(j.id)}">刷新预览</button>
                      </div>
                    </label>
                  </div>
                  <div class="doc-conflict-grid">
                    <label class="field">异名替换指定旧文档（换名升级时选填）
                      <select data-job-supersede>${buildSupersedeOptions(selectedTier, j.stored_name, j.superseded_doc || "")}</select>
                    </label>
                    <label class="field">生效日期（修订/新规选填）
                      <input type="date" data-job-date value="${esc(j.effective_date || "")}">
                    </label>
                  </div>
                  <div class="doc-option-checks">
                    ${
                      removableCount > 0
                        ? `<label class="cfg-check"><input type="checkbox" data-job-dedup ${dedupActive ? "checked" : ""}><span>舍弃重复/语义相似段落，仅导入其余部分（检测到${dedupParts.join("、")}，保留其余 ${deltaCount} 段${droppedNow ? `；当前已勾选舍弃 ${droppedNow} 段` : ""}）</span></label>`
                        : ""
                    }
                    <label class="cfg-check"><input type="checkbox" data-job-priority ${j.priority_mode ? "checked" : ""}><span>作为新规/修订补充（写入生效优先声明，与旧条款冲突时以本文件为准）</span></label>
                    <label class="cfg-check"><input type="checkbox" data-job-replace ${ov.exact_name_match ? "checked" : ""}><span>如目标库已有同名文档，覆盖更新</span></label>
                  </div>
                  <div class="ops-row doc-card-actions">
                    <small class="muted">提交前请核对分类与重复提示；替换旧文档时本地会自动归档备份。</small>
                    <div class="cfg-btns">
                      <button type="button" class="secondary" data-discard-job="${esc(j.id)}">放弃草稿</button>
                      <button type="button" class="primary" data-import-job="${esc(j.id)}">确认导入知识库</button>
                    </div>
                  </div>
                </article>`;
              })
              .join("")
          : '<p class="ops-empty">暂无待审核文档，请在上方上传新文件。</p>'
      }
    </section>

    <section class="ops-block">
      <h3>已入库文档台账（${importedJobs.length}）</h3>
      ${
        importedJobs.length
          ? importedJobs
              .map((j) => {
                const finalType = typeMap[j.final_doc_type]?.label || j.final_doc_type;
                const aiType = typeMap[j.ai_doc_type]?.label || j.ai_doc_type;
                const tierLabel = tierMap[j.final_tier]?.label || j.final_tier;
                const adjusted = j.ai_doc_type && j.final_doc_type !== j.ai_doc_type;
                const extras = [];
                if (j.superseded_doc) extras.push(`已替换旧档：${j.superseded_doc}`);
                if (j.dedup_dropped > 0) extras.push(`已剔除重复 ${j.dedup_dropped} 段`);
                if (j.effective_date) extras.push(`生效：${j.effective_date}${j.priority_mode ? "（新规优先）" : ""}`);
                else if (j.priority_mode) extras.push("新规优先");
                const isDeleted = j.status === "deleted";
                const docKey = `${j.final_tier}::${j.stored_name}`;
                const canDeleteDoc = !isDeleted && activeDeletable.has(docKey) && !shownDeleteKeys.has(docKey);
                if (canDeleteDoc) shownDeleteKeys.add(docKey);
                return `<div class="doc-ledger-row ${isDeleted ? "is-deleted" : ""}">
                  <div>
                    <strong>${esc(j.stored_name)}</strong>
                    <small>${esc(finalType)} · ${esc(tierLabel)}${adjusted ? `（AI原判：${esc(aiType)}）` : ""}</small>
                    ${extras.length ? `<small class="doc-ledger-meta">${esc(extras.join(" · "))}</small>` : ""}
                    ${isDeleted && j.error_message ? `<small class="doc-ledger-deleted">${esc(j.error_message)}</small>` : ""}
                    <small>${timeLabel(j.imported_at || j.created_at)} · ${esc(j.imported_by || j.created_by)}</small>
                  </div>
                  <div class="doc-ledger-right">
                    <span class="doc-badge ${isDeleted ? "muted" : j.status === "completed" ? "ok" : ""}">${
                      isDeleted
                        ? "已删除归档"
                        : j.status === "completed"
                          ? `已入库可用${j.total_segments ? ` (${j.completed_segments}/${j.total_segments}段)` : ""}`
                          : `索引中${j.total_segments ? ` (${j.completed_segments}/${j.total_segments}段)` : ""}`
                    }</span>
                    ${
                      isDeleted
                        ? ""
                        : j.status === "indexing"
                          ? `<button type="button" class="secondary" data-sync-job="${esc(j.id)}">刷新进度</button>`
                          : j.final_tier === "general_policy"
                            ? `<button type="button" class="secondary" data-reload-v1>重载 V1 基线</button>`
                            : ""
                    }
                    ${
                      canDeleteDoc
                        ? `<button type="button" class="danger-ghost" data-delete-doc="${esc(j.stored_name)}" data-delete-tier="${esc(j.final_tier)}" aria-label="删除 ${esc(j.stored_name)}">${icon("trash")}删除</button>`
                        : ""
                    }
                  </div>
                </div>`;
              })
              .join("")
          : '<p class="ops-empty">尚无通过管理台导入的文档记录。</p>'
      }
    </section>
  </div>`;

  el("docUploadForm").onsubmit = async (e) => {
    e.preventDefault();
    const file = el("docFileInput").files?.[0];
    if (!file) return report(new Error("请先选择要上传的文档。"));
    const btn = el("btnUploadDoc");
    btn.disabled = true;
    el("dialogError").hidden = true;
    try {
      const mode = el("docUploadChunk").value;
      const res = await api(
        `admin/docs/upload?filename=${encodeURIComponent(file.name)}&chunk_mode=${encodeURIComponent(mode)}`,
        { method: "POST", rawBody: file },
      );
      toast(
        res?.replaced_draft
          ? "已更新同名待审核草稿，请在下方核对后确认入库"
          : "文档解析与类型识别完成，请在下方核对后确认入库",
      );
      if (container.isConnected) admin("docs");
    } catch (error) {
      btn.disabled = false;
      if (container.isConnected) report(error);
    }
  };

  container.querySelectorAll(".doc-card").forEach((card) => {
    const jobId = card.dataset.jobId;
    const storedName = card.dataset.storedName || "";
    const typeSel = card.querySelector("[data-job-type]");
    const tierSel = card.querySelector("[data-job-tier]");
    const chunkSel = card.querySelector("[data-job-chunk]");
    const supersedeSel = card.querySelector("[data-job-supersede]");
    const dateInput = card.querySelector("[data-job-date]");
    const dedupChk = card.querySelector("[data-job-dedup]");
    const dropBoxes = [...card.querySelectorAll("[data-drop-idx]")];
    const priorityChk = card.querySelector("[data-job-priority]");
    const replaceChk = card.querySelector("[data-job-replace]");

    const currentDedupPayload = (overrideIndices = null) => {
      if (Array.isArray(overrideIndices)) {
        return overrideIndices.length
          ? { dedup_mode: "custom_drop", drop_block_indices: overrideIndices }
          : { dedup_mode: "keep_all", drop_block_indices: [] };
      }
      if (dropBoxes.length) {
        const checked = dropBoxes.filter((b) => b.checked).map((b) => Number(b.dataset.dropIdx));
        if (checked.length) return { dedup_mode: "custom_drop", drop_block_indices: checked };
      }
      if (dedupChk?.checked) {
        return { dedup_mode: "drop_similar", drop_block_indices: null };
      }
      return { dedup_mode: "keep_all", drop_block_indices: [] };
    };

    const runPreviewRefresh = async (notice = "查重与预切分预览已刷新", overrideIndices = null) => {
      el("dialogError").hidden = true;
      const dedupPayload = currentDedupPayload(overrideIndices);
      await api(`admin/docs/jobs/${encodeURIComponent(jobId)}/preview`, {
        method: "POST",
        data: {
          chunk_mode: chunkSel.value,
          target_tier: tierSel.value,
          ...dedupPayload,
        },
      });
      toast(notice);
      if (container.isConnected) admin("docs");
    };

    const rescanBtn = card.querySelector("[data-rescan-overlap]");
    if (rescanBtn) {
      rescanBtn.onclick = async () => {
        rescanBtn.disabled = true;
        try {
          await runPreviewRefresh("已完成全段语义查重，可勾选舍弃重复或相似段落", []);
        } catch (error) {
          rescanBtn.disabled = false;
          if (container.isConnected) report(error);
        }
      };
    }

    typeSel.onchange = async () => {
      const opt = typeSel.selectedOptions[0];
      if (opt?.dataset.defaultTier && opt.dataset.defaultTier !== tierSel.value) {
        tierSel.value = opt.dataset.defaultTier;
        supersedeSel.innerHTML = buildSupersedeOptions(tierSel.value, storedName);
        try {
          await runPreviewRefresh("已切换目标知识库并重新查重", []);
        } catch (error) {
          if (container.isConnected) report(error);
        }
      }
    };

    tierSel.onchange = async () => {
      supersedeSel.innerHTML = buildSupersedeOptions(tierSel.value, storedName);
      try {
        await runPreviewRefresh("已重新核对目标知识库内容重复度", []);
      } catch (error) {
        if (container.isConnected) report(error);
      }
    };

    if (dedupChk) {
      dedupChk.onchange = async () => {
        try {
          if (dedupChk.checked) {
            let picks = dropBoxes.filter((b) => b.dataset.defaultDrop === "1").map((b) => Number(b.dataset.dropIdx));
            if (!picks.length && dropBoxes.length) picks = dropBoxes.map((b) => Number(b.dataset.dropIdx));
            if (picks.length) {
              await runPreviewRefresh(`已勾选舍弃 ${picks.length} 段重复/相似内容，预览仅含其余部分`, picks);
            } else {
              await runPreviewRefresh("已切换为舍弃重复/语义相似段落预览");
            }
          } else {
            await runPreviewRefresh("已恢复全文预切分预览", []);
          }
        } catch (error) {
          dedupChk.checked = !dedupChk.checked;
          if (container.isConnected) report(error);
        }
      };
    }

    dropBoxes.forEach((box) => {
      box.onchange = async () => {
        const checked = dropBoxes.filter((b) => b.checked).map((b) => Number(b.dataset.dropIdx));
        try {
          await runPreviewRefresh(
            checked.length ? `已更新为舍弃 ${checked.length} 段，预切分预览已刷新` : "已取消全部舍弃项，恢复全文预览",
            checked,
          );
        } catch (error) {
          box.checked = !box.checked;
          if (container.isConnected) report(error);
        }
      };
    });

    card.querySelector("[data-rechunk]").onclick = async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await runPreviewRefresh("预切分与查重预览已刷新");
      } catch (error) {
        btn.disabled = false;
        if (container.isConnected) report(error);
      }
    };

    card.querySelector("[data-discard-job]").onclick = async (e) => {
      if (!window.confirm("确定放弃这份待审核草稿吗？")) return;
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await api(`admin/docs/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
        toast("已放弃草稿");
        if (container.isConnected) admin("docs");
      } catch (error) {
        btn.disabled = false;
        if (container.isConnected) report(error);
      }
    };

    card.querySelector("[data-import-job]").onclick = async (e) => {
      const supersedeName = supersedeSel.value;
      const supersedeOpt = supersedeSel.selectedOptions[0];
      const dedupPayload = currentDedupPayload();
      if (supersedeName && supersedeOpt?.dataset.core === "1") {
        if (
          !window.confirm(
            `注意：您选择了替换核心底稿「${supersedeName}」。导入新版后原底稿将从线上检索中移除（本地自动保留 .archived 备份）。确定继续吗？`,
          )
        ) {
          return;
        }
      } else if (
        card.dataset.overlapLevel === "high" &&
        !replaceChk.checked &&
        !supersedeName &&
        dedupPayload.dedup_mode === "keep_all"
      ) {
        if (
          !window.confirm(
            `系统检测到该文档与现有知识库高度重复（约 ${card.dataset.overlapPct || 0}%），且尚未勾选“舍弃重复/语义相似段落”或选择“替换旧文档”。确定仍要全文导入吗？`,
          )
        ) {
          return;
        }
      }
      const btn = e.currentTarget;
      btn.disabled = true;
      el("dialogError").hidden = true;
      try {
        const res = await api(`admin/docs/jobs/${encodeURIComponent(jobId)}/import`, {
          method: "POST",
          data: {
            final_doc_type: typeSel.value,
            final_tier: tierSel.value,
            chunk_mode: chunkSel.value,
            replace_existing: replaceChk.checked,
            ...dedupPayload,
            effective_date: dateInput.value.trim(),
            priority_mode: priorityChk.checked,
            supersede_doc_name: supersedeName,
          },
        });
        if (res.formula_reminder) {
          toast("文档已导入！待索引完成后请点“重载 V1 基线”，若扣款/年假数字有变请同步核对公式");
        } else if (res.requires_baseline_reload) {
          toast("文档已导入！待索引完成后请点“重载 V1 基线”同步生效");
        } else {
          toast("文档已正式导入知识库");
        }
        if (container.isConnected) admin("docs");
      } catch (error) {
        btn.disabled = false;
        if (container.isConnected) report(error);
      }
    };
  });

  container.querySelectorAll("[data-sync-job]").forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      el("dialogError").hidden = true;
      try {
        const res = await api(`admin/docs/jobs/${encodeURIComponent(btn.dataset.syncJob)}/sync`, { method: "POST" });
        toast(res.job.status === "completed" ? "文档向量化索引已完成！" : "已刷新索引进度");
        if (container.isConnected) admin("docs");
      } catch (error) {
        btn.disabled = false;
        if (container.isConnected) report(error);
      }
    };
  });

  container.querySelectorAll("[data-reload-v1]").forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      el("dialogError").hidden = true;
      try {
        await api("admin/kb/approve-baseline", { method: "POST" });
        toast("V1 知识库版本基线已核验并热重载生效");
      } catch (error) {
        if (container.isConnected) report(error);
      } finally {
        if (btn.isConnected) btn.disabled = false;
      }
    };
  });

  container.querySelectorAll("[data-delete-doc]").forEach((btn) => {
    btn.onclick = () =>
      deleteKbDocumentUI(btn.dataset.deleteTier, btn.dataset.deleteDoc, btn, () => {
        if (container.isConnected) admin("docs");
      });
  });
}

export async function admin(tab = "feedback", opts = {}) {
  if (!session.user?.is_admin) return;
  const { offset = 0, status = "open", days = 7, topic = "", resolved = false } = opts;
  const tabs = [
    ["feedback", "员工反馈", "待办"],
    ["audit", "审计记录", "审计"],
    ["kb", "知识库总览", "知识库"],
    ["insights", "热点与盲区", "热点"],
    ["docs", "文档入库", "入库"],
    ["settings", "系统配置", "配置"],
  ];
  const perPage = 15;
  const canExport = ["feedback", "audit", "insights"].includes(tab);
  const filters =
    tab === "feedback"
      ? `<select aria-label="反馈状态" id="issueFilter"><option value="open">待处理</option><option value="resolved">已解决</option><option value="accurate">回答准确</option><option value="all">全部反馈</option></select>`
      : tab === "insights"
        ? `<select id="opsTopic" aria-label="专题"><option value="">全部专题</option><option value="general_policy">企业制度</option><option value="aftersales_tech">售后工程</option></select>
      <select id="opsDays" aria-label="日期范围"><option value="7">近 7 天</option><option value="30">近 30 天</option></select>`
        : "";
  const exportBtn = canExport
    ? `<button type="button" class="secondary ops-export" id="exportOps">${icon("download")}导出 CSV</button>`
    : "";
  showDialog(
    "运维管理",
    `<div class="ops-head"><div class="tabs">${tabs
      .map(
        ([k, label, short]) =>
          `<button data-admin-tab="${k}" aria-pressed="${tab === k}" class="${tab === k ? "selected" : ""}"><span>${label}</span><b>${short}</b></button>`,
      )
      .join("")}</div>
    <div class="ops-filter">${filters}${exportBtn}<button class="icon-btn" id="reloadOps" title="刷新数据" aria-label="刷新数据">${icon("refresh")}</button></div></div>
    <div id="adminList" aria-live="polite"><p class="ops-empty">正在读取记录…</p></div>`,
  );
  modal.classList.add("ops");
  const list = el("adminList");
  body.querySelectorAll("[data-admin-tab]").forEach((b) => (b.onclick = () => admin(b.dataset.adminTab)));
  el("reloadOps").onclick = () => admin(tab, { status, days, topic, offset });
  if (tab === "feedback") {
    el("issueFilter").value = status;
    el("issueFilter").onchange = (e) => admin(tab, { status: e.target.value });
  } else if (tab === "insights") {
    el("opsDays").value = days;
    el("opsTopic").value = topic;
    el("opsDays").onchange = (e) => admin(tab, { days: Number(e.target.value), topic });
    el("opsTopic").onchange = (e) => admin(tab, { days, topic: e.target.value });
  }
  const query = {
    open: "&status=open&rating=error",
    resolved: "&status=resolved&rating=error",
    accurate: "&rating=accurate",
    all: "",
  }[status];
  if (canExport) {
    el("exportOps").onclick = async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const exportQuery =
          tab === "feedback"
            ? query
              ? "?" + query.slice(1)
              : ""
            : tab === "insights"
              ? `?days=${days}&topic=${encodeURIComponent(topic)}`
              : "";
        await exportCsv(tab, exportQuery);
      } catch (error) {
        if (list.isConnected) report(error);
      } finally {
        if (btn.isConnected) btn.disabled = false;
      }
    };
  }
  const page = `?limit=${perPage + 1}&offset=${offset}`;
  const endpoint = {
    feedback: "feedback" + page + query,
    audit: "audit" + page,
    kb: "kb-status",
    insights: `insights?days=${days}&topic=${topic}`,
    docs: "docs/jobs",
    settings: "settings",
  }[tab];
  try {
    const data = await api("admin/" + endpoint);
    if (!list.isConnected) return;
    if (tab === "kb") {
      list.innerHTML = kbView(data);
      const reloadBtn = el("btnReloadBaseline");
      if (reloadBtn) {
        reloadBtn.onclick = async () => {
          reloadBtn.disabled = true;
          el("dialogError").hidden = true;
          try {
            await api("admin/kb/approve-baseline", { method: "POST" });
            toast("版本基线已核验并热重载生效");
            if (list.isConnected) admin("kb");
          } catch (error) {
            reloadBtn.disabled = false;
            if (list.isConnected) report(error);
          }
        };
      }
      list.querySelectorAll("[data-delete-doc]").forEach((btn) => {
        btn.onclick = () =>
          deleteKbDocumentUI(btn.dataset.deleteTier, btn.dataset.deleteDoc, btn, () => {
            if (list.isConnected) admin("kb");
          });
      });
      return;
    }
    if (tab === "insights") {
      list.innerHTML = insightsView(data.insights, days);
      return;
    }
    if (tab === "docs") {
      mountDocs(list, data);
      return;
    }
    if (tab === "settings") {
      mountSettings(list, data);
      return;
    }
    const more = data.items.length > perPage;
    data.items = data.items.slice(0, perPage);
    if (!data.items.length && offset)
      return admin(tab, { status, offset: Math.max(0, offset - perPage), resolved });
    if (tab === "feedback") {
      el("adminPendingBadge").textContent = data.stats.errors_open || "";
      list.innerHTML =
        (resolved
          ? '<p class="notice">已解决，处理记录可在上方 <button type="button" class="inline-link-btn" data-feedback-filter="resolved">「已解决」</button> 中查看。</p>'
          : "") + feedbackView(data, status);
      list.querySelectorAll("[data-feedback-filter]").forEach((btn) => {
        btn.onclick = () => admin("feedback", { status: btn.dataset.feedbackFilter });
      });
      list.querySelectorAll("[data-id]").forEach(
        (b) =>
          (b.onclick = async () => {
            b.disabled = true;
            try {
              await api("admin/feedback/" + encodeURIComponent(b.dataset.id) + "/resolve", {
                method: "PATCH",
              });
              if (list.isConnected) admin(tab, { status, offset, resolved: true });
              else adminBadge();
            } catch (error) {
              b.disabled = false;
              if (list.isConnected) report(error);
            }
          }),
      );
    } else {
      list.innerHTML = `<section class="ops-block">${
        data.items
          .map(
            (a) => `<article class="source-card audit-row">
        <div><b>${esc(a.user_name)}</b><small>${timeLabel(a.created_at)}</small></div>
        <div><b>${actions[a.action] || "系统记录"} · ${topicLabel(a)}</b><small>${esc(a.query_masked || "—")}</small></div>
        <div>${states[a.hit_status] || (a.status_code >= 400 ? "未完成" : "已完成")}<small>${engines[a.engine_mode] || "HTTP " + a.status_code}　${a.latency_ms} ms</small></div>
      </article>`,
          )
          .join("") || '<p class="ops-empty">暂无记录</p>'
      }</section>`;
    }
    if (offset || more) {
      list.insertAdjacentHTML(
        "beforeend",
        `<div class="ops-page"><button class="secondary" id="prevOps" ${offset ? "" : "disabled"}>上一页</button>第 ${offset / perPage + 1} 页<button class="secondary" id="nextOps" ${more ? "" : "disabled"}>下一页</button></div>`,
      );
      el("prevOps").onclick = () => admin(tab, { status, offset: offset - perPage });
      el("nextOps").onclick = () => admin(tab, { status, offset: offset + perPage });
    }
  } catch (error) {
    if (list.isConnected) {
      list.textContent = "读取失败，请刷新重试。";
      report(error);
    }
  }
}

// Separate native dialog keeps the user's place in library search and citation lists.
const scan = el("scan"),
  scanBody = el("scanBody");
let page = 1,
  imageURL,
  pageRequest;
function clearPage() {
  pageRequest?.abort();
  if (imageURL) URL.revokeObjectURL(imageURL);
  imageURL = null;
  scanBody.replaceChildren();
}
async function viewPage(number) {
  clearPage();
  const request = (pageRequest = new AbortController());
  page = number;
  el("pageNo").textContent = "第 " + page + " / 45 页";
  el("prevPage").disabled = page <= 1;
  el("nextPage").disabled = page >= 45;
  scanBody.textContent = "正在加载扫描件…";
  if (!scan.open) scan.showModal();
  try {
    const resp = await api("sources/pages/" + number, { stream: true, signal: request.signal });
    const blob = await resp.blob();
    if (request.signal.aborted) return;
    const image = new Image();
    image.alt = "《管理制度汇编》第 " + page + " 页";
    image.src = imageURL = URL.createObjectURL(blob);
    image.onclick = () => image.classList.toggle("zoom");
    scanBody.replaceChildren(image);
    scanBody.scrollTo(0, 0);
  } catch (error) {
    if (!request.signal.aborted) scanBody.textContent = error.message;
  }
}
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-page]");
  if (button && session.user) viewPage(+button.dataset.page);
});
el("prevPage").onclick = () => viewPage(page - 1);
el("nextPage").onclick = () => viewPage(page + 1);
el("closeScan").onclick = () => scan.close();
scan.onclose = clearPage;
window.addEventListener("sessionreset", () => {
  scan.close();
  clearPage();
});
