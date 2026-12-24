import { drawPower, forgetPower, rememberPower } from "./charts.js";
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
    throw new Error(message);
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
  const timestamp = new Date(status.last_update);
  const metrics = [
    ["Connection", status.connection_ok ? "Connected" : "Offline"],
    ["Power", reading(status.connection_ok ? status.power_watts : null, "W")],
    ["Voltage", reading(status.connection_ok ? status.voltage : null, "V")],
    ["Current", reading(status.connection_ok ? status.current : null, "A", 3)],
    ["Total energy", reading(status.connection_ok ? status.total_energy : null, "kWh", 3)],
    ["Last update", Number.isNaN(timestamp.getTime()) ? "—" : timestamp.toLocaleString()],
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
  drawPower(byId("detail-chart"), status.plug_id, true);
}

async function openDetails(id) {
  selectedId = id;
  byId("energy-history").hidden = true;
  details.showModal();
  updateDetails(statuses.get(id));
  loadEnergyHistory(id);
  electricity.open(id);
  try {
    const status = await requestJSON(`/api/plugs/${encodeURIComponent(id)}/status`);
    if (selectedId === id) applyStatus(status);
  } catch (error) {
    if (selectedId === id) {
      details.close();
      showFeedback(error.message, true);
    }
  }
}

async function loadEnergyHistory(id) {
  const endpoint = `/api/plugs/${encodeURIComponent(id)}/energy`;
  try {
    const history = await requestJSON(endpoint);
    if (selectedId !== id) return;
    byId("energy-history").hidden = false;
    byId("energy-download").href = `${endpoint}.csv`;
    byId("energy-summary").textContent = history.sample_count
      ? `Estimated ${reading(history.estimated_kwh, "kWh", 4)} · Average ${reading(history.average_watts, "W")} · Peak ${reading(history.peak_watts, "W")}`
      : "No power samples recorded yet.";
  } catch {
    if (selectedId === id) byId("energy-history").hidden = true;
  }
}

function applyStatus(status) {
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

async function reloadConfiguration() {
  reloadButton.disabled = true;
  try {
    await requestJSON("/api/config/reload", { method: "POST" });
    await loadDevices();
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
    if (data?.event === "configuration_changed") refresh();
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
  electricity.close();
});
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
