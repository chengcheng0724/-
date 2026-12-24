import { session, api } from "./client.js";
import { escapeHtml as esc, icon } from "./render.js";
import { el, showDialog, closeDialog, report } from "./panels.js";

export function calculate(start, send, prior = "", facts = null) {
  const tabs = { attendance: "考勤扣款", annual: "年假天数", overtime: "加班费" };
  const root = showDialog(
    "制度试算",
    `<div class="tabs">${Object.entries(tabs)
      .map(([k, v]) => `<button data-mode="${k}" class="${start === k ? "selected" : ""}">${v}</button>`)
      .join("")}</div>
    <form id="calc"></form>`,
  );
  root
    .querySelectorAll("[data-mode]")
    .forEach((b) => (b.onclick = () => calculate(b.dataset.mode, send, prior)));
  const form = el("calc");
  const number = (name, label, value, max, min = 0, required = true) => `<label class="field">${label}
    <input type="number" step="0.01" inputmode="decimal" min="${min}" max="${max}" name="${name}" value="${esc(value)}" ${required ? "required" : ""}></label>`;
  const salary = number(
    "salary",
    "月基本工资（元）" + (start === "overtime" ? " · 选填" : ""),
    prior.match(/(?:底薪|基本工资|月薪)\s*(\d+(?:\.\d+)?)/)?.[1],
    99999999,
    0.01,
    start !== "overtime",
  );
  let fields;
  if (start === "attendance") {
    fields =
      '<p class="muted">请逐次填写时长。单次达到 180 分钟时，需要提供月基本工资以试算旷工扣薪。</p><div id="records"></div><button id="addRecord" type="button" class="text-btn">＋ 添加记录</button>' +
      `<div class="punch-fields"><label class="field">当月漏卡（次）<input type="number" min="0" max="99" inputmode="numeric" name="missed" placeholder="0" value="${esc(facts?.missed || "")}"></label>
        <label class="field">其中已补登（次）<input type="number" name="makeup" min="0" inputmode="numeric" value="${esc(facts?.makeup)}" placeholder="未补登填 0"></label></div>` +
      '<label class="field">另有旷工天数（不含迟到、早退折算）<input type="number" step="0.5" min="0" max="31" name="absence" placeholder="0" value="' +
      esc(facts?.absence || "") +
      '"></label>' +
      salary;
  } else if (start === "annual") {
    fields =
      number(
        "company",
        "本司连续工龄（年）",
        prior.match(/(?:入职|司龄|本司工龄)\s*(\d+(?:\.\d+)?)/)?.[1],
        80,
      ) +
      number("social", "社会累计工龄（年）", prior.match(/(?:社会|累计)工龄\s*(\d+(?:\.\d+)?)/)?.[1], 80) +
      '<p class="muted">社会累计工龄包含本司工龄。试算全年天数，不扣减已休假期。</p>';
  } else {
    fields =
      '<label class="field">加班日期类型<select name="day" required><option value="">请选择</option><option>工作日</option><option>休息日</option><option>法定节假日</option></select></label>' +
      number(
        "hours",
        "已获批的加班时长（小时）",
        prior.match(/加班\s*(\d+(?:\.\d+)?)\s*小时/)?.[1],
        744,
        0.01,
      ) +
      salary;
  }
  form.innerHTML =
    fields +
    '<p class="muted">提交后将以问题形式发送试算数据。</p><div class="actions"><button class="primary">开始试算</button></div>';
  if (start === "overtime")
    form.elements.day.value =
      prior.match(/法定节假日|工作日|休息日/)?.[0] || (/周末|周六|周日/.test(prior) ? "休息日" : "");
  if (start === "attendance") {
    const list = el("records");
    const salaryField = form.elements.salary;
    const updateSalary = () => {
      const missed = Number(form.elements.missed.value);
      form.elements.makeup.required = missed > 0;
      form.elements.makeup.max = String(missed);
      for (const field of list.querySelectorAll("input"))
        field.required = !missed && !Number(form.elements.absence.value);
      const needed =
        Number(form.elements.absence.value) > 0 ||
        Array.from(list.querySelectorAll("input")).some((input) => input.valueAsNumber >= 180);
      salaryField.closest("label").hidden = !needed;
      salaryField.disabled = !needed;
      salaryField.required = needed;
    };
    form.oninput = updateSalary;
    const add = (kind = "迟到", minutes = "") => {
      const row = document.createElement("div");
      row.className = "inline record";
      row.innerHTML = `<select aria-label="考勤类型"><option>迟到</option><option>早退</option></select>
        <input aria-label="时长（分钟）" type="number" required min="1" max="1440" inputmode="numeric" placeholder="分钟">
        <button type="button" class="icon-btn" aria-label="删除记录">${icon("trash")}</button>`;
      row.children[0].value = kind;
      row.children[1].value = minutes;
      row.lastElementChild.onclick = () => {
        if (list.childElementCount > 1) row.remove();
        else row.children[1].value = "";
        updateSalary();
      };
      list.append(row);
    };
    if (facts) {
      for (const t of facts.late) add("迟到", t);
      for (const t of facts.early) add("早退", t);
    } else {
      const segments = prior.split(/(迟到|早退|加班|请假|事假|病假|漏卡)/);
      for (let i = 1; i < segments.length; i += 2) {
        if (!["迟到", "早退"].includes(segments[i])) continue;
        const duration = /(\d+(?:\.\d+)?)\s*(?:小时(?:\s*(\d{1,2})\s*分(?:钟)?)?|(分钟|分))/g;
        for (const [, value, extra, minuteUnit] of segments[i + 1].matchAll(duration))
          add(segments[i], minuteUnit ? +value : +value * 60 + Number(extra || 0));
      }
    }
    if (!list.children.length && !facts?.missed && !facts?.absence) add();
    updateSalary();
    el("addRecord").onclick = () => {
      if (list.childElementCount < 62) add();
      updateSalary();
    };
  }
  form.querySelector("input:enabled:invalid,select:enabled:invalid,textarea:invalid")?.focus();
  form.onsubmit = (e) => {
    e.preventDefault();
    const values = Object.fromEntries(new FormData(form));
    const wage = values.salary ? "，月基本工资" + Number(values.salary) + "元" : "";
    let question;
    if (start === "annual") {
      if (+values.social < +values.company) return report(new Error("社会累计工龄不能小于本司工龄。"));
      question = `我入职${+values.company}年，社会累计工龄${+values.social}年，年假有几天？`;
    } else if (start === "overtime") {
      question = `我在${values.day}加班${+values.hours}小时，已提前获批${wage}，加班费怎么算？`;
    } else {
      const records = Array.from(
        [...el("records").children].filter((row) => row.children[1].value),
        (row) => row.children[0].value + Number(row.children[1].value) + "分钟",
      );
      if (+values.absence) records.push(`另有旷工${+values.absence}天`);
      if (+values.missed) records.push(`漏卡${+values.missed}次，已补登${+values.makeup}次`);
      if (!records.length) return report(new Error("请填写一项考勤记录。"));
      question = "本月" + records.join("，") + wage + "，考勤扣款怎么算？";
    }
    closeDialog();
    send(question);
  };
}

const baseTemplates = {
  特殊考勤说明: ["日期和实际到离岗时间", "漏卡原因", "可供核实的记录"],
  请假申请: ["假别与起止时间", "请假原因", "工作交接安排"],
  考勤申诉: ["待核对的考勤记录", "实际情况", "证明材料与复核请求"],
  工作交接清单: ["交接双方和日期", "在办事项与截止时间", "文件位置和后续联系人"],
  项目周报: ["项目名称与周期", "本周完成情况", "风险及所需支持", "下周计划"],
  会议纪要: ["会议主题与时间", "参会人员", "讨论要点与决定", "待办事项、负责人和期限"],
};

const aftersalesTemplates = {
  售后现场故障处理摘要: [
    "项目与设备型号",
    "故障现象与报警码",
    "已实际执行的操作与结果",
    "遗留问题与备件需求",
    "待核实建议与资料出处（选填）",
  ],
};

function availableTemplates() {
  if (session.user?.authorized_topics?.includes("aftersales_tech")) {
    return { ...baseTemplates, ...aftersalesTemplates };
  }
  return baseTemplates;
}

export function draft(title = "特殊考勤说明", saved = []) {
  const templates = availableTemplates();
  const safeTitle = Object.hasOwn(templates, title) ? title : "特殊考勤说明";
  const onsite = safeTitle === "售后现场故障处理摘要";
  const fields = templates[safeTitle];
  showDialog(
    "文书起草",
    `<form id="draft">
    <label class="field">选择模板<select id="template">${Object.keys(templates)
      .map((t) => `<option ${t === safeTitle ? "selected" : ""}>${t}</option>`)
      .join("")}</select></label>
    ${onsite ? '<p class="notice">请核对现场信息。助手建议单独列出，已执行操作由现场人员填写。</p>' : ""}
    ${fields.map((label, i) => `<label class="field">${label}<textarea maxlength="1800" rows="2" ${onsite && i === 4 ? "" : "required"} name="field">${esc(saved[i])}</textarea></label>`).join("")}
    <div class="actions"><button class="primary">生成可编辑初稿</button></div></form>`,
  );
  el("template").onchange = (e) => draft(e.target.value);
  el("draft").onsubmit = (e) => {
    e.preventDefault();
    const values = new FormData(e.target).getAll("field").map((s) => s.trim());
    if (values.some((v, i) => !v && !(onsite && i === 4))) return report(new Error("请填写各项内容。"));
    const [when, why, proof] = values;
    const sign = "\n\n" + session.user.departments.join(" / ") + "　" + session.user.name;
    const text =
      {
        特殊考勤说明: `本人在 ${when} 未能正常打卡，具体原因为${why}。\n可供核实的记录如下。\n${proof}\n现申请核实上述出勤情况并办理补登，谢谢。`,
        请假申请: `因${why}，本人拟申请${when}。\n请假期间的工作交接安排如下。\n${proof}\n敬请审批。`,
        考勤申诉: `申请复核以下考勤记录。\n${when}\n\n实际情况\n${why}\n\n证明材料与复核请求\n${proof}`,
      }[safeTitle] ||
      fields
        .flatMap((f, i) => (values[i] ? [f.replace("（选填）", "") + "\n" + values[i]] : []))
        .join("\n\n");
    showDialog(
      safeTitle,
      `<textarea id="draftText" aria-label="编辑初稿" rows="11" maxlength="12000">${esc(text + sign)}</textarea>
      <div class="actions"><button id="back" class="text-btn">返回修改</button><button class="secondary" id="copyDraft">复制</button>
      <button class="primary" id="exportDraft">导出 Word</button></div>`,
    );
    const area = el("draftText");
    el("back").onclick = () => draft(safeTitle, values);
    el("copyDraft").onclick = async (e) => {
      const button = e.currentTarget;
      try {
        await navigator.clipboard.writeText(safeTitle + "\n\n" + area.value);
        button.textContent = "已复制";
      } catch {
        area.select();
        report(new Error("请手动复制选中的正文。"));
      }
    };
    el("exportDraft").onclick = async (e) => {
      const button = e.currentTarget;
      button.disabled = true;
      try {
        const response = await api("tools/document", {
          method: "POST",
          data: {
            title: safeTitle,
            text: area.value,
            template_id: onsite ? "aftersales_summary" : "general",
          },
          stream: true,
        });
        const blob = await response.blob();
        if (!area.isConnected) return;
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = safeTitle + ".docx";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      } catch (error) {
        if (area.isConnected) report(error);
      } finally {
        button.disabled = false;
      }
    };
  };
}
