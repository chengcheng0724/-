// A session owns all in-flight requests. Expired and switched identities must never mix.
export const session = { mode: "", mockUsers: [], user: null, topics: [], config: null, engine: "", mockId: "emp_normal" };
let token = "",
  expiry = 0,
  generation = 0,
  renewal;
let clientInfo,
  sdk,
  controller = new AbortController();
const stale = () => new DOMException("会话已切换", "AbortError");

export function resetSession() {
  generation++;
  controller.abort();
  controller = new AbortController();
  token = "";
  expiry = 0;
  renewal = null;
  Object.assign(session, { user: null, topics: [], config: null, engine: "" });
  window.dispatchEvent(new Event("sessionreset"));
}

function loadSDK() {
  if (window.dd?.requestAuthCode) return Promise.resolve();
  if (!sdk)
    sdk = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src =
        clientInfo.sdkPath || "https://g.alicdn.com/dingding/dingtalk-jsapi/3.0.43/dingtalk.open.js";
      script.onerror = () => {
        sdk = null;
        script.remove();
        reject(new Error("钉钉组件加载失败，请检查网络后重试。"));
      };
      script.onload = () => (window.dd?.requestAuthCode ? resolve() : script.onerror());
      document.head.append(script);
    });
  return sdk;
}

async function dingCode() {
  const { corpId, clientId } = clientInfo;
  if (!corpId || !clientId) throw new Error("请联系管理员配置钉钉企业和应用信息。");
  await loadSDK();
  return new Promise((resolve, reject) => {
    const fail = () => reject(new Error("钉钉授权失败，请从企业工作台重新打开。"));
    const timer = setTimeout(fail, 15000);
    window.dd.requestAuthCode({
      corpId,
      clientId,
      success: (res) => (res.code ? resolve(res.code) : fail()),
      fail,
      complete: () => clearTimeout(timer),
    });
  });
}

async function request(path, { method = "GET", data, rawBody, signal, stream, auth = true } = {}) {
  const id = generation;
  const headers = {};
  if (auth) headers.Authorization = "Bearer " + token;
  if (rawBody !== undefined) headers["Content-Type"] = "application/octet-stream";
  else if (data) headers["Content-Type"] = "application/json";
  let resp;
  try {
    resp = await fetch("/api/" + path, {
      method,
      headers,
      body: rawBody !== undefined ? rawBody : data !== undefined ? JSON.stringify(data) : undefined,
      signal: signal || controller.signal,
      cache: "no-store",
    });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new Error("网络连接失败，请稍后重试。");
  }
  if (id !== generation) throw stale();
  if (stream && resp.ok) return resp;
  const payload = await resp.json().catch(() => null);
  if (id !== generation) throw stale();
  if (resp.status === 401 || resp.status === 403) {
    const error = new Error(payload?.detail || "登录已失效，请重新登录。");
    if (auth) invalidate(error);
    throw error;
  }
  if (!resp.ok || !payload)
    throw new Error(typeof payload?.detail === "string" ? payload.detail : "请求失败，请稍后重试。");
  return payload;
}

function invalidate(error) {
  resetSession();
  window.dispatchEvent(new CustomEvent("sessionerror", { detail: error.message }));
}

async function authenticate(id) {
  const data = session.mode === "mock" ? { mock_user_id: session.mockId } : { auth_code: await dingCode() };
  if (id !== generation) throw stale();
  const result = await request("auth/login", { auth: false, method: "POST", data });
  if (id !== generation) throw stale();
  if (
    session.user &&
    (result.user.user_id !== session.user.user_id ||
      result.user.is_admin !== session.user.is_admin ||
      String(result.user.authorized_topics) !== String(session.user.authorized_topics))
  ) {
    throw new Error("账号或权限有变化，请重新登录。");
  }
  token = result.access_token;
  expiry = Date.now() + (result.ttl_seconds - 10) * 1000;
  return result.user;
}

export async function login(mockId = session.mockId) {
  session.mockId = mockId;
  resetSession();
  const id = generation;
  try {
    clientInfo = await request("auth/client", { auth: false });
    session.mode = clientInfo.mode;
    if (session.mode === "mock")
      session.mockUsers = (await request("auth/mock-users", { auth: false })).users;
    const user = await authenticate(id);
    const [result, config] = await Promise.all([request("topics"), request("config/public").catch(() => null)]);
    if (id !== generation) return;
    Object.assign(session, { user, topics: result.topics, config });
    window.dispatchEvent(new Event("sessionready"));
  } catch (e) {
    if (id === generation) invalidate(e);
  }
}

export async function refreshPublicConfig() {
  if (!session.user) return;
  const [result, config] = await Promise.all([api("topics"), api("config/public")]);
  session.topics = result.topics;
  session.config = config;
  window.dispatchEvent(new Event("configupdated"));
}

export async function api(path, options) {
  const id = generation;
  if (!session.user) throw stale();
  if (Date.now() >= expiry) {
    renewal ||= authenticate(id)
      .catch((error) => {
        if (id === generation) invalidate(error);
        throw error;
      })
      .finally(() => {
        if (id === generation) renewal = null;
      });
    await renewal;
  }
  if (id !== generation) throw stale();
  return request(path, options);
}

export async function toggleActive() {
  const id = generation;
  const user = session.mockUsers.find((u) => u.user_id === session.mockId);
  if (!user || session.mode !== "mock") return;
  await request("auth/mock/set-active", {
    auth: false,
    method: "POST",
    data: { user_id: user.user_id, is_active: !user.is_active },
  });
  if (id === generation) await login();
}

export async function readAnswer(data, signal, onFrame) {
  const response = await api("chat/stream", { method: "POST", data, stream: true, signal });
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = done ? "" : frames.pop();
      for (const frame of frames) {
        const event = /^event:\s*(\w+)/m.exec(frame)?.[1];
        const raw = frame
          .split(/\r?\n/)
          .filter((s) => s.startsWith("data:"))
          .map((s) => s.slice(5))
          .join("\n");
        if (!event || !raw) continue;
        const payload = JSON.parse(raw);
        if (event === "error") throw new Error(payload.message || "生成失败，请重试。");
        onFrame(event, payload);
        if (event === "done") return;
      }
      if (done) throw new Error("回答中途断开，请重试。");
    }
  } finally {
    reader.releaseLock();
  }
}
