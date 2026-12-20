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
let selectedId = null;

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
    cards.set(id, card);
    devices.append(card);
  }

  const online = status.connection_ok;
  const state = card.querySelector(".state");
  state.textContent = online ? (status.is_on ? "On" : "Off") : "Offline";
  state.dataset.state = online ? (status.is_on ? "on" : "off") : "offline";
  card.querySelector(".plug-name").textContent = status.name;
  card.querySelector(".plug-power").textContent = reading(online ? status.power_watts : null, "W");
  card.querySelector(".plug-voltage").textContent = reading(online ? status.voltage : null, "V");
  card.querySelector(".plug-current").textContent = reading(online ? status.current : null, "A", 3);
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
}

async function openDetails(id) {
  selectedId = id;
  updateDetails(statuses.get(id));
  details.showModal();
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

function applyStatus(status) {
  statuses.set(status.plug_id, status);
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
    card.remove();
    if (selectedId === id) details.close();
  }
  for (const status of list) applyStatus(status);
  updateSummary();
  byId("connection-status").textContent = "Service connected";
}

async function refresh() {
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

details.addEventListener("close", () => { selectedId = null; });
refreshButton.addEventListener("click", refresh);
reloadButton.addEventListener("click", reloadConfiguration);
refresh();
