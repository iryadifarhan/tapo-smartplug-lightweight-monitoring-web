const tariffPath = "/api/electricity/tariff";
const tariffFormat = new Intl.NumberFormat("id-ID", {
  style: "currency", currency: "IDR", minimumFractionDigits: 0, maximumFractionDigits: 2,
});
const costFormat = new Intl.NumberFormat("id-ID", {
  style: "currency", currency: "IDR", minimumFractionDigits: 0, maximumFractionDigits: 0,
});
const energyFormat = new Intl.NumberFormat("id-ID", { maximumFractionDigits: 4 });
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const unavailable = "—";

function formatTariff(tariff) {
  return `${tariffFormat.format(Number(tariff))}/kWh`;
}

function formatDuration(seconds) {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const wholeSeconds = Math.floor(seconds % 60);
  return [days && `${days} d`, hours && `${hours} h`, minutes && `${minutes} min`, wholeSeconds && `${wholeSeconds} s`]
    .filter(Boolean).join(" ") || (seconds > 0 ? "<1 s" : "0 s");
}

function feedback(element, text = "", error = false) {
  element.textContent = text;
  element.hidden = !text;
  element.dataset.error = String(error);
}

export function setupElectricity(requestJSON) {
  const byId = (id) => document.getElementById(id);
  const tariffForm = byId("tariff-form");
  const input = byId("tariff-input");
  const save = byId("save-tariff");
  const retryTariff = byId("retry-tariff");
  const savedTariff = byId("saved-tariff");
  const tariffFeedback = byId("tariff-feedback");
  const period = byId("estimate-period");
  const refreshEstimate = byId("refresh-estimate");
  const windowLabel = byId("estimate-window");
  const energyLabel = byId("estimate-energy");
  const tariffLabel = byId("estimate-tariff");
  const costLabel = byId("estimate-cost");
  const coverageLabel = byId("estimate-coverage");
  const estimateFeedback = byId("estimate-feedback");
  let tariffRevision = 0;
  let inputEdited = false;
  let plugId = null;
  let active = false;
  let estimateRevision = 0;
  let pendingEstimate = null;
  let loadingEstimate = false;

  function showSavedTariff(value) {
    savedTariff.textContent = value === null ? "Tariff is unset." : `Saved tariff ${formatTariff(value)}`;
    if (!inputEdited) input.value = value?.replace(".", ",") ?? "";
  }

  async function loadTariff() {
    const revision = ++tariffRevision;
    retryTariff.hidden = true;
    savedTariff.textContent = "Loading saved tariff…";
    feedback(tariffFeedback);
    try {
      const data = await requestJSON(tariffPath);
      if (revision === tariffRevision) showSavedTariff(data.tariff_idr_per_kwh);
    } catch (error) {
      if (revision !== tariffRevision) return;
      savedTariff.textContent = "Saved tariff unavailable.";
      retryTariff.hidden = false;
      feedback(tariffFeedback, error.message, true);
    }
  }

  async function saveTariff(event) {
    event.preventDefault();
    if (save.disabled) return;
    const rate = input.value.trim().replace(",", ".");
    if (!/^[0-9]{1,7}(?:\.[0-9]{1,2})?$/.test(rate) || Number(rate) <= 0 || Number(rate) > 1000000) {
      input.setAttribute("aria-invalid", "true");
      feedback(tariffFeedback, "Enter a tariff greater than 0 and up to 1.000.000 Rp/kWh with at most two decimal places.", true);
      input.focus();
      return;
    }

    save.disabled = true;
    input.readOnly = true;
    retryTariff.disabled = true;
    feedback(tariffFeedback, "Saving tariff…");
    try {
      const data = await requestJSON(tariffPath, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tariff_idr_per_kwh: rate }),
      });
      tariffRevision += 1;
      inputEdited = false;
      showSavedTariff(data.tariff_idr_per_kwh);
      retryTariff.hidden = true;
      feedback(tariffFeedback, "Tariff saved.");
      if (active) queueEstimate();
    } catch (error) {
      const message = error instanceof TypeError ? "Could not reach the monitor. Try saving again." : error.message;
      feedback(tariffFeedback, message, true);
    } finally {
      save.disabled = false;
      input.readOnly = false;
      retryTariff.disabled = false;
    }
  }

  function renderEstimate(data) {
    const start = new Date(data.window_start);
    const end = new Date(data.window_end);
    windowLabel.textContent = `${dateFormat.format(start)} – ${dateFormat.format(end)}`;
    if (data.energy_kwh !== null) {
      energyLabel.textContent = data.energy_kwh > 0 && data.energy_kwh < 0.0001
        ? "<0,0001 kWh" : `${energyFormat.format(data.energy_kwh)} kWh`;
    }
    if (data.tariff_idr_per_kwh !== null) tariffLabel.textContent = formatTariff(data.tariff_idr_per_kwh);
    if (data.estimated_cost_idr !== null) costLabel.textContent = costFormat.format(data.estimated_cost_idr);
    if (data.data_status !== "history_disabled") {
      const duration = (end - start) / 1000;
      coverageLabel.textContent = `Covered ${formatDuration(data.covered_seconds)}, including ${formatDuration(data.imported_seconds || 0)} imported; uncovered ${formatDuration(Math.max(0, duration - data.covered_seconds))}.`;
    }
    const messages = [];
    if (data.imported_seconds > 0) messages.push("Includes imported usage");
    if (data.data_status === "partial") messages.push("Partial data");
    if (data.data_status === "insufficient_data") messages.push("No usable readings yet. Try a longer period or refresh after more readings.");
    if (data.data_status === "history_disabled") {
      messages.push("Recording is off. Enable energy history to collect readings.");
    }
    if (data.tariff_idr_per_kwh === null) messages.push("Set a tariff on the dashboard.");
    feedback(estimateFeedback, messages.join(" "));
  }

  async function loadEstimates() {
    if (loadingEstimate) return;
    loadingEstimate = true;
    try {
      while (pendingEstimate !== null) {
        const next = pendingEstimate;
        pendingEstimate = null;
        const path = `/api/plugs/${encodeURIComponent(next.plugId)}/electricity-estimate?period=${next.period}`;
        try {
          const data = await requestJSON(path);
          if (next.revision === estimateRevision) renderEstimate(data);
        } catch (error) {
          if (next.revision === estimateRevision) { feedback(estimateFeedback, "Couldn’t load estimate. Retry shortly.", true); refreshEstimate.textContent = "Retry"; }
        }
      }
    } finally {
      loadingEstimate = false;
      refreshEstimate.disabled = false;
    }
  }

  function queueEstimate() {
    if (plugId === null || !active) return;
    pendingEstimate = { plugId, period: period.querySelector("input:checked").value, revision: ++estimateRevision };
    windowLabel.textContent = "";
    for (const label of [energyLabel, tariffLabel, costLabel, coverageLabel]) {
      label.textContent = unavailable;
    }
    refreshEstimate.textContent = "Refresh estimate";
    feedback(estimateFeedback, "Loading estimate…");
    loadEstimates();
  }

  input.addEventListener("input", () => {
    inputEdited = true;
    input.removeAttribute("aria-invalid");
  });
  tariffForm.addEventListener("submit", saveTariff);
  retryTariff.addEventListener("click", loadTariff);
  period.addEventListener("change", queueEstimate);
  refreshEstimate.addEventListener("click", queueEstimate);
  loadTariff();

  return {
    open(id) {
      plugId = id;
      active = false;
      period.querySelector("[value=daily]").checked = true;
      byId("estimate-about").open = false;
    },
    enter() { active = true; queueEstimate(); },
    leave() { active = false; pendingEstimate = null; estimateRevision += 1; },
    close() {
      active = false;
      plugId = null;
      pendingEstimate = null;
      estimateRevision += 1;
    },
  };
}
