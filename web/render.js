export function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatInlineMd(escapedLine) {
  return escapedLine
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
}

/**
 * 安全 Markdown 渲染器（先转义 HTML，再渲染标题、表格、无序/有序列表与加粗）
 */
export function renderMarkdownSafe(raw) {
  const lines = String(raw ?? "")
    .replace(/\r\n/g, "\n")
    .split("\n");
  const out = [];
  let inList = false;
  let listTag = "ul";
  let inTable = false;

  const closeList = () => {
    if (inList) {
      out.push(`</${listTag}>`);
      inList = false;
    }
  };
  const closeTable = () => {
    if (inTable) {
      out.push("</tbody></table></div>");
      inTable = false;
    }
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trimEnd();
    const trimmed = line.trim();

    if (!trimmed) {
      closeList();
      closeTable();
      continue;
    }

    // Markdown 表格检测
    if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
      closeList();
      const cells = trimmed
        .slice(1, -1)
        .split("|")
        .map((c) => c.trim());
      const nextLine = (lines[i + 1] || "").trim();
      const isSeparator = cells.every((c) => /^:?-{2,}:?$/.test(c));
      if (isSeparator) {
        continue;
      }
      if (!inTable && nextLine.startsWith("|") && nextLine.includes("---")) {
        out.push('<div class="table-wrap" tabindex="0"><table><thead><tr>');
        cells.forEach((c) => out.push(`<th>${formatInlineMd(escapeHtml(c))}</th>`));
        out.push("</tr></thead><tbody>");
        inTable = true;
        i += 1; // 跳过分隔行
        continue;
      }
      if (!inTable) {
        out.push('<div class="table-wrap" tabindex="0"><table><tbody>');
        inTable = true;
      }
      out.push("<tr>");
      cells.forEach((c) => out.push(`<td>${formatInlineMd(escapeHtml(c))}</td>`));
      out.push("</tr>");
      continue;
    }
    closeTable();

    if (trimmed.startsWith("#### ")) {
      closeList();
      out.push(`<h4>${formatInlineMd(escapeHtml(trimmed.slice(5)))}</h4>`);
      continue;
    }
    if (/^#{1,3} /.test(trimmed)) {
      closeList();
      out.push(`<h3>${formatInlineMd(escapeHtml(trimmed.replace(/^#+ /, "")))}</h3>`);
      continue;
    }

    if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
      if (!inList || listTag !== "ul") {
        closeList();
        out.push("<ul>");
        inList = true;
        listTag = "ul";
      }
      out.push(`<li>${formatInlineMd(escapeHtml(trimmed.slice(2)))}</li>`);
      continue;
    }

    const numMatch = trimmed.match(/^\d+\.\s+(.+)$/);
    if (numMatch) {
      if (!inList || listTag !== "ol") {
        closeList();
        out.push("<ol>");
        inList = true;
        listTag = "ol";
      }
      out.push(`<li>${formatInlineMd(escapeHtml(numMatch[1]))}</li>`);
      continue;
    }

    closeList();
    out.push(`<p>${formatInlineMd(escapeHtml(trimmed))}</p>`);
  }

  closeList();
  closeTable();
  return `<div class="ai-markdown">${out.join("")}</div>`;
}

const paths = {
  panel:
    "M5 3.5h14A2.5 2.5 0 0 1 21.5 6v12a2.5 2.5 0 0 1-2.5 2.5H5A2.5 2.5 0 0 1 2.5 18V6A2.5 2.5 0 0 1 5 3.5ZM9 4v16",
  plus: "M4.5 12h15M12 4.5v15",
  x: "m6 6 12 12M6 18 18 6",
  search: "M17.5 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5",
  star: "m12 2.8 3.1 6 6.7 1-4.9 4.7 1.2 6.7-6.1-3.1-6.1 3.1 1.2-6.7-4.9-4.7 6.7-1Z",
  books: "M3 4h4v16H3zM7 6h5v14H7zM13 5l4-1 5 15-4 1zM4 8h2m2 8h3",
  book: "M12 6q-4-3-10-1v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14",
  inbox: "M4 5h16l2 10v4H2v-4zM3 14h5l2 2h4l2-2h5",
  more: "M5 12h.2m6.8 0h.2m6.8 0h.2",
  help: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM9.4 9a2.7 2.7 0 1 1 4.1 2.3c-1.1.7-1.5 1-1.5 2.2m0 3.4h.01",
  layers: "m2 7 10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  chevron: "m6 9 6 6 6-6",
  up: "M12 20V4m-7 7 7-7 7 7",
  down: "M12 4v16m7-7-7 7-7-7",
  arrow: "M6 18 18 6M7 6h11v11",
  insert: "M18 18 6 6M17 6H6v11",
  next: "m9 6 6 6-6 6",
  calculator:
    "M6 2h12a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM8 6.5h8M8 11h.2m3.7 0h.2m3.7 0h.2M8 14.5h.2m3.7 0h.2m3.7 0V18M8 18h.2m3.7 0h.2",
  calendar:
    "M7 2v5m10-5v5M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM3 10h18m-13 5 3 2 5-4",
  pen: "M14 3H6Q4 3 4 5v14q0 2 2 2h12q2 0 2-2v-6M8 8h4m-4 4h2m2 4 1-4 7-8 2 2-7 9Z",
  edit: "M13 4H5q-2 0-2 2v13q0 2 2 2h13q2 0 2-2v-8M9 15l1-4 9-9 3 3-9 9Z",
  flow: "M8 3h8v6H8zM2 16h7v5H2zm13 0h7v5h-7zM12 9v4m-6.5 3v-3h13v3",
  refresh: "M20 5v6h-6m6 0a8.3 8.3 0 0 0-14-5M4 19v-6h6m-6 0a8.3 8.3 0 0 0 14 5",
  shield: "M12 2 4 5v6q0 7 8 11 8-4 8-11V5Zm-4 9 3 3 5-5",
  clock: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 6v6l4 2",
  chat: "M21 11.5a9.2 8.5 0 1 0-17 4L3 21l5.5-1.5a9.2 8.5 0 0 0 12.5-8Z",
  copy: "M10 8h9q2 0 2 2v9q0 2-2 2h-9q-2 0-2-2v-9q0-2 2-2ZM4 16q-1 0-1-2V5q0-2 2-2h10q1 0 1 1",
  like: "M7 10v11H3V10zm0 0 5-8q3 0 2 5l-.4 2H19q3 0 2 4l-1.6 6q-.6 2-3 2H7",
  flag: "M5 22V4q3-3 8 0 3 2 7 0v10q-3 2-7 0t-8 0",
  stop: "M6 6h12v12H6z",
  check: "m4 12 5 5L20 6",
  lock: "M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3m-4 4v3",
  trash: "M3 6h18M9 6V3h6v3m3 0-1 15H7L6 6m4 4v7m4-7v7",
  doc: "M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h4",
  download: "M12 3v12m-5-4 5 5 5-5M4 20h16",
  upload: "M12 16V4m-5 5 5-5 5 5M4 20h16",
  megaphone: "M4 10v4a1.5 1.5 0 0 0 1.5 1.5H8l6 3.5V5L8 8.5H5.5A1.5 1.5 0 0 0 4 10Zm13-1.5a5 5 0 0 1 0 7",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2",
};
export function icon(name) {
  return `<svg class="icon i-${name}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
}

export function paintIcons() {
  document.querySelectorAll("[data-icon]").forEach((node) => {
    node.insertAdjacentHTML("afterbegin", icon(node.dataset.icon));
  });
}

export function sourceHtml(src) {
  // Only wrap text matches, never run keyword replacement on generated markup.
  const text = String(src.snippet);
  const words = (src.highlights || []).filter(Boolean).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const pieces = words.length ? text.split(new RegExp("(" + words.join("|") + ")", "g")) : [text];
  const html = pieces.map((s, i) => (i % 2 ? "<mark>" + escapeHtml(s) + "</mark>" : escapeHtml(s))).join("");
  const page = Number(/^p\.(\d+)/.exec(src.page)?.[1]);
  const original = page && src.source_kind !== "retrieval"
    ? `<button class="view-page" data-page="${page}">${icon("doc")}查看扫描原件</button>`
    : "";
  return `<article class="source-card"><header><b>${escapeHtml(src.clause_id)}</b><span>${escapeHtml(src.page)}</span></header>
    <small>${escapeHtml(src.section_title)}</small><p>${html}</p>${original}</article>`;
}
