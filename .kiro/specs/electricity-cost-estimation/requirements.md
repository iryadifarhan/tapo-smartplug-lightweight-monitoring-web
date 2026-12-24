# Requirements Document: Electricity Cost Estimation

## Introduction

The Smart Plug Web Monitor shall estimate electricity cost in Indonesian rupiah (IDR) for an individual plug using power samples already recorded by the application. Users shall enter their own tariff in rupiah per kWh. The estimate covers recorded plug usage and excludes taxes, fixed charges, and unmonitored household consumption.

## Product decisions and assumptions

- Use one tariff for the installation. Apply the current saved tariff to all displayed usage, including samples recorded before the tariff was set or changed.
- Provide rolling windows of 24 hours, 7 days, and 30 days ending at the time of the estimate. These follow the existing history view's rolling periods and are independent of calendar billing cycles and scheduling time zones.
- Extend NAS retention to support the 30-day estimate. Historical coverage builds from the samples available after deployment. Previously pruned readings cannot be recovered.
- Keep the estimate per plug, alongside the existing per-plug history view.

## Requirements

### Requirement 1: Manual tariff setting

**User story.** As a dashboard user, I want to set the rate I pay in rupiah per kWh so that the cost estimate reflects my tariff.

1.1 The dashboard SHALL provide a labeled **Electricity tariff (Rp/kWh)** input, a **Save tariff** button, and the current saved rate or an unset state. Tariff editing SHALL be available when history is disabled or no plugs are configured.

1.2 The application SHALL start with the tariff unset until a user saves it. It SHALL rely on manual entry and SHALL avoid automatic PLN tariff lookup or selection.

1.3 The application SHALL accept a decimal rate greater than zero and up to `1000000.00` IDR/kWh, with at most two decimal places. The dashboard SHALL accept `,` or `.` as the decimal separator, with an example that explains the accepted syntax. Blank, zero, negative, out-of-range, malformed, and over-precision values SHALL produce feedback without changing the saved tariff.

1.4 A successful save SHALL show confirmation and apply on the next estimate request. The saved tariff SHALL survive dashboard reload, application configuration reload, and container restart or replacement. If reading or saving the tariff fails, the dashboard SHALL communicate the failure and give the user a way to retry. Failed writes SHALL preserve the previous saved value.

### Requirement 2: Electricity cost view

**User story.** As a dashboard user, I want to compare daily, weekly, and monthly estimates for a plug so that I can understand how much it costs to run.

2.1 Each plug's detail view SHALL offer **Daily**, **Weekly**, and **Monthly** controls for rolling windows of 24 hours, 7 days, and 30 days. Daily SHALL be the default. The selected window and approximate calculation time SHALL be visible.

2.2 The view SHALL show recorded energy in kWh, the applied tariff in Rp/kWh, and the estimated cost in Rp. It SHALL use Indonesian number formatting, preserve up to two tariff decimals, and display estimated cost rounded to the nearest whole rupiah, with halves rounded up. The service SHALL use unrounded kWh and the saved tariff for the calculation.

2.3 When a tariff changes, all displayed estimates SHALL use the new saved tariff, including estimates for previously recorded usage. The dashboard SHALL explain this effect when setting the tariff and when reading an estimate.

2.4 The view SHALL describe the amount as an estimate for recorded smart plug usage and state that the utility issues the official bill. The view SHALL explain that charges such as taxes and fixed fees are excluded.

### Requirement 3: Reading availability and coverage

**User story.** As a dashboard user, I want to see when recorded usage is incomplete so that I can interpret the amount correctly.

3.1 When energy history is disabled, the cost view SHALL explain how to enable recording. Energy and cost SHALL be unavailable in this state, and the tariff SHALL remain readable and editable.

3.2 Where the requested window has no usable interval between recorded samples, energy and cost SHALL be unavailable. A single sample SHALL be insufficient. Where usable intervals sum to zero, zero kWh and, if a tariff is set, Rp 0 SHALL be shown.

3.3 The calculation SHALL count only time covered by valid recorded sample pairs at most 20 seconds apart. Missing or unusable readings SHALL contribute no estimate. The application SHALL report partial coverage for material uncovered time, including discarded gaps and dates unavailable because of previous pruning, downtime, or recent installation. Partial values SHALL represent the recorded portion only, with no extrapolation for missing intervals.

3.4 When usable history exists and the tariff is unset, the application SHALL display recorded kWh and prompt for a tariff. Estimated cost SHALL remain unavailable until saved. API or storage errors SHALL show a retryable error rather than a zero or empty-history result.

### Requirement 4: Dashboard API and compatibility

4.1 The backend SHALL provide a tariff read endpoint and a tariff update endpoint. Responses SHALL distinguish an unset tariff, invalid input, and persistence failure. The dashboard SHALL present useful validation and save feedback.

4.2 The backend SHALL provide a per-plug estimate endpoint with a validated period, window bounds, energy and cost values, and a coverage status that the dashboard can explain. Unknown plugs SHALL return a not-found error. The feature endpoints SHALL use the dashboard's existing authentication when configured.

4.3 The feature SHALL reuse the existing power history and optional collection setting. Existing live monitoring, plug controls, scheduling, notifications, history statistics, and CSV export SHALL keep their current interfaces and behavior, including the existing seven-day history query limit.

4.4 The feature SHALL run on the existing Armbian aarch64 Docker Compose service with its `128m` memory limit. Persistent feature data SHALL stay on `/mnt/nas` in deployment. Live cost estimation SHALL use the existing stack and Python and browser standard libraries.

### Requirement 5: Import exported kWh history

5.1 The application SHALL provide an Armbian CLI for the `Penggunaan Energi .xls` export. The command SHALL require an existing plug ID and the source time zone, and provide a dry run showing the source coverage and kWh totals.

5.2 A successful import SHALL persist validated hourly and daily kWh buckets on the NAS. Re-importing the same workbook SHALL preserve totals. Imports SHALL use the same time zone for a given plug.

5.3 The cost view SHALL use imported intervals that fit inside the selected rolling window and apply the current tariff. Where imports overlap one another or live samples, each interval SHALL contribute once. The view SHALL identify imported coverage, including when live recording is disabled. Hourly and daily imports SHALL leave the existing power history and CSV export independent.
