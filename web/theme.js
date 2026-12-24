import { el, showDialog, closeDialog } from "./panels.js";

// Times are minutes since midnight in China. The six parts of the WebP share one viewpoint.
const scenes = [
  { id: "dawn",  start: 300,  pos: 0.13,  sky: "#fff4eb", page: "#fbf8f4", name: "江城晨曦", greeting: "早上好" },
  { id: "day",   start: 480,  pos: 20,    sky: "#ffffff", page: "#f5f9fd", name: "晴空江城", greeting: "上午好" },
  { id: "noon",  start: 690,  pos: 39.95, sky: "#e8f7ff", page: "#f3f9fd", name: "正午清风", greeting: "中午好" },
  { id: "sunny", start: 840,  pos: 59.96, sky: "#f7f9fb", page: "#fbf9f4", name: "午后暖阳", greeting: "下午好" },
  { id: "dusk",  start: 1020, pos: 79.93, sky: "#f5e7ef", page: "#fcf5f1", name: "江城落日", greeting: "傍晚好" },
  { id: "night", start: 1140, pos: 99.87, sky: "#0c2549", page: "#0d1a2e", name: "月映江城", greeting: "晚上好" },
];
const modes = { auto: "随时间变化", system: "跟随系统", light: "浅色", dark: "深色" };
const storageKey = "hxl.appearance.v1";
const systemDark = matchMedia("(prefers-color-scheme: dark)");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const root = document.documentElement;
const button = el("appearance");
const sun = "M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M19 5l-1.4 1.4M6.4 17.6L5 19M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0";
const moon = "M20.8 13.5A9 9 0 1 1 10.5 3.2a7 7 0 0 0 10.3 10.3ZM18 2v5m-2.5-2.5h5";
let mode = "auto";
let timer;
try {
  const saved = localStorage.getItem(storageKey);
  if (Object.keys(modes).includes(saved) || scenes.some(s => s.id === saved)) mode = saved;
} catch { /* Some embedded browsers disable local storage. */ }

function currentScene(minutes) {
  return scenes.reduce((active, s) => minutes >= s.start ? s : active, scenes[5]);
}

function landscape(minutes, current) {
  if (mode === "system") return { base: systemDark.matches ? scenes[5] : scenes[1] };
  if (mode === "light") return { base: scenes[1] };
  if (mode === "dark") return { base: scenes[5] };
  if (mode !== "auto") return { base: scenes.find(s => s.id === mode) };
  // Fade across each boundary. Switch foreground and surface together for contrast.
  if (!reducedMotion.matches) {
    const i = scenes.findIndex(s => Math.abs(minutes - s.start) < 15);
    if (i >= 0) {
      const t = (minutes - scenes[i].start + 15) / 30;
      return { base: scenes[(i + scenes.length - 1) % scenes.length], next: scenes[i], mix: t * t * (3 - 2 * t) };
    }
  }
  return { base: current };
}

function refresh(tick = false) {
  clearTimeout(timer);
  if (document.hidden) return;
  const now = Date.now();
  const minutes = (Math.floor(now / 60000) + 8 * 60) % 1440;
  const current = currentScene(minutes);
  const { base, next, mix = 0 } = landscape(minutes, current);
  const active = next && mix >= 0.5 ? next : base;
  // Only animate clock ticks. Resume, manual changes and sprite swaps must be immediate.
  root.toggleAttribute("data-fading", tick === true && !!next);
  for (const key of ["sky", "page"]) {
    const blendDaylight = next && next.id !== "night" && base.id !== "night" &&
      CSS.supports("color", "color-mix(in srgb, white, black)");
    root.style.setProperty("--" + key, blendDaylight
      ? `color-mix(in srgb, ${base[key]}, ${next[key]} ${mix * 100}%)` : active[key]);
  }
  if (root.dataset.scene !== active.id) {
    root.dataset.scene = active.id;
    el("skyIcon").setAttribute("d", active.id === "night" ? moon : sun);
  }
  root.style.setProperty("--scene-a", base.pos + "%");
  root.style.setProperty("--scene-b", (next || base).pos + "%");
  root.style.setProperty("--blend", mix.toFixed(4));
  if (el("salutation").textContent !== current.greeting) el("salutation").textContent = current.greeting;
  const label = modes[mode] || active.name;
  el("appearanceLabel").textContent = label;
  button.title = "外观设置 · " + (modes[mode] ? label + " · " : "") + active.name;
  button.setAttribute("aria-label", "外观设置，当前" + label);
  button.hidden = false;
  timer = setTimeout(() => refresh(true), 60000 - (now % 60000));
}

button.onclick = () => {
  const choice = (id, name, image = "") =>
    `<button type="button" data-mode="${id}" aria-pressed="${mode === id}">${image}${name}</button>`;
  const body = showDialog("外观设置", `
    <div class="appearance-options">${Object.entries(modes).map(([id, name]) => choice(id, name)).join("")}</div>
    <p class="appearance-hint">自动模式按北京时间渐变，浅色和深色分别使用晴天和月夜。设置仅保存在本机。</p>
    <h3>固定风景</h3>
    <div class="scene-options">${scenes.map(s => choice(s.id, s.name,
      `<span aria-hidden="true" style="background-position: right ${s.pos}%"></span>`)).join("")}</div>`);
  body.querySelectorAll("[data-mode]").forEach(option => {
    option.onclick = () => {
      mode = option.dataset.mode;
      try { localStorage.setItem(storageKey, mode); } catch { /* Session only. */ }
      refresh();
      closeDialog();
    };
  });
};
document.addEventListener("visibilitychange", refresh);
window.addEventListener("pageshow", refresh);
window.addEventListener("pagehide", () => clearTimeout(timer));
systemDark.onchange = reducedMotion.onchange = refresh;
refresh();
