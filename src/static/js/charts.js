const samples = new Map();
const maximumSamples = 30;
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export function rememberPower(status) {
  if (!status.connection_ok || status.power_available === false || !Number.isFinite(status.power_watts)) return;
  const time = Date.parse(status.last_update);
  if (!Number.isFinite(time)) return;
  const series = samples.get(status.plug_id) ?? [];
  const newest = series.at(-1);
  if (newest && newest.time >= time) return;
  series.push({ time, watts: status.power_watts });
  if (series.length > maximumSamples) series.shift();
  samples.set(status.plug_id, series);
}

export function drawPower(canvas, plugId, detailed = false) {
  const Chart = globalThis.Chart;
  if (!Chart) return;
  const series = samples.get(plugId) ?? [];
  const labels = series.map(({ time }) => timeFormat.format(time));
  const values = series.map(({ watts }) => watts);
  const existing = Chart.getChart(canvas);
  if (existing) {
    existing.data.labels = labels;
    existing.data.datasets[0].data = values;
    existing.update("none");
    return;
  }

  const colors = chartColors();
  new Chart(canvas, {
    type: "line",
    data: {
      labels,
      datasets: [{
        label: "Power (W)",
        data: values,
        borderColor: colors.line,
        borderWidth: 2,
        pointRadius: (point) => point.dataset.data.length === 1 ? 2 : 0,
      }],
    },
    options: {
      animation: false,
      maintainAspectRatio: false,
      interaction: { intersect: false, mode: "nearest" },
      events: detailed ? undefined : [],
      plugins: { legend: { display: false } },
      scales: {
        x: { display: detailed, grid: { color: colors.border }, ticks: { color: colors.text, maxTicksLimit: 4 } },
        y: { display: detailed, beginAtZero: true, grid: { color: colors.border }, ticks: { color: colors.text } },
      },
    },
  });
}

export function forgetPower(canvas, plugId) {
  globalThis.Chart?.getChart(canvas)?.destroy();
  samples.delete(plugId);
}

export function powerSummary(id) {
  const series = samples.get(id) ?? [];
  return series.length ? `${series.length} recent power samples; latest ${series.at(-1).watts} W.` : "Waiting for power readings.";
}

function chartColors() {
  const css = getComputedStyle(document.documentElement);
  return { line: css.getPropertyValue("--chart").trim(), text: css.getPropertyValue("--muted").trim(), border: css.getPropertyValue("--border").trim() };
}
export function recolorCharts() {
  const colors = chartColors();
  for (const chart of Object.values(globalThis.Chart?.instances ?? {})) {
    chart.data.datasets[0].borderColor = colors.line;
    for (const scale of Object.values(chart.options.scales)) {
      scale.ticks.color = colors.text;
      scale.grid = { ...(scale.grid || {}), color: colors.border };
    }
    chart.update("none");
  }
}
