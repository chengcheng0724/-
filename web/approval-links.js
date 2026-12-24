// An OA form needs DingTalk's signed-in webview. A regular browser loses the
// client context and can redirect to the public DingTalk landing page.
export function approvalTarget(raw, title) {
  if (!raw || /[\u0000-\u0020\\]/.test(raw)) return null;
  let url;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.username || url.password || !["https:", "dingtalk:"].includes(url.protocol)) return null;
  const form = url.origin === "https://aflow.dingtalk.com" || url.origin === "https://oa.dingtalk.com";
  // Encode the whole URL exactly once, including the form's #/custom route.
  const href = form ? "dingtalk://dingtalkclient/page/link?pc_slide=true&url=" + encodeURIComponent(raw) : raw;
  return { title, raw, href, form };
}

function nativeMethod(dd) {
  const platform = (dd?.env?.platform || "").toLowerCase();
  const ua = navigator.userAgent;
  const pc = /^(pc|windows|mac|win32|macos)$/.test(platform);
  const mobile = /android|ios|iphone|ipad|harmony/.test(platform);
  if (!mobile && !pc && !/DingTalk/i.test(ua)) return null;
  if (mobile || (!pc && /Android|iPhone|iPad|HarmonyOS/i.test(ua))) return dd?.openLink;
  return dd?.openPageInSlidePanelForPC;
}

export function bindApprovalLinks(container, targets) {
  const help = container.querySelector("#oaHelp");
  let attempt = 0;
  container.querySelectorAll("[data-oa-link]").forEach((anchor, index) => {
    const target = targets[index];
    if (!target.form) return;
    anchor.onclick = (event) => {
      const current = ++attempt;
      help.hidden = true;
      const showHelp = (offerProtocol) => {
        if (current !== attempt || !help.isConnected) return;
        const retry = help.querySelector("a");
        retry.href = target.href;
        retry.hidden = !offerProtocol;
        help.querySelector("span").textContent =
          (offerProtocol ? "如果没有跳转，可以尝试下方入口。" : "如果没有跳转，请允许浏览器打开钉钉。") +
          "也可以在钉钉工作台的「OA 审批」中搜索「" + target.title + "」。";
        help.hidden = false;
      };
      const method = nativeMethod(window.dd);
      if (typeof method !== "function") {
        // Let this user gesture invoke the registered client protocol directly.
        showHelp(false);
        return;
      }
      event.preventDefault();
      // DingTalk can switch tabs without sending a success callback. Never
      // infer failure from silence or automatically launch a second form.
      const timeout = setTimeout(() => finish(!document.hidden && document.hasFocus()), 4000);
      let settled = false;
      function finish(offerHelp) {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);
        document.removeEventListener("visibilitychange", onVisibility);
        window.removeEventListener("blur", success);
        if (offerHelp) showHelp(true);
      }
      const success = () => finish(false);
      const fail = () => finish(true);
      const onVisibility = () => { if (document.hidden) success(); };
      document.addEventListener("visibilitychange", onVisibility);
      window.addEventListener("blur", success);
      try {
        const result = method.call(window.dd, {
          title: target.title, url: target.raw, success, fail,
        });
        result?.then?.(success, fail);
      } catch {
        fail();
      }
    };
  });
}
