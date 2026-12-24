import { session, api, login, readAnswer } from "./client.js";
import { escapeHtml as esc, icon, paintIcons, sourceHtml, renderMarkdownSafe } from "./render.js";
import {
  el,
  showDialog,
  closeDialog,
  toast,
  report,
  profile,
  library,
  admin,
  adminBadge,
  help,
  approval,
  approvals,
} from "./panels.js";
import { calculate, draft } from "./tools.js";

paintIcons();
const layout = el("workspace"),
  stage = el("stage"),
  input = el("chatInput");
const log = el("chatMessages"),
  drawer = el("rightDrawer"),
  sidebar = el("leftSidebar");
const send = el("btnSend"),
  shade = document.querySelector(".shade");
const mobile = matchMedia("(max-width: 820px)"),
  overlay = matchMedia("(max-width: 1150px)");
const general = "general_policy";
const suggestions = [
  ["忘记打卡了，怎么申请补卡？", "年假需要提前几天申请？", "周末加班可以申请调休吗？"],
  ["请病假需要提供哪些证明？", "我今年能休几天年假？", "病假超过 30 天会影响年终奖吗？"],
  ["考勤有异议，应该怎么申诉？", "事假应该提前多久申请？", "出差需要办理哪些手续？"],
];
let active,
  stream,
  selected,
  batch = 0,
  follow = false,
  dismissedAnnouncement = "";
const history = [];
const MAX_SAVED_CHATS = 20;

function historyStorageKey() {
  const uid = session.user?.user_id;
  return uid ? `hxl_chat_history_v1:${session.mode || "prod"}:${uid}` : "";
}

function persistHistory() {
  const key = historyStorageKey();
  if (!key) return;
  try {
    const compact = [];
    for (const chat of history) {
      if (chat.topic !== general) continue;
      const turns = (chat.turns || [])
        .filter((t) => t.done && t.answer && !t.error)
        .slice(-12)
        .map((t) => ({
          id: t.id || "",
          query: String(t.query || "").slice(0, 1200),
          answer: String(t.answer || "").slice(0, 6000),
          topic: general,
          engine: t.engine || "",
          sources: Array.isArray(t.sources) ? t.sources.slice(0, 8) : [],
          cards: Array.isArray(t.cards) ? t.cards.slice(0, 4) : [],
          saved: !!t.saved,
          done: true,
          attendance: t.attendance || null,
        }));
      if (!turns.length) continue;
      compact.push({
        topic: general,
        title: String(chat.title || "智能问答").slice(0, 80),
        conversationId: chat.conversationId || "",
        turns,
      });
      if (compact.length >= MAX_SAVED_CHATS) break;
    }
    let raw = JSON.stringify(compact);
    while (raw.length > 320000 && compact.length > 1) {
      compact.pop();
      raw = JSON.stringify(compact);
    }
    window.localStorage.setItem(key, raw);
  } catch {}
}

function restoreHistory() {
  const key = historyStorageKey();
  if (!key) return;
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return;
    const items = JSON.parse(raw);
    if (!Array.isArray(items)) return;
    history.length = 0;
    for (const item of items.slice(0, MAX_SAVED_CHATS)) {
      if (!item || item.topic !== general || !Array.isArray(item.turns) || !item.turns.length) continue;
      history.push({
        topic: general,
        title: String(item.title || "智能问答").slice(0, 80),
        conversationId: String(item.conversationId || ""),
        turns: item.turns
          .filter((t) => t && t.query && t.answer)
          .map((t) => ({
            id: String(t.id || ""),
            query: String(t.query),
            answer: String(t.answer),
            topic: general,
            engine: String(t.engine || ""),
            sources: Array.isArray(t.sources) ? t.sources : [],
            cards: Array.isArray(t.cards) ? t.cards : [],
            saved: !!t.saved,
            done: true,
            attendance: t.attendance || null,
          })),
      });
    }
  } catch {}
}
function syncPanels() {
  const menuOpen = mobile.matches && layout.classList.contains("menu-open");
  const sourceOpen = !drawer.hidden && overlay.matches;
  shade.hidden = !menuOpen && !sourceOpen;
  sidebar.inert = sourceOpen || (mobile.matches ? !menuOpen : layout.classList.contains("compact"));
  layout.querySelector("main").inert = !shade.hidden;
  el("btnToggleLeft").setAttribute("aria-expanded", String(!sidebar.inert));
  el("btnToggleRight").setAttribute("aria-expanded", String(!drawer.hidden));
}
function closePanels() {
  layout.classList.remove("menu-open");
  drawer.hidden = true;
  syncPanels();
}
function toggleMenu() {
  if (mobile.matches) {
    drawer.hidden = true;
    layout.classList.toggle("menu-open");
  } else layout.classList.toggle("compact");
  syncPanels();
  if (mobile.matches && !sidebar.inert) sidebar.querySelector("button").focus();
}
function openSources(turn, index = 0, focus = true) {
  if (!turn?.sources.length) return;
  selected = turn;
  const external = turn.sources.some((s) => s.source_kind === "retrieval");
  el("sourcesTitle").textContent = external ? "引用资料" : "制度原文";
  el("sourceContext").textContent =
    (external ? "检索摘录" : "《管理制度汇编》") + " · " + turn.sources.length + " 处引用";
  const list = el("sourceList");
  list.innerHTML = turn.sources.map(sourceHtml).join("");
  layout.classList.remove("menu-open");
  drawer.hidden = false;
  syncPanels();
  const card = list.children[index];
  card.classList.add("current");
  list.scrollTop = card.offsetTop - 8;
  if (focus && overlay.matches) drawer.querySelector("button").focus();
}
function updateSourceButton() {
  selected = active?.turns.findLast((t) => t.sources.length);
  el("btnToggleRight").hidden = !selected;
}

function renderHistory() {
  const list = el("recentChats");
  list.innerHTML = "";
  if (!history.length) {
    list.innerHTML = '<div class="history-empty">暂无对话记录</div>';
    return;
  }
  for (const chat of history) {
    const item = document.createElement("button");
    item.className = "recent" + (chat === active ? " current" : "");
    item.title = chat.title;
    item.innerHTML = icon("chat") + "<span>" + esc(chat.title) + "</span>";
    item.onclick = () => openChat(chat);
    const row = document.createElement("div");
    row.className = "history-row";
    const remove = document.createElement("button");
    remove.className = "removeChat";
    remove.title = "移除此对话";
    remove.setAttribute("aria-label", "移除对话 " + chat.title);
    remove.innerHTML = icon("trash");
    remove.onclick = () => {
      const index = history.indexOf(chat);
      if (index < 0) return;
      history.splice(index, 1);
      persistHistory();
      if (chat === active) newChat(chat.topic);
      else renderHistory();
      toast("已移除该对话，已存条款仍可在收藏中查看");
    };
    row.append(item, remove);
    list.append(row);
  }
  if (history.length >= 2) {
    const clearAll = document.createElement("button");
    clearAll.className = "text-btn";
    clearAll.style.cssText = "margin:6px 8px 2px;font-size:12px;color:var(--muted)";
    clearAll.textContent = "清空本机历史";
    clearAll.onclick = () => {
      if (!window.confirm("确定清空本机保存的最近对话吗？（已收藏条款不受影响）")) return;
      history.length = 0;
      persistHistory();
      newChat(active?.topic || general);
      toast("已清空本机对话历史");
    };
    list.append(clearAll);
  }
}

function savedRefs(turn) {
  return turn.topic === general
    ? turn.sources.filter((s) => s.source_kind !== "retrieval").map((s) => s.clause_id)
    : [];
}

function search(saved = false) {
  let groups = [];
  if (!session.user) return;
  showDialog(
    saved ? "我的收藏" : "搜索对话",
    `<input type="search" aria-label="关键词" id="filter" placeholder="搜索问题或回答">
    <p class="muted">${saved ? "制度条款按账号保留。售后记录仅在本页可见。" : "全员制度对话已按账号暂存在本机（最多保留 20 组）；售后记录仅当前页面可见。"}</p><div id="matches"></div>`,
  );
  const filter = el("filter"),
    results = el("matches");
  filter.oninput = () => {
    const term = filter.value.trim().toLowerCase();
    results.replaceChildren();
    for (const chat of history)
      for (const turn of [...chat.turns].reverse()) {
        if ((saved && !turn.saved) || !(turn.query + turn.answer).toLowerCase().includes(term)) continue;
        const btn = document.createElement("button");
        btn.className = "item";
        btn.innerHTML = icon(saved ? "star" : "chat") + "<span>" + esc(turn.query) + "</span>" + icon("next");
        btn.onclick = () => {
          closeDialog();
          openChat(chat, turn);
        };
        results.append(btn);
      }
    for (const group of groups) {
      const refs = group.refs.join("、");
      const title = group.sources[0]?.section_title || "原条款已更新";
      if (!(title + refs + group.sources.map((s) => s.snippet).join("")).toLowerCase().includes(term))
        continue;
      const wrap = document.createElement("div");
      wrap.className = "saved-row";
      wrap.innerHTML = `<button class="item">${icon("books")}<span>${esc(title)}<small>${esc(refs)}</small></span></button>
        <button class="icon-btn" title="移除已存条款" aria-label="移除已存条款">${icon("trash")}</button>`;
      wrap.firstElementChild.onclick = () => {
        const panel = showDialog(
          "收藏的制度条款",
          '<button class="text-btn" id="backSaved">返回收藏</button>' +
            (group.sources.map(sourceHtml).join("") || "<p>这些条款已更新，请查阅最新制度。</p>"),
        );
        panel.querySelector("#backSaved").onclick = () => search(true);
      };
      wrap.lastElementChild.onclick = async () => {
        try {
          await api("bookmarks", { method: "PUT", data: { refs: group.refs, saved: false } });
          if (!results.isConnected) return;
          groups = groups.filter((g) => g !== group);
          for (const chat of history)
            for (const t of chat.turns) {
              if (savedRefs(t).join("、") !== refs) continue;
              t.saved = false;
              if (chat === active)
                log.children[chat.turns.indexOf(t)]
                  ?.querySelector(".save")
                  ?.setAttribute("aria-pressed", "false");
            }
          filter.oninput();
        } catch (error) {
          report(error);
        }
      };
      results.append(wrap);
    }
    if (!results.childElementCount)
      results.textContent = term
        ? "没有找到匹配内容"
        : saved
          ? "点击回答下方的星标即可收藏。"
          : "暂无对话记录";
  };
  filter.oninput();
  if (saved)
    api("bookmarks")
      .then((data) => {
        if (!results.isConnected) return;
        groups = data.items;
        filter.oninput();
      })
      .catch(report);
}

function applyAnnouncement() {
  const cfg = session.config;
  const bar = el("announcementBar");
  const text = cfg?.announcement_enabled ? (cfg.announcement_text || "").trim() : "";
  if (text && text !== dismissedAnnouncement) {
    el("announcementText").textContent = text;
    bar.hidden = false;
  } else {
    el("announcementText").textContent = "";
    bar.hidden = true;
  }
}

function samples() {
  const policy = active.topic === general;
  const cfg = session.config;
  const generalSets =
    Array.isArray(cfg?.general_suggestions) && cfg.general_suggestions.length
      ? cfg.general_suggestions
      : suggestions;
  const aftersalesList =
    Array.isArray(cfg?.aftersales_suggestions) && cfg.aftersales_suggestions.length
      ? cfg.aftersales_suggestions
      : session.topics.find((t) => t.topic_id === active.topic)?.sample_questions || [];
  const sets = policy ? generalSets : [aftersalesList];
  const questions = sets[batch % sets.length] || [];
  el("refresh").hidden = sets.length < 2;
  el("scopeLabel").textContent = policy ? "企业管理制度" : "售后与工程";
  el("tools").hidden = !policy;
  el("serviceTools").hidden = policy || !session.user?.authorized_topics?.includes("aftersales_tech");
  document.querySelector("main footer").lastChild.textContent = policy
    ? cfg?.policy_footer || "AI 回答仅供参考，重要事项请与行政人事部核实"
    : cfg?.aftersales_footer || "请按设备手册和现场规程核实，建议不会自动记为已执行。";
  el("subtitle").textContent = policy
    ? cfg?.policy_subtitle || "今天有什么可以帮你？"
    : cfg?.aftersales_subtitle || "想了解哪些售后或工程问题？";
  const grid = el("sampleQuestionGrid");
  grid.innerHTML = "";
  questions.forEach((question, i) => {
    const b = document.createElement("button");
    b.className = "sample-btn";
    b.innerHTML =
      icon(["clock", "calendar", "doc"][i % 3]) + "<span>" + esc(question) + "</span>" + icon("insert");
    b.onclick = () => fill(question);
    grid.append(b);
  });
}

function scope() {
  const html = session.topics
    .map(
      (
        t,
      ) => `<button class="item topic ${t.topic_id === active.topic ? "current" : ""}" ${t.authorized ? "" : "disabled"}>
    ${icon(t.authorized ? "layers" : "lock")}<span>${esc(t.name)}<small>${esc(t.badge)}${t.authorized ? "" : " · 当前部门未授权"}</small></span>
    ${t.topic_id === active.topic ? icon("check") : ""}</button>`,
    )
    .join("");
  const box = showDialog(
    "选择知识库",
    html + '<p class="muted">切换知识库将开启新对话，原对话保留在本页历史中。</p>',
  );
  box.querySelectorAll(".topic").forEach(
    (btn, i) =>
      (btn.onclick = () => {
        closeDialog();
        const t = session.topics[i];
        if (t.authorized && t.topic_id !== active.topic) newChat(t.topic_id);
      }),
  );
}

function resizeInput() {
  input.style.height = "auto";
  input.style.height =
    Math.min(input.scrollHeight, Math.max(70, Math.min(154, window.innerHeight * 0.2))) + "px";
  send.classList.toggle("ready", !!input.value.trim());
}

function fill(text) {
  input.value = text;
  resizeInput();
  input.focus();
  input.setSelectionRange(text.length, text.length);
}

function syncControls() {
  const blocked = !session.user;
  input.disabled =
    send.disabled =
    el("btnNewChat").disabled =
    el("mobileNew").disabled =
    el("scope").disabled =
      blocked;
  el("starters").inert = blocked;
  el("library").disabled = blocked;
  send.innerHTML = icon(stream ? "stop" : "up");
  send.title = stream ? "停止生成" : "发送";
  send.setAttribute("aria-label", send.title);
  send.classList.toggle("stop", !!stream);
  document.querySelector(".key-tip").textContent = stream ? "停止生成" : "Enter 发送";
}

function stop() {
  if (!stream) return;
  const pending = stream;
  stream = null;
  pending.controller.abort();
  pending.turn.error = "已停止生成";
  pending.turn.sources = [];
  pending.turn.cards = [];
  renderTurn(pending.turn, pending.node);
  syncControls();
}

function newChat(topic = active?.topic || general) {
  if (!session.user) return;
  openChat({ topic, turns: [], conversationId: "", title: "智能问答" });
}

function updateMode() {
  const home = !active?.turns.length;
  stage.classList.toggle("home", home);
  log.hidden = home;
  el("welcomeCard").hidden = el("starters").hidden = !home;
  input.placeholder = home
    ? active?.topic === general
      ? "输入问题，查询制度或办理流程…"
      : "输入售后或工程问题…"
    : "继续提问…";
  el("chatTitle").textContent = home && mobile.matches ? "华兴隆智能助手" : active?.title || "智能问答";
  el("toEnd").hidden = true;
}

function openChat(chat, target) {
  if (chat !== active) stop();
  if (active) active.draft = input.value;
  closePanels();
  active = chat;
  batch = 0;
  input.value = chat.draft || "";
  updateMode();
  samples();
  renderHistory();
  resizeInput();
  log.replaceChildren();
  for (const turn of active.turns) {
    const node = addTurn(turn);
    if (stream?.turn === turn) stream.node = node;
    renderTurn(turn, node);
  }
  updateSourceButton();
  stage.scrollTop = 0;
  if (target) log.children[chat.turns.indexOf(target)].scrollIntoView({ block: "start" });
  else scrollEnd();
}

function addTurn(turn) {
  const node = document.createElement("article");
  node.className = "turn";
  node.innerHTML = `<div class="bubble-user">${esc(turn.query)}</div>
    <div class="ai-heading"><img src="/logo.svg?v=2" width="23" height="23" alt="">华兴隆智能助手</div>
    <div class="ai-content"></div><div class="response-actions"></div>`;
  log.append(node);
  return node;
}

function scrollEnd() {
  follow = true;
  log.scrollTop = log.scrollHeight;
  el("toEnd").hidden = true;
}
log.addEventListener("scroll", () => {
  follow = log.scrollHeight - log.clientHeight - log.scrollTop < 50;
  el("toEnd").hidden = follow;
});
function questionTools(turn) {
  if (turn.topic !== general) return [["incident", "生成现场摘要"]];
  const items = [];
  if (/年假|年休假/.test(turn.query)) items.push(["annual", "试算年假"]);
  if (/迟到|早退|考勤扣款|漏卡|漏打卡|旷工/.test(turn.query)) items.push(["attendance", "试算考勤"]);
  if (/加班/.test(turn.query)) items.push(["overtime", "试算加班费"]);
  if (/补卡|漏卡|打卡/.test(turn.query)) items.push(["draft", "起草考勤说明"]);
  return items;
}

function suggestedQuestion(turn) {
  if (turn.topic !== general) return "";
  const pairs = [
    [/补卡|漏卡|打卡/, "考勤记录有误，应该怎么申诉？"],
    [/年假|年休假/, "年假可以跨年使用吗？"],
    [/病假/, "累计病假超过 30 天会影响年终奖吗？"],
    [/加班/, "加班应该怎么审批？"],
    [/迟到|早退|考勤/, "考勤有异议，应该怎么申诉？"],
  ];
  const next = pairs.find(([pattern]) => pattern.test(turn.query))?.[1];
  return next && !active.turns.some((t) => t.query === next) ? next : "";
}

function renderTurn(turn, node) {
  const content = node.querySelector(".ai-content"),
    actions = node.querySelector(".response-actions");
  content.innerHTML = turn.answer ? renderMarkdownSafe(turn.answer) : "";
  actions.replaceChildren();
  if (turn.error) {
    actions.innerHTML = `<div class="failure">${esc(turn.error)}<button class="secondary retry">${icon("refresh")}重新生成</button></div>`;
    actions.querySelector("button").onclick = () => submit(turn.query, false);
    return;
  }
  if (!turn.done) {
    if (!turn.answer) content.innerHTML = '<p class="loading">正在查找相关资料<span>…</span></p>';
    return;
  }
  for (const table of content.querySelectorAll("table")) {
    if (!table.tHead) continue;
    const labels = Array.from(table.tHead.rows[0].cells, (th) => th.textContent);
    if (labels.join("|") === "季节|上午|下午") table.classList.add("timetable");
    else table.classList.add("responsive");
    for (const row of table.tBodies[0].rows) {
      Array.from(row.cells).forEach((td, i) => (td.dataset.label = labels[i] || ""));
    }
  }
  const shortcuts = questionTools(turn);
  const heading = content.querySelector(".ai-markdown > h3:first-child");
  if (/^(结论速览|结论要点|结论先行|核算结论|先说重点)$/.test(heading?.textContent) &&
      ["UL", "OL", "P"].includes(heading.nextElementSibling?.tagName)) {
    const summary = document.createElement("section");
    summary.className = "summary";
    heading.before(summary);
    summary.append(heading, heading.nextElementSibling);
    if (/请补充|请核对后重新填写/.test(summary.textContent)) {
      const position = shortcuts.findIndex(([type]) =>
        ({
          annual: /工龄/,
          attendance: /工资（元）|分钟数|补登次数|漏卡总数/,
          overtime: /加班时长|日期类型/,
        })[type]?.test(summary.textContent),
      );
      if (position >= 0) {
        const [type, title] = shortcuts.splice(position, 1)[0];
        const button = document.createElement("button");
        button.className = "tool-link";
        button.innerHTML = icon("calculator") + "填写资料，" + title;
        button.onclick = () => tool(type, turn);
        summary.append(button);
      }
    }
  }
  const summary = content.querySelector(".summary");
  if (summary && turn.attendance && !summary.querySelector(".tool-link")) {
    const f = turn.attendance;
    const chips = [];
    if (f.late.length) chips.push("迟到 " + f.late.length + " 次");
    if (f.early.length) chips.push("早退 " + f.early.length + " 次");
    if (f.absence) chips.push("旷工 " + f.absence + " 天");
    if (f.missed)
      chips.push("漏卡 " + f.missed + " 次", "已补登 " + (f.makeup == null ? "待填" : f.makeup + " 次"));
    if (chips.length || /逐次|核对|每次/.test(summary.textContent)) {
      const row = document.createElement("div");
      row.className = "fact-check";
      row.innerHTML =
        chips.map((s) => "<span>" + esc(s) + "</span>").join("") +
        '<button class="editFacts">' +
        icon("pen") +
        "修改并重算</button>";
      row.querySelector("button").onclick = () => tool("attendance", turn);
      summary.append(row);
      const idx = shortcuts.findIndex(([type]) => type === "attendance");
      if (idx >= 0) shortcuts.splice(idx, 1);
    }
  }
  if (turn.engine === "dify_live" && !turn.sources.length) {
    const hint = document.createElement("p");
    hint.className = "muted";
    hint.textContent = "本次回答没有可核验的引用，请先向相关部门确认。";
    content.append(hint);
  }
  const next = suggestedQuestion(turn);
  const links = shortcuts
    .map(
      ([type, title]) =>
        `<button class="tool-link" data-tool="${type}">${icon(["draft", "incident"].includes(type) ? "pen" : "calculator")}${title}</button>`,
    )
    .concat(
      turn.cards.map(
        (c) =>
          `<button class="oa-btn">${icon("flow")}${c.deeplink || c.choices?.length ? "办理 · " : "查看指南 · "}${esc(c.title)}</button>`,
      ),
    )
    .join("");
  const cites = turn.sources
    .map(
      (c) => `<button class="cite-pill" title="查看引用资料">${esc(c.clause_id)} · ${esc(c.page)}</button>`,
    )
    .join("");
  actions.innerHTML = `${cites ? '<div class="citations"><span>依据</span>' + cites + "</div>" : ""}
    ${links ? '<div class="shortcuts">' + links + "</div>" : ""}
    <div class="feedback-bar">
      <button class="btn-copy" title="复制回答" aria-label="复制回答">${icon("copy")}</button>
      <button class="save" title="收藏回答" aria-label="收藏回答" aria-pressed="${!!turn.saved}">${icon("star")}</button>
      <button class="accurate">${icon("like")}回答准确</button>
      <button class="error-btn">${icon("flag")}纠错</button>
      <span class="fb-status" role="status"></span>
    </div>
    ${next ? `<button class="follow-up">${esc(next)}${icon("insert")}</button>` : ""}`;
  const nextBtn = actions.querySelector(".follow-up");
  if (nextBtn) nextBtn.onclick = () => fill(next);
  const pills = Array.from(actions.querySelectorAll(".cite-pill"));
  pills.forEach((b, i) => (b.onclick = () => openSources(turn, i)));
  if (pills.length > 3) {
    const more = document.createElement("button");
    more.className = "cite-more";
    more.type = "button";
    const expand = (show) => {
      pills.slice(3).forEach((b) => (b.hidden = !show));
      more.setAttribute("aria-expanded", String(show));
      more.textContent = show ? "收起" : "另有 " + (pills.length - 3) + " 条依据";
    };
    expand(false);
    more.onclick = () => expand(more.getAttribute("aria-expanded") !== "true");
    actions.querySelector(".citations").append(more);
  }
  actions.querySelectorAll(".oa-btn").forEach((b, i) => (b.onclick = () => approval(turn.cards[i])));
  actions.querySelectorAll("[data-tool]").forEach((b) => (b.onclick = () => tool(b.dataset.tool, turn)));
  actions.querySelector(".btn-copy").onclick = async () => {
    try {
      const text = Array.from(content.querySelectorAll("p,li,h3,h4,tr"), (n) =>
        n.tagName === "TR" ? Array.from(n.cells, (c) => c.textContent).join("\t") : n.textContent,
      ).join("\n");
      await navigator.clipboard.writeText(text);
      toast("已复制回答");
    } catch {
      window.getSelection().selectAllChildren(content);
      toast("请手动复制选中的内容");
    }
  };
  actions.querySelector(".save").onclick = async (e) => {
    const btn = e.currentTarget;
    const refs = savedRefs(turn),
      saved = !turn.saved;
    btn.disabled = true;
    try {
      if (refs.length) await api("bookmarks", { method: "PUT", data: { refs, saved } });
      turn.saved = saved;
      persistHistory();
      if (!btn.isConnected) return;
      btn.setAttribute("aria-pressed", String(saved));
      toast(saved ? (refs.length ? "制度条款已保存到我的收藏" : "回答已收藏到当前页面") : "已取消收藏");
    } catch (error) {
      report(error);
    } finally {
      btn.disabled = false;
    }
  };
  actions.querySelector(".accurate").onclick = () => feedback(turn);
  actions.querySelector(".error-btn").onclick = () => correct(turn);
  updateRating(turn);
}

function updateRating(turn) {
  const node = log.children[active?.turns.indexOf(turn)];
  if (!node) return;
  const acc = node.querySelector(".accurate"),
    err = node.querySelector(".error-btn");
  acc.disabled = !!(turn.sending || turn.rating);
  err.disabled = !!turn.sending || turn.rating === "error";
  if (turn.rating === "accurate") acc.innerHTML = icon("check") + "已标记准确";
  if (turn.rating === "error") err.innerHTML = icon("check") + "已提交纠错";
  node.querySelector(".fb-status").textContent = turn.status || "";
}

function correct(turn) {
  showDialog(
    "提交纠错",
    `<form id="feedbackForm">
    <label class="field">问题类型<select id="fbErrorTag"><option>核算结果有误</option><option>条款或页码有误</option><option>制度已更新</option><option>内容不完整</option><option>其他问题</option></select></label>
    <label class="field">补充说明（选填）<textarea id="fbComment" maxlength="2000" rows="4" placeholder="请说明需要核对的地方"></textarea></label>
    <p class="muted">问题、回答摘要和补充说明将提交给运维人员核对。</p>
    <div class="actions"><button type="submit" class="primary">提交纠错</button></div></form>`,
  );
  el("feedbackForm").onsubmit = (e) => {
    e.preventDefault();
    feedback(turn, e.target);
  };
}

async function feedback(turn, form) {
  if (turn.sending) return;
  const rating = form ? "error" : "accurate";
  if (form) form.querySelector("button").disabled = true;
  turn.sending = true;
  turn.status = "提交中…";
  updateRating(turn);
  try {
    const result = await api("feedback", {
      method: "POST",
      data: {
        message_id: turn.id,
        topic_id: turn.topic,
        query: turn.query.slice(0, 2000),
        answer_excerpt: turn.answer.slice(0, 350),
        rating,
        error_tag: form ? el("fbErrorTag").value : "",
        comment: form ? el("fbComment").value : "",
      },
    });
    if (result.ok !== true) throw new Error("提交失败，请重试。");
    turn.rating = rating;
    turn.status = "";
    if (form?.isConnected) closeDialog();
    toast("感谢反馈，已记录");
    adminBadge();
  } catch (error) {
    turn.status = "提交失败，请重试";
    if (form?.isConnected) report(error);
  } finally {
    turn.sending = false;
    if (form) form.querySelector("button").disabled = false;
    updateRating(turn);
  }
}

function tool(kind, turn = null) {
  if (!session.user) return;
  if (kind === "incident" || kind === "diagnose") {
    if (!session.user.authorized_topics.includes("aftersales_tech")) return;
    if (kind === "diagnose") {
      fill("设备型号：\n报警代码：\n现场现象：");
      input.setSelectionRange(5, 5);
      return;
    }
    let fields = [];
    if (turn) {
      const model = turn.query.match(/(?:型号|机型)[：:]?\s*([^，。\n\s]+)/)?.[1] || "";
      const sources = turn.sources.map((s) => s.source_doc + " " + s.page).join("、");
      const reference = sources ? "资料依据　" + sources + "\n" + turn.answer.replace(/[#*]/g, "") : "";
      fields = [model, turn.query.slice(0, 1800), "", "", reference.slice(0, 1800)];
    }
    return draft("售后现场故障处理摘要", fields);
  }
  if (kind === "draft") return draft();
  if (kind === "oa") return approvals();
  if (stream) return toast("请先停止生成，或等待回答完成。");
  calculate(kind, (question) => submit(question, false), turn?.query || "", turn?.attendance);
}

// Carry only explicit missing-field replies forward in local mode, never unrelated turns.
function completeFollowup(query) {
  const prev = active.turns.at(-1);
  if (
    !prev?.done ||
    !["policy_rules", "local_fallback"].includes(prev.engine) ||
    !prev.answer.includes("请补充")
  )
    return query;
  const missing = prev.answer
    .split("请补充")
    .slice(1)
    .map((s) => s.split("。")[0])
    .join("、");
  if (/月基本工资/.test(missing) && /^\d{1,8}(?:\.\d{1,2})?\s*元?$/.test(query) && parseFloat(query) > 0)
    return prev.query + "，月基本工资" + query;
  if (/已补登次数/.test(missing) && /^(?:已?补登)?\s*\d{1,2}\s*次?$/.test(query))
    return prev.query + "，已补登" + query.match(/\d+/)[0] + "次";
  if (/分钟数/.test(missing) && /^\d+\s*(?:分钟|小时)$/.test(query) && !/迟到.*早退|早退.*迟到/.test(missing))
    return prev.query + "。" + (missing.includes("早退") ? "早退" : "迟到") + query;
  if (/工龄/.test(missing) && /^\d+(?:\.\d+)?\s*年$/.test(query) && !missing.includes("、"))
    return prev.query + "，" + (missing.includes("本司") ? "本司工龄" : "社会工龄") + query;
  const leave = /年假|年休假/.test(prev.query);
  const overtime = /加班/.test(prev.query);
  const attendance = /迟到|早退|漏卡/.test(prev.query);
  if (leave && /(?:入职|工龄|司龄)\s*\d/.test(query) && !/年假|年休假/.test(query))
    return prev.query + "。补充：" + query;
  if (
    attendance &&
    /(?:底薪|月薪|基本工资|迟到|早退)\s*\d/.test(query) &&
    !(/迟到|早退/.test(query) && /底薪|月薪|基本工资/.test(query))
  )
    return prev.query + "。补充：" + query;
  if (overtime && /^(周末|工作日|休息日|法定节假日|\d+\s*小时)/.test(query)) {
    if (/^\d+\s*小时/.test(query)) query = "加班" + query;
    return prev.query + "。补充：" + query;
  }
  return query;
}

function titleFor(query) {
  const salary = /底薪|月薪|工资/.test(query);
  if (salary && /迟到|早退|考勤|漏卡|旷工/.test(query))
    return /年假/.test(query) ? "考勤扣款与年假试算" : "考勤扣款试算";
  if (salary && /加班/.test(query)) return "加班费试算";
  return query.replace(/\d{7,}/g, "…").slice(0, 60);
}

async function submit(text, followup = true) {
  if (!text.trim() || !session.user || stream || !active) return;
  const chat = active;
  const query = followup ? completeFollowup(text.trim()) : text.trim();
  if (query.length > 4000) return toast("问题过长，请缩短后再提交。");
  if (input.value.trim() === text.trim()) input.value = "";
  chat.draft = input.value;
  if (!chat.turns.length) chat.title = titleFor(query);
  const old = history.indexOf(chat);
  if (old >= 0) history.splice(old, 1);
  history.unshift(chat);
  const turn = { query, answer: "", sources: [], cards: [], topic: chat.topic };
  chat.turns.push(turn);
  closePanels();
  updateMode();
  updateSourceButton();
  renderHistory();
  resizeInput();
  const controller = new AbortController();
  const work = (stream = { turn, controller, node: addTurn(turn) });
  syncControls();
  renderTurn(turn, work.node);
  scrollEnd();
  if (mobile.matches) input.blur();
  else input.focus({ preventScroll: true });
  let frame;
  const paint = () => {
    frame = null;
    if (work !== stream) return;
    work.node.querySelector(".ai-content").innerHTML = renderMarkdownSafe(turn.answer);
    if (follow) scrollEnd();
  };
  const sentAt = performance.now();
  const waiting = setTimeout(() => {
    if (stream !== work || turn.answer) return;
    const hint = work.node.querySelector(".loading");
    if (hint) hint.textContent = "仍在等待回答，可以随时停止。";
  }, 6000);
  const timeout = setTimeout(() => controller.abort(), 90000);
  try {
    await readAnswer(
      {
        query,
        topic_id: chat.topic,
        conversation_id: chat.conversationId,
        prefer_rules: chat.topic === general,
      },
      controller.signal,
      (event, data) => {
        if (stream !== work) return;
        if (event === "meta") {
          turn.engine = data.engine_mode;
          turn.answer = "";
          session.engine = turn.engine === "dify_live" ? "Dify 实时回答" : "本地制度检索与计算";
        } else if (event === "delta") {
          if (!turn.answer && data.text) turn.firstMs = Math.round(performance.now() - sentAt);
          turn.answer += data.text;
          if (!frame) frame = requestAnimationFrame(paint);
        } else if (event === "sources") {
          turn.sources = data.citations || [];
          turn.cards = data.oa_cards || [];
        } else if (event === "done") {
          turn.id = data.message_id;
          turn.attendance = data.attendance;
          turn.answer = data.answer_text || turn.answer;
          if (!turn.answer) throw new Error("未收到回答，请重试。");
          turn.done = true;
          chat.conversationId = data.conversation_id || "";
          if (turn.firstMs != null) session.engine += " · 首字 " + (turn.firstMs / 1000).toFixed(2) + " 秒";
          session.engine += " · 网关总耗时 " + data.latency_ms + " ms";
        }
      },
    );
  } catch (error) {
    if (stream !== work) return;
    turn.sources = [];
    turn.cards = [];
    turn.error = controller.signal.aborted ? "等待超时，请重试。" : error.message;
  } finally {
    clearTimeout(waiting);
    clearTimeout(timeout);
    cancelAnimationFrame(frame);
    if (stream === work) {
      stream = null;
      syncControls();
      renderTurn(turn, work.node);
      if (turn.done) persistHistory();
      if (turn.done && turn.answer.includes("请补充")) {
        const requested = turn.answer.split("请补充")[1].split("。")[0].replaceAll("*", "").trim();
        input.placeholder =
          "请补充" + requested + (requested === "月基本工资（元）" ? "，可直接输入金额" : "");
      }
      updateSourceButton();
      if (turn.sources.length && !overlay.matches && follow) openSources(turn, 0, false);
      if (follow) {
        const node = work.node;
        // A long reply should open at its conclusion, not at a wall of footnotes.
        log.scrollTop = node.offsetHeight > log.clientHeight ? node.offsetTop - 16 : log.scrollHeight;
        el("toEnd").hidden = log.scrollHeight - log.clientHeight - log.scrollTop < 50;
      }
    }
  }
}

function clearPage() {
  stop();
  history.length = 0;
  active = selected = null;
  input.value = "";
  el("dept").textContent = "";
  el("avatar").textContent = "";
  el("name").textContent = "账号与登录";
  el("greetingName").textContent = "";
  el("subtitle").textContent = "今天有什么可以帮你？";
  el("scopeLabel").textContent = "企业管理制度";
  el("btnAdminOps").hidden = el("globalAlertBar").hidden = el("announcementBar").hidden = el("toast").hidden = true;
  el("adminPendingBadge").textContent = "";
  el("globalAlertText").textContent = "";
  el("announcementText").textContent = "";
  el("sourceContext").textContent = "";
  el("sourceList").replaceChildren();
  el("sampleQuestionGrid").replaceChildren();
  el("serviceTools").hidden = true;
  log.replaceChildren();
  closeDialog();
  closePanels();
  updateMode();
  syncControls();
  updateSourceButton();
  renderHistory();
}
window.addEventListener("sessionreset", clearPage);
window.addEventListener("sessionerror", (e) => {
  el("globalAlertBar").hidden = false;
  el("globalAlertText").textContent = e.detail;
  el("name").textContent = session.mode === "mock" ? "切换测试账号" : "登录失败";
});
window.addEventListener("sessionready", () => {
  const u = session.user;
  el("avatar").textContent = u.name.slice(0, 1);
  el("name").textContent = u.name;
  el("dept").textContent = u.departments.join(" / ");
  el("greetingName").textContent = "，" + u.name;
  el("btnAdminOps").hidden = !u.is_admin;
  syncControls();
  applyAnnouncement();
  restoreHistory();
  newChat(general);
  adminBadge();
});
window.addEventListener("configupdated", () => {
  applyAnnouncement();
  if (active) samples();
});
el("dismissAnnouncement").onclick = () => {
  dismissedAnnouncement = (session.config?.announcement_text || "").trim();
  el("announcementBar").hidden = true;
};
el("relogin").onclick = () => login();
el("profile").onclick = profile;
el("help").onclick = help;
el("library").onclick = library;
el("scope").onclick = scope;
el("searchChats").onclick = () => search();
el("bookmarks").onclick = () => search(true);
el("btnAdminOps").onclick = () => admin();
el("btnNewChat").onclick = el("mobileNew").onclick = () => newChat();
el("toEnd").onclick = scrollEnd;
el("refresh").onclick = () => {
  batch++;
  samples();
};
el("btnToggleLeft").onclick = toggleMenu;
el("btnToggleRight").onclick = () => (drawer.hidden ? openSources(selected) : closePanels());
document.querySelectorAll("[data-close-panel]").forEach((b) => (b.onclick = closePanels));
document
  .querySelectorAll("#tools [data-tool],#serviceTools [data-tool]")
  .forEach((b) => (b.onclick = () => tool(b.dataset.tool)));
el("chatForm").onsubmit = (e) => {
  e.preventDefault();
  if (stream) stop();
  else if (!input.value.trim()) input.focus();
  else submit(input.value);
};
input.oninput = resizeInput;
input.onkeydown = (e) => {
  if (e.key !== "Enter" || e.shiftKey || e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  if (!stream && !e.repeat) submit(input.value);
};
document.addEventListener("keydown", (e) => {
  if (el("modal").open || el("scan").open || e.isComposing) return;
  if (e.key === "Escape") closePanels();
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    search();
  }
});
mobile.onchange = () => {
  closePanels();
  updateMode();
};
overlay.onchange = syncPanels;
window.addEventListener("resize", resizeInput);
function fitKeyboard() {
  const view = window.visualViewport;
  if (!view || view.scale !== 1) return;
  layout.style.height = view.height + "px";
  if (mobile.matches && document.activeElement === input && !log.hidden && follow) scrollEnd();
}
window.visualViewport?.addEventListener("resize", fitKeyboard);
fitKeyboard();
login();
