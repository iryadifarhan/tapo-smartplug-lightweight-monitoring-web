import { drawPower, forgetPower, rememberPower, powerSummary, recolorCharts } from "./charts.js";
import { setupElectricity } from "./electricity.js";

const byId = (id) => document.getElementById(id);
const devices = byId("devices");
const empty = byId("empty");
const feedback = byId("feedback");
const details = byId("plug-details");
const cardTemplate = byId("plug-card");
const refreshButton = byId("refresh");
const reloadButton = byId("reload-config");

const statuses = new Map();
const cards = new Map();
const pendingCommands = new Map();
let selectedId = null;
let detailSession = 0;
let statusRevision = 0;
let detailTimer = null;
let detailTrigger = null;
const lastSeen = new Map();
const tabs = [...document.querySelectorAll('.detail-tabs [role="tab"]')];
function activateTab(tab) {
  for (const item of tabs) {
    const selected = item === tab;
    item.setAttribute("aria-selected", String(selected));
    item.tabIndex = selected ? 0 : -1;
    byId(item.getAttribute("aria-controls")).hidden = !selected;
  }
  document.querySelector(".detail-scroll").scrollTop = 0;
  if (selectedId) { if (tab.id === "tab-consumption") electricity.enter(); else electricity.leave(); }
  if (tab.id === "tab-live" && selectedId) drawPower(byId("detail-chart"), selectedId, true);
}
for (const tab of tabs) tab.addEventListener("click", () => activateTab(tab));
byId("tab-live").parentElement.addEventListener("keydown", (event) => {
  const index = tabs.indexOf(document.activeElement);
  if (index < 0) return;
  let next;
  if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
  else if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
  else if (event.key === "Home") next = 0;
  else if (event.key === "End") next = tabs.length - 1;
  else return;
  event.preventDefault();
  for (const tab of tabs) tab.tabIndex = -1;
  tabs[next].tabIndex = 0;
  tabs[next].focus();
});
byId("tab-live").parentElement.addEventListener("focusout", (event) => {
  if (!event.currentTarget.contains(event.relatedTarget)) {
    for (const tab of tabs) tab.tabIndex = tab.getAttribute("aria-selected") === "true" ? 0 : -1;
  }
});
let socket = null;
let reconnectTimer = null;
let fallbackTimer = null;
let reconnectDelay = 1000;
let leaving = false;

async function requestJSON(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const message = typeof data?.detail === "string" ? data.detail : `Request failed (${response.status}).`;
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return data;
}

function showFeedback(message = "", error = false) {
  feedback.hidden = !message;
  feedback.textContent = message;
  feedback.dataset.error = String(error);
}

function reading(value, unit, maximumFractionDigits = 1) {
  return Number.isFinite(value)
    ? `${value.toLocaleString(undefined, { maximumFractionDigits })} ${unit}`
    : "—";
}

function updateCard(status) {
  const id = status.plug_id;
  let card = cards.get(id);
  if (!card) {
    card = cardTemplate.content.firstElementChild.cloneNode(true);
    card.dataset.plugId = id;
    card.querySelector("button.details").addEventListener("click", () => openDetails(id));
    card.querySelector("button.control").addEventListener("click", () => controlPlug(id));
    cards.set(id, card);
    devices.append(card);
  }

  const online = status.connection_ok;
  const pending = pendingCommands.get(id);
  const state = card.querySelector(".state");
  state.textContent = pending ? `Turning ${pending}…` : online ? (status.is_on ? "On" : "Off") : "Offline";
  state.dataset.state = pending || (online ? (status.is_on ? "on" : "off") : "offline");
  const control = card.querySelector("button.control");
  control.disabled = !online || Boolean(pending);
  control.textContent = status.is_on ? "Turn off" : "Turn on";
  card.setAttribute("aria-busy", String(Boolean(pending)));
  card.querySelector(".plug-name").textContent = status.name;
  card.querySelector(".plug-power").textContent = reading(online ? status.power_watts : null, "W");
  card.querySelector(".plug-voltage").textContent = reading(online ? status.voltage : null, "V");
  card.querySelector(".plug-current").textContent = reading(online ? status.current : null, "A", 3);
  drawPower(card.querySelector("canvas"), id);
}

function updateSummary() {
  const online = [...statuses.values()].filter((status) => status.connection_ok);
  byId("connected").textContent = `${online.length} / ${statuses.size}`;
  byId("active").textContent = online.filter((status) => status.is_on).length;
  byId("power-total").textContent = reading(online.reduce((total, plug) => total + plug.power_watts, 0), "W");
  empty.textContent = "No devices configured. Add plugs in settings.yaml, then reload configuration.";
  empty.hidden = statuses.size > 0;
}

function updateDetails(status) {
  if (!status) return;
  const timestamp = status.connection_ok ? Date.parse(status.last_update) : lastSeen.get(status.plug_id);
  const valid = Number.isFinite(timestamp);
  const stale = status.connection_ok && (!valid || Date.now() - timestamp > 25000);
  const freshness = valid ? `${stale || !status.connection_ok ? "Last reported" : "Updated"} ${new Date(timestamp).toLocaleString()}${stale ? " · Status stale" : ""}` : "Waiting for readings";
  const metrics = [
    ["Connection", status.connection_ok ? (stale ? "Connected · Status stale" : "Connected") : "Offline"],
    ["Relay", status.connection_ok ? `${status.is_on ? "On" : "Off"}${stale ? " · Last known" : ""}` : "Unknown"],
    ["Power", reading(status.connection_ok && status.power_available !== false ? status.power_watts : null, "W")],
    ["Voltage", reading(status.connection_ok ? status.voltage : null, "V")],
    ["Current", reading(status.connection_ok ? status.current : null, "A", 3)],
    ["Reading freshness", freshness],
  ];
  byId("detail-title").textContent = status.name;
  byId("detail-readings").replaceChildren(...metrics.map(([label, value]) => {
    const row = document.createElement("div");
    const title = document.createElement("dt");
    const detail = document.createElement("dd");
    title.textContent = label;
    detail.textContent = value;
    row.append(title, detail);
    return row;
  }));
  const age = Date.parse(status.last_update) - Date.parse(status.relay_on_since);
  const duration = !status.connection_ok || stale ? "Duration unavailable" : !status.is_on ? "Relay off" : Number.isFinite(age) && age >= 0 ? `${Math.floor(age / 3600000)} h ${Math.floor(age / 60000) % 60} min ${Math.floor(age / 1000) % 60} s` : "Duration unavailable";
  const deviceValues = [["Configured address", status.configured_address || "Unavailable"], ["Reported IP", status.reported_ip || "Not reported"], ["Wi-Fi network", status.wifi_ssid || "Not reported"], ["Relay on for", duration]];
  byId("device-readings").replaceChildren(...deviceValues.map(([label, value], index) => {
    const row = document.createElement("div"), dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = label; dd.textContent = `${value}${(index === 1 || index === 2) && value !== "Not reported" && (!status.connection_ok || stale) ? " · Last reported" : ""}`;
    row.append(dt, dd); return row;
  }));
  byId("chart-summary").textContent = `${powerSummary(status.plug_id)}${!status.connection_ok || stale ? " Previous readings shown." : ""}`;
  if (!byId("panel-live").hidden) drawPower(byId("detail-chart"), status.plug_id, true);
}

async function refreshDetail() {
  const id = selectedId, session = detailSession, revision = statusRevision;
  if (!id) return;
  try {
    const status = await requestJSON(`/api/plugs/${encodeURIComponent(id)}/status`);
    if (session === detailSession && selectedId === id && revision === statusRevision) applyStatus(status);
    if (session === detailSession) byId("detail-error").hidden = true;
  } catch (error) {
    if (session === detailSession && error.status === 404) details.close();
    else if (session === detailSession) byId("detail-error").hidden = false;
  }
}

async function openDetails(id) {
  detailTrigger = document.activeElement;
  detailSession++;
  selectedId = id;
  electricity.open(id);
  activateTab(byId("tab-live"));
  byId("detail-error").hidden = true;
  details.showModal();
  byId("tab-live").focus();
  updateDetails(statuses.get(id));
  detailTimer = setInterval(() => updateDetails(statuses.get(selectedId)), 5000);
  refreshDetail();
  probeExport();
}


let exportUrl = null;
let exportRevision = 0;
async function probeExport() {
  const id = selectedId, session = detailSession, revision = ++exportRevision;
  exportUrl = null;
  byId("energy-download").setAttribute("aria-disabled", "true");
  byId("retry-export").hidden = true;
  byId("export-status").textContent = "Checking export…";
  try {
    const history = await requestJSON(`/api/plugs/${encodeURIComponent(id)}/energy?hours=24`);
    if (session !== detailSession || id !== selectedId || revision !== exportRevision) return;
    exportUrl = `/api/plugs/${encodeURIComponent(id)}/energy.csv?hours=24`;
    byId("energy-download").setAttribute("aria-disabled", "false");
    byId("export-status").textContent = history.sample_count ? "" : "No power samples in the last 24 hours.";
  } catch (error) {
    if (session !== detailSession || id !== selectedId || revision !== exportRevision) return;
    const disabled = error.status === 404 && error.message === "Energy history is disabled";
    byId("export-status").textContent = disabled ? "Recording is off." : "Export unavailable.";
    byId("retry-export").hidden = disabled;
  }
}
byId("energy-download").addEventListener("click", () => { if (exportUrl && selectedId) window.location.assign(exportUrl); });
byId("retry-export").addEventListener("click", probeExport);

function applyStatus(status) {
  statusRevision++;
  if (status.connection_ok && Number.isFinite(Date.parse(status.last_update))) lastSeen.set(status.plug_id, Date.parse(status.last_update));
  statuses.set(status.plug_id, status);
  rememberPower(status);
  updateCard(status);
  if (selectedId === status.plug_id) updateDetails(status);
  updateSummary();
}

async function loadDevices() {
  const list = await requestJSON("/api/plugs");
  const ids = new Set(list.map((status) => status.plug_id));
  for (const [id, card] of cards) {
    if (ids.has(id)) continue;
    cards.delete(id);
    statuses.delete(id);
    lastSeen.delete(id);
    forgetPower(card.querySelector("canvas"), id);
    card.remove();
    if (selectedId === id) details.close();
  }
  for (const status of list) applyStatus(status);
  updateSummary();
  if (socket?.readyState !== WebSocket.OPEN) byId("connection-status").textContent = "Polling";
}

async function refresh() {
  if (refreshButton.disabled) return;
  refreshButton.disabled = true;
  try {
    await loadDevices();
    showFeedback();
  } catch (error) {
    byId("connection-status").textContent = "Service unavailable";
    if (statuses.size === 0) empty.textContent = "Devices could not be loaded.";
    showFeedback(error.message, true);
  } finally {
    refreshButton.disabled = false;
  }
}

function resetConfigurationCache() {
  for (const [id, card] of cards) {
    forgetPower(card.querySelector("canvas"), id);
    card.remove();
  }
  cards.clear(); statuses.clear(); lastSeen.clear();
  if (details.open) details.close();
}

async function reloadConfiguration() {
  reloadButton.disabled = true;
  try {
    await requestJSON("/api/config/reload", { method: "POST" });
    resetConfigurationCache();
    await loadDevices();
    if (selectedId) probeExport();
    showFeedback("Configuration reloaded.");
  } catch (error) {
    showFeedback(error.message, true);
  } finally {
    reloadButton.disabled = false;
  }
}

async function controlPlug(id) {
  let status = statuses.get(id);
  if (!status?.connection_ok || pendingCommands.has(id)) return;
  const action = status.is_on ? "off" : "on";
  if (action === "off") {
    const dialog = byId("confirm-off");
    if (dialog.open) return;
    byId("confirm-off-message").textContent = `Turn off ${status.name}?`;
    dialog.returnValue = "cancel";
    const confirmed = await new Promise((resolve) => {
      dialog.addEventListener("close", () => resolve(dialog.returnValue === "confirm"), { once: true });
      dialog.showModal();
    });
    status = statuses.get(id);
    if (!confirmed || !status?.connection_ok || !status.is_on || pendingCommands.has(id)) return;
  }
  pendingCommands.set(id, action);
  updateCard(status);
  showFeedback();
  try {
    const result = await requestJSON(`/api/plugs/${encodeURIComponent(id)}/control`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    const current = statuses.get(id);
    if (current) applyStatus({ ...current, is_on: result.is_on });
    showFeedback(`${status.name} turned ${action}.`);
  } catch (error) {
    showFeedback(error.message, true);
  } finally {
    pendingCommands.delete(id);
    if (statuses.has(id)) updateCard(statuses.get(id));
  }
}

async function loadLogs() {
  const button = byId("refresh-logs");
  const note = byId("log-feedback");
  button.disabled = true;
  note.textContent = "Loading activity…";
  try {
    const log = await requestJSON("/api/logs");
    byId("log-entries").replaceChildren(...log.map((entry) => {
      const row = document.createElement("li");
      const time = document.createElement("time");
      const level = document.createElement("strong");
      time.dateTime = entry.timestamp;
      time.textContent = new Date(entry.timestamp).toLocaleString();
      level.textContent = entry.level;
      row.append(time, level, ` ${entry.message}`);
      return row;
    }));
    note.textContent = log.length ? "" : "No activity recorded.";
  } catch (error) {
    note.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function connectUpdates() {
  const url = new URL("/ws/updates", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const connection = new WebSocket(url);
  socket = connection;

  connection.addEventListener("open", () => {
    reconnectDelay = 1000;
    clearInterval(fallbackTimer);
    fallbackTimer = null;
    byId("connection-status").textContent = "Live updates";
    refresh();
  });
  connection.addEventListener("message", (event) => {
    let data;
    try {
      data = JSON.parse(event.data);
    } catch {
      return;
    }
    if (data?.event === "configuration_changed") { resetConfigurationCache(); refresh(); }
    else if (typeof data?.plug_id === "string") applyStatus(data);
  });
  connection.addEventListener("close", () => {
    if (leaving || socket !== connection) return;
    byId("connection-status").textContent = "Reconnecting";
    if (fallbackTimer === null) {
      refresh();
      fallbackTimer = setInterval(refresh, 10000);
    }
    reconnectTimer = setTimeout(connectUpdates, reconnectDelay);
    reconnectDelay = Math.min(30000, reconnectDelay * 2);
  });
}

const electricity = setupElectricity(requestJSON);
details.addEventListener("close", () => {
  selectedId = null;
  detailSession++;
  exportUrl = null;
  exportRevision++;
  clearInterval(detailTimer);
  detailTimer = null;
  electricity.close();
  (detailTrigger?.isConnected ? detailTrigger : byId("devices-title")).focus();
});
byId("retry-status").addEventListener("click", refreshDetail);
document.addEventListener("visibilitychange", () => { if (!document.hidden && selectedId) updateDetails(statuses.get(selectedId)); });
refreshButton.addEventListener("click", refresh);
reloadButton.addEventListener("click", reloadConfiguration);
byId("open-logs").addEventListener("click", () => {
  byId("log-dialog").showModal();
  loadLogs();
});
byId("refresh-logs").addEventListener("click", loadLogs);
window.addEventListener("pagehide", () => {
  leaving = true;
  clearTimeout(reconnectTimer);
  clearInterval(fallbackTimer);
  fallbackTimer = null;
  socket?.close();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    leaving = false;
    connectUpdates();
  }
});
refresh();
connectUpdates();

const themeToggle = byId("theme-toggle");
const systemTheme = matchMedia("(prefers-color-scheme: dark)");
let explicitTheme = false;
try { explicitTheme = ["light", "dark"].includes(localStorage.getItem("smart-plug-theme")); } catch {}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  themeToggle.checked = theme === "dark";
  byId("theme-label").textContent = theme === "dark" ? "Dark" : "Light";
  recolorCharts();
}
themeToggle.addEventListener("change", () => {
  const theme = themeToggle.checked ? "dark" : "light";
  explicitTheme = true;
  try { localStorage.setItem("smart-plug-theme", theme); } catch {}
  applyTheme(theme);
});
systemTheme.addEventListener("change", (event) => { if (!explicitTheme) applyTheme(event.matches ? "dark" : "light"); });
applyTheme(document.documentElement.dataset.theme);
