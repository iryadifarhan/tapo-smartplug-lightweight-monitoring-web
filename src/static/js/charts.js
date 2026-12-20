const samples = new Map();
const maximumSamples = 30;
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export function rememberPower(status) {
  if (!status.connection_ok || !Number.isFinite(status.power_watts)) return;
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

  new Chart(canvas, {
    type: "line",
    data: {
      labels,
      datasets: [{
        label: "Power (W)",
        data: values,
        borderColor: "#66e3c0",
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
        x: { display: detailed, ticks: { color: "#a8b9ca", maxTicksLimit: 4 } },
        y: { display: detailed, beginAtZero: true, ticks: { color: "#a8b9ca" } },
      },
    },
  });
}

export function forgetPower(canvas, plugId) {
  globalThis.Chart?.getChart(canvas)?.destroy();
  samples.delete(plugId);
}
