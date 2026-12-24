// Run from the project root using Node and playwright-core with Edge installed.
// npm install --no-save --no-package-lock playwright-core
// node tests/ui-smoke.cjs
// Only an isolated mock gateway may be used, as this suite exercises employee revocation.
const { chromium } = require("playwright-core");
const { spawn } = require("node:child_process");
const fs = require("node:fs"),
  os = require("node:os"),
  path = require("node:path");
const root = path.resolve(__dirname, "..");
async function run() {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "hxl-ui-"));
  const python = path.join(
    root,
    process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python",
  );
  const server = spawn(
    python,
    ["-m", "uvicorn", "gateway.app:app", "--app-dir", "src", "--host", "127.0.0.1", "--port", "0"],
    {
      cwd: root,
      windowsHide: true,
      env: {
        ...process.env,
        AUTH_MODE: "mock",
        GATEWAY_ENV: "test",
        GATEWAY_DB_PATH: path.join(temp, "gateway.db"),
        DIFY_GENERAL_API_KEY: "",
        DIFY_GENERAL_DATASET_KEY: "",
        DIFY_AFTERSALES_DATASET_KEY: "",
        DIFY_AFTERSALES_API_KEY: "",
        ADMIN_USER_IDS: "dev_admin",
        RATE_LIMIT_PER_MINUTE: "100",
        OA_SPECIAL_ATTENDANCE_URL: "",
      },
    },
  );
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Gateway startup timed out")), 15000);
      server.once("error", reject);
      server.once("exit", () => {
        clearTimeout(timer);
        reject(new Error("Gateway exited"));
      });
      server.stderr.on("data", (chunk) => {
        const match = String(chunk).match(/http:\/\/127\.0\.0\.1:\d+/);
        if (match) {
          clearTimeout(timer);
          resolve(match[0]);
        } else if (String(chunk).includes("ERROR")) console.error(String(chunk));
      });
      server.stdout.resume();
    });
    browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "msedge", headless: true });
    const p = await browser.newPage({ viewport: { width: 1366, height: 768 } });
    p.setDefaultTimeout(5000);
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    const size = (width, height) => p.setViewportSize({ width, height }),
      wait = (ms) => p.waitForTimeout(ms),
      click = (sel) => p.click(sel),
      evaluate = (fn) => p.evaluate(fn);
    const ask = async (s) => {
      await p.fill("#chatInput", s);
      await click("#btnSend");
      await p.waitForSelector("#btnSend:not(.stop)");
    };
    await p.goto(url);
    await p.waitForSelector(".sample-btn");
    const assert = require("node:assert/strict");
    const close = () => click("#closeDialog");
    const switchTo = async (id) => {
      await click("#profile");
      await p.selectOption("#mockUserSelect", id);
      await p.waitForSelector(id === "emp_resigned" ? "#globalAlertBar" : "#sampleQuestionGrid .sample-btn");
    };
    const content = (selector) => p.locator(selector).last().innerText();
    const testBounds = async () => {
      const sizes = await evaluate(() => [
        innerWidth,
        innerHeight,
        document.documentElement.scrollWidth,
        document.querySelector("#btnSend").getBoundingClientRect().bottom,
        document.querySelector("#chatMessages").clientHeight,
        document.querySelector("#chatMessages").scrollWidth,
        document.querySelector("#chatMessages").clientWidth,
      ]);
      assert.ok(
        sizes[0] >= sizes[2] && sizes[1] >= sizes[3] && sizes[4] > 0 && sizes[5] <= sizes[6],
        JSON.stringify(sizes),
      );
    };
    await click(".sample-btn");
    assert.equal(await p.locator(".turn").count(), 0);
    await p.dispatchEvent("#chatInput", "keydown", { key: "Enter", isComposing: true });
    assert.equal(await p.locator(".turn").count(), 0);
    await click("#btnSend");
    await p.waitForSelector(".feedback-bar");
    assert.match(await content(".ai-content"), /特殊考勤/);
    await click(".save");
    await p.waitForSelector('.save[aria-pressed="true"]');
    await click("#btnNewChat");
    await click("#bookmarks");
    await click("#matches button");
    assert.match(await content(".ai-content"), /特殊考勤/);
    await ask("我有几天年假？");
    assert.match(await content(".ai-content"), /请补充/);
    await click(".summary .tool-link");
    assert.ok(await p.isVisible("[name=company]"));
    await close();
    await ask("本司工龄2年，社会工龄11年");
    assert.match(await content(".ai-content"), /10 天/);
    await ask("周末加班能补休吗？");
    assert.doesNotMatch(await content(".ai-content"), /100.00/);
    await click(".turn:first-child .cite-pill");
    assert.match(await content(".source-card.current"), /4.2-2.5.2/);
    console.log("PASS samples, IME, history, favorites, follow-ups, citations");
    await p.route("**/api/feedback", (r) => r.fulfill({ status: 500, json: { detail: "模拟失败" } }));
    await click(".accurate");
    await p.waitForSelector(".fb-status:text('提交失败')");
    assert.doesNotMatch(await content(".feedback-bar"), /已标记/);
    await click(".error-btn");
    await p.fill("#fbComment", "保留这段内容");
    await click("#feedbackForm button");
    await p.waitForSelector("#dialogError");
    assert.equal(await p.inputValue("#fbComment"), "保留这段内容");
    await p.unroute("**/api/feedback");
    await click("#feedbackForm button");
    await p.waitForSelector(".error-btn:text('已提交纠错')");
    await click("#btnNewChat");
    await click("#library");
    await p.fill("#lookup input", "5.1.1");
    await click("#lookup button");
    await p.waitForSelector("#results .source-card");
    assert.match(await content("#results"), /日工资/);
    if (fs.existsSync(path.join(root, "data/raw/policy_pages/page_24.png"))) {
      await click("#results [data-page]");
      await p.waitForFunction(() => document.querySelector("#scanBody img")?.naturalWidth > 0);
      await click("#nextPage");
      assert.match(await content("#pageNo"), /25/);
      await click("#closeScan");
    }
    await close();
    console.log("PASS feedback recovery, search original, salary clause");
    await ask("迟到20分钟、45分钟，怎么扣款？");
    assert.match(await content(".summary"), /直接扣款合计 80\.00/);
    assert.doesNotMatch(await content(".ai-content"), /基本工资|日工资/);
    await ask("早退 3 小时怎么扣？");
    assert.match(await content(".summary"), /月基本工资/);
    await click(".summary .tool-link");
    assert.equal(await p.inputValue(".record input"), "180");
    await p.fill("[name=salary]", "4350");
    await p.fill(".record input", "179");
    assert.ok(await p.isHidden("[name=salary]"));
    await click("#calc .primary");
    await p.waitForSelector("#btnSend:not(.stop)");
    assert.match(await content(".summary"), /直接扣款合计 50\.00/);
    assert.doesNotMatch(await content(".bubble-user"), /4350/);
    await click("#btnNewChat");
    await click("[data-tool=attendance]");
    assert.ok(await p.isHidden("[name=salary]"));
    await p.fill(".record input", "20");
    for (let m of ["45", "210"]) {
      await click("#addRecord");
      await p.locator(".record input").last().fill(m);
    }
    assert.ok(await p.isVisible("[name=salary]"));
    await p.fill("[name=salary]", "4350");
    await click("#calc .primary");
    await p.waitForSelector(".feedback-bar");
    assert.match(await content(".ai-content"), /180.00/);
    for (let [w, h] of [
      [1440, 900],
      [1366, 768],
      [1151, 720],
      [1024, 768],
      [821, 633],
      [768, 1024],
      [390, 844],
      [360, 740],
      [320, 640],
      [390, 380],
    ]) {
      await size(w, h);
      await wait(100);
      await testBounds();
    }
    await size(390, 844);
    await wait(250);
    await click(".cite-pill");
    await p.waitForSelector("#rightDrawer");
    await click("#rightDrawer button");
    await click("#mobileNew");
    await click("[data-tool=annual]");
    await p.fill("[name=company]", "4");
    await p.fill("[name=social]", "2");
    await click("#calc .primary");
    await p.waitForSelector("#dialogError");
    await p.fill("[name=social]", "14");
    await click("#calc .primary");
    await p.waitForSelector(".feedback-bar");
    assert.match(await content(".ai-content"), /10 天/);
    await size(1366, 768);
    await click("#btnNewChat");
    await click("[data-tool=oa]");
    await p.waitForSelector("#oaList .item");
    await click("#oaList .item");
    assert.match(await content("#dialogBody"), /未配置/);
    await close();
    const formUrl = (id) => "https://aflow.dingtalk.com/dingtalk/mobile/homepage.htm?dd_share=false&corpid=example&processCode=" + id + "#/custom";
    const verifyProtocol = (href, expected) => {
      const target = new URL(href);
      assert.equal(target.protocol, "dingtalk:");
      assert.equal(target.host, "dingtalkclient");
      assert.equal(target.pathname, "/page/link");
      assert.equal(target.searchParams.get("pc_slide"), "true");
      assert.equal(target.searchParams.get("url"), expected);
    };
    const openApproval = async (item) => {
      await click("[data-tool=oa]");
      await p.locator("#oaList .item").nth(item).click();
    };
    await p.route("**/api/tools/approvals", (r) => r.fulfill({ json: { items: [{
      card_id: "oa_special_attendance", title: "补卡申请（新）", approval_chain: "提交", notice: "补登",
      deeplink: formUrl("attendance"),
    }, {
      card_id: "oa_annual_leave", title: "带薪年假申请单", approval_chain: "提交", notice: "提前申请",
      choices: ["0.5天", "1-3天", "3天以上"].map((days, i) => ({
        title: "请假申请" + days,
        deeplink: formUrl("test" + i),
      })),
    }] } }));
    await openApproval(0);
    await p.mouse.move(2, 2);
    await wait(200);
    const direct = p.locator("#dialogBody .primary");
    const appearance = await direct.evaluate((el) => ({
      bg: getComputedStyle(el).backgroundColor, height: el.getBoundingClientRect().height, target: el.getAttribute("target"),
    }));
    assert.notEqual(appearance.bg, "rgba(0, 0, 0, 0)");
    assert.ok(appearance.height >= 44);
    assert.notEqual(appearance.target, "_blank");
    verifyProtocol(await direct.getAttribute("href"), formUrl("attendance"));
    await close();
    await size(375, 750);
    await openApproval(1);
    assert.match(await content("#dialogBody"), /选择年假/);
    assert.match(await content("#dialogBody"), /正好请 3 天/);
    assert.equal(await p.locator(".oa-options a").count(), 3);
    verifyProtocol(await p.locator(".oa-options a").last().getAttribute("href"), formUrl("test2"));
    assert.ok(await evaluate(() => document.getElementById("dialogBody").scrollWidth <= document.getElementById("dialogBody").clientWidth));
    await close();
    await evaluate(() => {
      window.calls = [];
      window.dd = {
        env: { platform: "android" },
        openLink({ url, success }) { window.calls.push(["phone", url]); success({}); },
        openPageInSlidePanelForPC({ url, success }) { window.calls.push(["pc", url]); success({}); },
      };
    });
    await openApproval(1);
    await p.locator(".oa-options a").last().click();
    await close();
    await size(1366, 768);
    await evaluate(() => { window.dd.env.platform = "pc"; });
    await openApproval(0);
    await direct.click();
    assert.deepEqual(await evaluate(() => window.calls), [["phone", formUrl("test2")], ["pc", formUrl("attendance")]]);
    assert.ok(await p.isHidden("#oaHelp"));
    await evaluate(() => {
      window.dd.openPageInSlidePanelForPC = ({ fail }) => {
        window.dispatchEvent(new Event("blur"));
        fail({});
      };
    });
    await direct.click();
    assert.ok(await p.isHidden("#oaHelp"));
    await close();
    await evaluate(() => { window.dd.openPageInSlidePanelForPC = ({fail}) => fail({}); });
    await openApproval(0);
    await direct.click();
    await p.waitForSelector("#oaHelp a");
    verifyProtocol(await p.locator("#oaHelp a").getAttribute("href"), formUrl("attendance"));
    assert.match(await content("#oaHelp"), /补卡申请（新）/);
    assert.doesNotMatch(await content("#oaHelp"), /打开失败|未能打开/);
    await evaluate(() => { delete window.dd; delete window.calls; });
    await close();
    console.log("PASS approval button visibility, PC and mobile navigation, fallback");
    await p.unroute("**/api/tools/approvals");
    const phone = await browser.newPage({
      viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true,
      userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile DingTalk/8.0",
    });
    await phone.addInitScript(() => {
      window.dd = { openLink({ url, success }) { window.openedForm = url; success({}); } };
    });
    await phone.route("**/api/tools/approvals", (r) => r.fulfill({ json: { items: [{
      card_id: "oa_special_attendance", title: "补卡申请（新）", approval_chain: "本人提交",
      notice: "用于补登", deeplink: formUrl("touch"),
    }] } }));
    await phone.goto(url);
    await phone.tap("[data-tool=oa]");
    await phone.tap("#oaList .item");
    const touchButton = phone.locator("#dialogBody .oa-launch");
    assert.ok(await touchButton.evaluate((node) =>
      !matchMedia("(hover: hover)").matches && node.offsetHeight >= 44 &&
      getComputedStyle(node).backgroundColor !== "rgba(0, 0, 0, 0)" &&
      node.getBoundingClientRect().right <= innerWidth));
    await touchButton.tap();
    assert.equal(await phone.evaluate(() => window.openedForm), formUrl("touch"));
    assert.equal(phone.context().pages().length, 1);
    await phone.close();
    console.log("PASS no-hover phone touch to DingTalk form");
    await size(1366, 768);
    await click("[data-tool=draft]");
    for (let i = 0; i < 3; i++)
      await p.locator("#draft textarea").nth(i).fill(["12月1日", "因公外出", "出勤记录"][i]);
    await click("#draft .primary");
    assert.match(await p.inputValue("#draftText"), /因公外出/);
    const [dl] = await Promise.all([p.waitForEvent("download"), click("#exportDraft")]);
    assert.match(dl.suggestedFilename(), /docx$/);
    await close();
    console.log("PASS calculation, dimensions, mobile drawer, OA guide, Word download");
    await click("#btnNewChat");
    await ask("迟到3小时扣多少钱？");
    await ask("4350元");
    assert.match(await content(".summary"), /100\.00/);
    await click("#btnNewChat");
    await ask("漏卡4次，已补登2次，扣多少？");
    assert.match(await content(".summary"), /30\.00/);
    await click(".editFacts");
    assert.equal(await p.inputValue("[name=makeup]"), "2");
    await p.fill("[name=makeup]", "1");
    await click("#calc .primary");
    await p.waitForSelector("#btnSend:not(.stop)");
    assert.match(await content(".summary"), /60\.00/);
    await p.reload();
    await p.waitForSelector(".sample-btn");
    await click("#bookmarks");
    await click(".saved-row .item");
    assert.match(await content("#dialogBody"), /4.2-2.5.2/);
    await close();
    await click("[data-tool=draft]");
    assert.doesNotMatch(await content("#template"), /售后现场/);
    await close();
    console.log("PASS salary follow-up, punch edits, saved sources after reload");
    await ask("公司冬季和夏季上下班时间是什么？");
    assert.equal(await p.locator(".ai-content table tbody tr").count(), 2);
    assert.doesNotMatch(await content(".ai-content"), /工伤|电动车/);
    await ask("我入职公司2年，社会累计工龄11年，今年能休几天年假？另外我基本底薪4350元，这个月迟到了20分钟、45分钟和3.5小时，总共扣多少钱？");
    const last = p.locator(".turn").last();
    assert.equal(await last.locator(".cite-pill:visible").count(), 3);
    await last.locator(".cite-more").click();
    assert.ok(await last.locator(".cite-pill:visible").count() >= 8);
    await last.locator(".cite-more").click();
    assert.equal(await last.locator(".cite-pill:visible").count(), 3);
    await testBounds();
    console.log("PASS hours table and expandable verified sources");
    await switchTo("emp_resigned");
    assert.ok(await p.isDisabled("#btnSend"));
    assert.equal(await p.locator(".turn,.recent,.source-card").count(), 0);
    await switchTo("emp_aftersales");
    await click("#scope");
    await click(".topic:nth-child(2)");
    await p.waitForSelector("#serviceTools");
    await ask("型号 HX01，现场 E04 故障");
    assert.match(await content(".ai-content"), /运维专属/);
    assert.equal(await p.locator(".oa-btn,.cite-pill").count(), 0);
    await click(".response-actions [data-tool=incident]");
    assert.match(await p.inputValue("#draft textarea"), /HX01/);
    assert.match(await p.locator("#draft textarea").nth(1).inputValue(), /E04/);
    assert.equal(await p.locator("#draft textarea").nth(2).inputValue(), "");
    await p.locator("#draft textarea").nth(2).fill("已记录现场情况");
    await p.locator("#draft textarea").nth(3).fill("等待复核");
    await click("#draft .primary");
    const [download] = await Promise.all([p.waitForEvent("download"), click("#exportDraft")]);
    assert.match(download.suggestedFilename(), /售后现场故障处理摘要/);
    await close();
    await switchTo("dev_admin");
    await click("#btnAdminOps");
    await p.waitForSelector("#adminList .source-card");
    await click("#adminList [data-id]");
    await p.waitForSelector("#adminList :text('已解决')");
    await click(".tabs button:nth-child(2)");
    await p.waitForSelector("#adminList .source-card");
    assert.doesNotMatch(await content("#adminList"), /4350/);
    await click("[data-admin-tab=kb]");
    await p.waitForSelector(".kb-state");
    await p.waitForSelector(".remote-index");
    assert.match(await content("#adminList"), /尚未配置远端索引核对/);
    assert.match(await content("#adminList"), /当前账号可直达/);
    await click("[data-admin-tab=insights]");
    await p.waitForSelector(".trend");
    await p.selectOption("#opsDays", "30");
    await p.waitForSelector(".trend span:nth-child(30)");
    await size(320, 640);
    assert.ok(
      await evaluate(() =>
        ["#dialogBody", ".tabs", "#adminList"].every((s) => {
          const el = document.querySelector(s);
          return el.scrollWidth <= el.clientWidth;
        }),
      ),
    );
    await size(1366, 768);
    await close();
    await switchTo("emp_normal");
    assert.equal(await p.isVisible("#btnAdminOps"), false);
    await click("#scope");
    assert.equal(await p.isDisabled(".topic:nth-child(2)"), true);
    await close();
    console.log("PASS rejected login, roles, topics, admin, audit");
    await p.route("**/api/chat/stream", async (r) => {
      await wait(400);
      await r.continue().catch(() => {});
    });
    await p.fill("#chatInput", "工作日加班5小时");
    await click("#btnSend");
    await click("#btnSend.stop");
    await p.waitForSelector(".retry");
    await p.unroute("**/api/chat/stream");
    await click(".retry");
    await p.waitForSelector(".feedback-bar");
    assert.match(await content(".ai-content"), /125.00/);
    await click("#btnNewChat");
    await p.route("**/api/chat/stream", (r) =>
      r.fulfill({ contentType: "text/event-stream", body: 'event: delta\ndata: {"text":"partial"}\n\n' }),
    );
    await ask("测试中断");
    await p.waitForSelector(".failure");
    assert.equal(await content(".ai-content"), "partial");
    await p.unroute("**/api/chat/stream");
    await click("#profile");
    await click("#btnSimulateOffboard");
    await p.waitForSelector("#globalAlertBar");
    assert.ok(await p.isDisabled("#chatInput"));
    await click("#profile");
    await click("#btnSimulateOffboard");
    await p.waitForSelector(".sample-btn");
    assert.ok(await p.isEnabled("#btnSend"));
    console.log("PASS interruption, stop, retry and revocation");
    let sdkPath = "/vendor/dingtalk.open.js";
    const sdkRequests = [];
    await p.route("**/api/auth/client", (r) =>
      r.fulfill({ json: { mode: "dingtalk", corpId: "corp", clientId: "app", sdkPath } }),
    );
    await p.route("**/dingtalk.open.js", (r) => {
      sdkRequests.push(r.request().url());
      return r.fulfill({
        contentType: "application/javascript",
        body: `window.dd = {
        requestAuthCode({ corpId, clientId, success, fail, complete }) {
          if (corpId === "corp" && clientId === "app") success({ code: "test-auth-code" });
          else fail();
          complete();
        },
      };`,
      });
    });
    let auth;
    await p.route("**/api/auth/login", (r) => {
      auth = r.request().postDataJSON();
      return r.continue({ postData: JSON.stringify({ mock_user_id: "emp_normal" }) });
    });
    await p.reload();
    await p.waitForSelector(".sample-btn");
    assert.deepEqual(auth, { auth_code: "test-auth-code" });
    await click("#profile");
    assert.equal(await p.locator("#mockUserSelect").count(), 0);
    assert.deepEqual(sdkRequests, [url + sdkPath]);
    sdkPath = undefined;
    await p.reload();
    await p.waitForSelector(".sample-btn");
    assert.equal(sdkRequests[1], "https://g.alicdn.com/dingding/dingtalk-jsapi/3.0.43/dingtalk.open.js");
    console.log("PASS simulated DingTalk client with local SDK or CDN");
    assert.deepEqual(errors, []);
  } finally {
    server.kill();
    await browser?.close();
    fs.rmSync(path.join(temp, "gateway.db"), { force: true });
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
