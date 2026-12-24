<p align="center">
  <img src="assets/logo.svg" alt="CostCast logo: on an Azure-blue tile, three coin stacks grow under a rising cost line that ends in a dashed forecast arrow" width="168">
</p>

<h1 align="center">CostCast</h1>

<p align="center">
  Azure cost forecasting, anomaly detection and savings per site, environment and team,<br>
  from FOCUS cost rows to a 90-day forecast, explained alerts and a ranked savings plan.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/Azure-FOCUS%201.0-0078D4?logo=microsoftazure&logoColor=white" alt="Azure FOCUS 1.0">
  <img src="https://img.shields.io/badge/dbt-DuckDB-FF694B?logo=dbt&logoColor=white" alt="dbt on DuckDB">
  <img src="https://img.shields.io/badge/backtest-5%20models%20%C3%97%2090%20series-7C3AED" alt="Backtest: 5 models on 90 series">
  <img src="https://img.shields.io/badge/OpenTofu-required%20tags-FFDA18?logo=opentofu&logoColor=black" alt="OpenTofu required tags">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#a-forgotten-gpu">Scenario</a>
  ·
  <a href="#architecture">Architecture</a>
  ·
  <a href="#forecasting-and-evaluation">Evaluation</a>
  ·
  <a href="#anomalies">Anomalies</a>
  ·
  <a href="#api">API</a>
  ·
  <a href="#local-setup">Local setup</a>
</p>

<br>

The Azure invoice arrives once a month. By then a GPU VM left on in dev has
run for three weeks, a storage account has grown with no lifecycle rule, and
a team has shipped resources with no owner tag, so nobody knows whose spend it
is. CostCast reads the daily cost rows, forecasts each site, environment and
team, flags the days that leave the forecast interval, says which service,
meter and resource caused it, and lists what to clean up and how much it saves.

**The data is synthetic.** Quantities (VM hours, GB, sites, teams) come from a
seeded generator. Unit prices are real: they were measured from Microsoft's
Azure FOCUS 1.0 example export and the Azure Retail Prices API (see
[Data](#data)).

## A forgotten GPU

<p align="center">
  <img src="assets/scenario.gif" alt="Three panels. On Friday at 18:00, Karim from the data team tests on a GPU VM in dev and forgets to stop it. The next day CostCast sees the spend of site-01/dev/data leave the forecast band and posts the reason: Virtual Machines, NC4as T4 v3, vm-gpu-demo, plus 12.62 dollars a day. Karim stops and deletes the VM; the cost is caught on day one, not on the invoice, and the savings plan lists 80 findings worth 1,768 dollars a month." width="900">
</p>

This is `make demo`. It appends three days of normal spend plus an
`NC4as T4 v3` VM named `vm-gpu-demo` to `site-01/dev/data`, rebuilds the
warehouse, and runs the live check. The real output:

```text
injected a GPU VM on site-01/dev/data for 3 days ($12.62/day)
ALERT LIVE-001: site-01/dev/data spent $17.57/day from 2026-12-01 to 2026-12-03,
$13.94/day above the previous 28 days. 100% of the increase is Virtual Machines
(NC4as T4 v3), mostly from vm-gpu-demo (+$12.62/day).
```

The alert also reaches Prometheus as `costcast_anomaly_excess_usd`, fires the
`CloudSpendAnomaly` rule and goes through Alertmanager to the API webhook, and
to Slack when `SLACK_WEBHOOK_URL` is set. `make reset-demo` removes the rows.

## Architecture

<p align="center">
  <img src="assets/architecture.gif" alt="Animated diagram, How CostCast Forecasts and Guards Azure Spend: tagged cost rows in, forecasts, anomalies with reasons and savings out, per site, env and team." width="900">
</p>

Cost rows land in `data/bronze/` as parquet with FOCUS 1.0 columns
(`BilledCost`, `EffectiveCost`, `ChargeCategory`, `x_SkuMeterName`,
`ResourceId`, `Tags`...). They come from the generator, or from the Azure Cost
Management Query API with `costcast azure`. The OpenCost allocation of the
Kind cluster lands next to them.

dbt builds a medallion warehouse in one DuckDB file:

| Layer | Models | What happens |
|---|---|---|
| silver | `stg_focus_costs`, `stg_resources`, `stg_utilisation`, `stg_site_features` | Types, dedup on `x_RowId`, tag keys and values normalised (`Site`, `customer_site` → `site`; `Prod`, `production` → `prod`) |
| gold | `fct_daily_cost`, `fct_series_daily`, `fct_site_month` | Daily cost per site/env/team/service; a zero-filled daily series per site/env/team; monthly cost with site size (sensors, users, GB) |
| gold | `rpt_tag_coverage`, `rpt_untagged_resources` | Share of usage cost with full owner tags per month; the top untagged resources |

Untagged cost is not dropped. `fct_daily_cost` keeps it under the site, env
and team `untagged`, so the totals still reconcile with the bill: that is the
dbt test `series_reconcile`. The forecast series leave it out; the
`untagged_cost` rule watches it instead.

dbt tests check that usage cost is never negative (only credits are), that the
currency is USD, that no row is duplicated after dedup, that the series add up
to the cost rows, and that each month has at least 95% tagged cost
(`tag_coverage_monthly`, severity `warn`). On the default data the last test
warns once: June 2026 has 93.8% coverage because of an injected untagged
anomaly. Over all months the average coverage is 99.3%.

Python then reads gold and writes its results to the `ml` schema of the same
file: backtest predictions, the model chosen per series, the 90-day forecast,
flagged days, alerts, explanations, the leave-one-site-out estimate and the
savings plan. `costcast load-pg` copies the tables Grafana needs to Postgres.

## Data

The generator ([`generate.py`](src/costcast/generate.py)) writes 548 days
(2025-06-01 to 2026-11-30) for 10 sites × 3 environments × 3 teams, with a
fixed seed (`seed = 42` in [`config.toml`](config.toml)):

- **Resources per team.** Platform: load balancer, public IP, NAT Gateway, AKS
  (prod), Log Analytics. App: D2s v3 web VMs with disks, egress, SQL Database.
  Data: D4s v3 processing VMs, Blob storage, snapshots. 448 resources in all.
- **Patterns.** Non-prod VMs run on weekdays only. Prod traffic drops at
  weekends. Four sites exist on day one; the others onboard between day 60 and
  day 420 with a 30-day ramp, then grow 0.5-3% a month.
- **Real-world mess.** Tag spellings vary, 0.3% of rows are duplicated, and
  each site gets monthly negative `Credit` rows.
- **Ground truth.** Twelve anomalies, three of each kind, never two on the same
  series within 14 days, stored in `anomalies_truth`:

| Kind | What is injected |
|---|---|
| `forgotten_gpu` | An `NC4as T4 v3` VM running 24 h a day in dev or staging, 12-35 days |
| `nat_spike` | NAT Gateway data processed × 8-14 for 2-5 days in prod |
| `blob_growth` | Blob storage growing up to 6× over 35-60 days, with no lifecycle rule |
| `untagged` | All app-team resources of one site and env lose their tags |

The default run has 179,062 bronze rows, 178,412 after dedup, for a total of
$518,704.19.

**Prices** are in [`seed/azure_prices.json`](src/costcast/seed/azure_prices.json),
20 meters, each with its source. `costcast download` fetches Microsoft's
example export `EA-Cost-FOCUS_1.0.csv` (204 MB, MIT, from the
[FinOps toolkit](https://github.com/microsoft/finops-toolkit); not committed)
and `costcast profile` takes the median effective unit price per meter, for
pay-as-you-go and reservations. Meters the export does not have (the T4 GPU
VM, NAT Gateway, snapshots, cool Blob) come from the public Retail Prices API.
See [`NOTICE`](NOTICE).

## Forecasting and evaluation

Five models run on all 90 daily series in a rolling-origin backtest: six
origins, 28 days apart, each forecasting the next 28 days, the last window
ending on the last day of data. A series joins a fold once it has 180 days of
history.

| Model | How |
|---|---|
| `seasonal_naive` | Last week repeated (StatsForecast) |
| `ets` | AutoETS, season 7 (StatsForecast) |
| `autoarima` | AutoARIMA, season 7 (StatsForecast) |
| `sarimax` | SARIMA(1,1,1)(1,0,1,7) with a weekday regressor (statsmodels) |
| `lightgbm` | One global quantile model per interval bound, lags from 28 days back, rolling mean/std, calendar, env/team and site size (sensors, users, GB) |

Metrics are MAE in USD per day, MAPE (on non-zero days), sMAPE, WAPE, and the
share of actual days inside the 80% and 95% intervals.

**The model for each series is chosen on folds 1-5 by WAPE and scored on
fold 6, which it never saw.** Choosing and scoring on the same folds would
report the best of five draws as if it were one model.

Holdout fold (last 28 days, 72 series, 2,016 series-days):

| Model | MAE | MAPE % | sMAPE % | WAPE % | Cover 80 % | Cover 95 % |
|---|---|---|---|---|---|---|
| seasonal_naive | 1.43 | 4.04 | 5.78 | 9.57 | 95.4 | 98.1 |
| ets | **1.26** | 3.51 | 5.19 | **8.48** | 94.2 | 97.9 |
| autoarima | 1.38 | 4.28 | 5.93 | 9.26 | 93.7 | 97.8 |
| sarimax | 1.28 | 3.77 | 5.44 | 8.59 | 87.9 | 94.7 |
| lightgbm | 1.36 | 3.96 | 5.62 | 9.11 | **80.6** | **93.7** |
| best per series | **1.26** | **3.34** | **5.01** | **8.48** | 90.2 | 96.1 |

All six folds (11,340 series-days):

| Model | MAE | MAPE % | sMAPE % | WAPE % | Cover 80 % | Cover 95 % | Seconds |
|---|---|---|---|---|---|---|---|
| seasonal_naive | 1.15 | 4.64 | **5.38** | 7.60 | 95.4 | 98.5 | 2.0 |
| ets | 1.02 | 4.30 | 5.79 | 6.77 | 94.1 | 98.1 | 11.9 |
| autoarima | 1.25 | 5.41 | 6.69 | 8.30 | 93.9 | 97.9 | 94.9 |
| sarimax | **0.95** | **4.20** | 5.70 | **6.29** | 88.1 | 95.5 | 20.8 |
| lightgbm | 1.43 | 5.73 | 6.79 | 9.49 | 79.5 | 92.4 | 25.1 |

Picking per series beats seasonal naive on the holdout (WAPE 8.48% against
9.57%) and ties the best single model, ETS. The statistical models'
intervals are too wide: their 80% band holds about 94% of days. LightGBM's
quantiles are the best calibrated (80.6% and 93.7%). The selection on the
holdout: SARIMAX 26 series, AutoARIMA 21, ETS 13, seasonal naive 6,
LightGBM 6. The 18 series too young for the holdout use ETS for the 90-day
forecast.

The MAE is small in dollars because a series is one site, one environment and
one team: in the holdout window the average series spends $14.89 a day.

Every number above is in [`reports/metrics.json`](reports/metrics.json),
written by:

```bash
make run    # generate, dbt build, backtest, forecast, detect, estimate, savings
```

It took 6 min 30 s on a 16-core laptop, 2 min 35 s of it for the backtest.

## Anomalies

Three detectors run on the daily series, plus a tag rule:

1. `forecast_interval`: a weekly monitoring loop. Every 7 days AutoETS is
   fitted on the history so far and forecasts the next 7 days. A day is
   flagged when spend is above the 95% upper bound by at least $10. This is
   what would run in production.
2. `forecast_interval_28d`: the same rule against the forecast made 22-28
   days earlier. A weekly refit absorbs slow drifts; a month-old forecast does
   not.
3. `stl_zscore`: STL (period 7, robust) on the whole series, flagged when the
   residual's robust z-score is above 3.5. It sees the future, so it is a
   baseline, not a monitor.
4. `untagged_cost`: a subscription and day whose untagged usage cost is above
   $10.

Flagged days at most 2 days apart form one alert. Scoring is by event: an
alert is correct when it overlaps an injected window (plus 7 days of grace)
on the same series; an anomaly is found when an alert overlaps it; the delay
is the first flagged day minus the anomaly's first day.

| Detector | Alerts | Precision | Recall | GPU | NAT spike | Blob growth | Untagged |
|---|---|---|---|---|---|---|---|
| `forecast_interval` | 9 | 0.56 | 0.56 | 3/3, 0 days | 2/3, 0 days | 0/3 | |
| `forecast_interval_28d` | 9 | **0.67** | **0.67** | 3/3, 0 days | 2/3, 0 days | 1/3, 15 days | |
| `stl_zscore` | 48 | 0.06 | 0.33 | 0/3 | 3/3, 0 days | 0/3 | |
| `untagged_cost` | 3 | **1.00** | **1.00** | | | | 3/3, 0 days |

Sudden costs are found on the day they start. Slow storage growth is mostly
missed, because the forecast follows it.

Each alert gets a **deterministic explanation**. `explain.breakdown` compares
the alert days with the 28 days before them, and ranks the increase by
service, meter (`x_SkuMeterName`) and resource, with each one's share. The
sentence is a template filled with those numbers. With `COSTCAST_LLM_MODEL`
set, LiteLLM may rewrite the sentence, but the numbers come from the
breakdown, not from the model.

## Savings finder

`costcast savings` applies six rules to the last 30 days and writes
[`reports/savings_plan.csv`](reports/savings_plan.csv) and
[`savings_plan.md`](reports/savings_plan.md), each finding with its monthly
saving and an action:

| Rule | Finds | Findings | USD / month |
|---|---|---|---|
| `old_snapshot` | Snapshots older than 90 days | 26 | 541.21 |
| `no_reservation` | Prod D2s v3 VMs on pay-as-you-go running all month (reservation price from the export) | 24 | 465.84 |
| `oversized_vm` | D4s v3 VMs whose CPU never passes 30%: resize to D2s v3 | 5 | 329.38 |
| `unattached_disk` | Managed disks attached to no VM | 13 | 232.96 |
| `no_lifecycle_rule` | Storage accounts with no lifecycle rule; assumes half the data could be cool | 11 | 149.86 |
| `idle_vm` | VMs averaging under 5% CPU | 1 | 49.06 |

80 findings, $1,768.31 a month. Reservations cover 20.3% of the 35,400 prod
VM hours in the window.

## New-site estimate

A linear model with non-negative coefficients predicts a site's monthly cost
from its size: sensors, users and data GB. The interval is split-conformal on
the ratio actual/predicted, widened if needed to contain the point estimate.

It is evaluated **leave one site out**: each of the 10 sites is predicted by a
model fitted on the other 9, and its interval comes from those 9 sites only.
On 122 full site-months after onboarding: MAE $204.06, MAPE 5.71%, WAPE 5.12%,
and 81.1% of months inside the 80% interval. Per-site WAPE goes from 1.6% to
10.9%.

```bash
curl -s -X POST localhost:8010/estimate -H 'content-type: application/json' \
  -d '{"sensors": 5000, "users": 200, "data_gb": 900}'
# {"monthly_cost": 2795.47, "low": 2592.28, "high": 2980.81, "level": 80, "currency": "USD"}
```

## Kubernetes cost with OpenCost

`make k8s` creates a Kind cluster named `costcast`, installs Prometheus and
OpenCost with Helm, and deploys six labelled workloads (two sites × platform,
app and data). The pod labels `site`, `env` and `team` match the Azure tags.
OpenCost's custom pricing comes from the Azure price list: the
`Standard_D2s_v3` hourly price, split between CPU and RAM with OpenCost's
default CPU:RAM ratio, so a 2 vCPU, 8 GB node costs exactly that price
(`costcast opencost-values`). After the wait, `costcast k8s-export` reads
`/allocation/compute` aggregated by those labels into `gold.k8s_allocation`.

On the recorded run OpenCost had 25 minutes of data when the export ran. It
allocated $0.0652 over that time, $112.54 a month at that rate: data team
$0.0251, app $0.0225, platform $0.0031, and $0.0145 for system pods. The
workloads are `pause` containers, so they use almost none of the CPU they
request: CPU efficiency is 0.4%. **Kubernetes bills requests, not use**, and
this is the gap OpenCost makes visible per team.

## Tagging guardrail

[`infra/`](infra/) is an OpenTofu root module for one site: a resource group,
a storage account with a lifecycle rule (the fix for `no_lifecycle_rule`) and
a monthly budget alert. The [`site`](infra/modules/site/) module merges the
tags itself, so every resource gets `owner`, `team`, `cost_center`, `site`,
`env` and `managed_by`.

- **Validation.** `tags` must hold a non-empty `owner`, `team` and
  `cost_center`, and `team` must be `platform`, `data` or `app`. `site` must
  look like `site-01`; `env` must be `prod`, `staging` or `dev`.
- **Tests.** `tofu test` runs offline with a mocked `azurerm` provider:
  3 tests at the root, 4 in the module, including the ones that must fail.
- **CI check.** [`scripts/check_tags.py`](scripts/check_tags.py) reads
  `tofu show -json` and fails the job when a planned resource that takes tags
  lacks one.

The `tofu-plan` CI job runs a real `tofu plan` against Azure with OIDC, then
the tag check. **Nothing is applied**: no workflow runs `tofu apply`. The job
skips itself until the Azure secrets exist. The Infracost workflow comments
the cost of a change to `infra/` on pull requests once `INFRACOST_API_KEY` is
set.

It ran once on 24 December 2026 with a Reader-only identity: `Plan: 3 to add,
0 to change, 0 to destroy`, and the tag check reported 2 taggable resources,
0 with missing tags. The full output is in
[`reports/tofu-plan.txt`](reports/tofu-plan.txt). The identity and the
secrets were deleted afterwards, so the job skips again.

<p align="center">
  <img src="assets/ci-run.png" alt="GitHub Actions run with all three CI jobs green, including tofu plan on Azure" width="800">
</p>

To run it on your own subscription, give an app registration the Reader role
and a federated credential for this workflow. GitHub may present the subject
with numeric IDs (`repo:<owner>@<owner-id>/<repo>@<repo-id>:ref:refs/heads/main`);
the Azure error message shows the exact subject to use. Then set
`AZURE_CLIENT_ID`, `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID` as repository
secrets.

## API

`costcast serve` (or the `api` service in Compose) starts FastAPI. The
interactive docs are at `/docs`.

| Route | Answers |
|---|---|
| `GET /health` | Whether the warehouse exists |
| `GET /sites` | Each site with its latest size and last month's cost |
| `GET /sites/{id}?days=30` | Cost by env and team over the last days, and the 90-day forecast by env and team |
| `GET /forecast?site=&env=&team=&daily=` | The 90-day forecast per series with its model, or summed per day with 80% and 95% bounds |
| `POST /estimate` | Monthly cost range for a new site from `sensors`, `users`, `data_gb` |
| `GET /anomalies?method=` | Alerts of a detector with their explanation |
| `GET /savings` | The savings plan, ranked |
| `GET /metrics` | Prometheus gauges for the active alerts |
| `POST /alertmanager` | Alertmanager webhook receiver (`GET` lists what it received) |

## Screenshots

<table>
  <tr>
    <td width="100%" valign="top">
      <b>Grafana, provisioned as code</b><br>
      Spend, 90-day forecast, tag coverage, savings, spend by site and service, alerts with their explanation, top savings actions and untagged resources.<br><br>
      <img src="assets/grafana.png" alt="CostCast Grafana dashboard with spend, forecast band, tag coverage, savings, alerts and savings actions">
    </td>
  </tr>
</table>

The data source and the dashboard are files in
[`deploy/grafana/`](deploy/grafana/): nothing is set up by hand in the UI.

## Local setup

Python 3.12 with [uv](https://docs.astral.sh/uv/), and Docker with Compose.
`make k8s` also needs kind, kubectl and Helm; `make tofu` needs OpenTofu.

```bash
uv sync --all-extras
make run    # about 6.5 minutes: writes data/warehouse.duckdb and reports/
make up
```

`make up` starts the Compose project `costcast`: Postgres, a one-shot
`pipeline` container, the API, Grafana, Prometheus and Alertmanager. The
pipeline reuses `data/warehouse.duckdb` when `make run` built it; otherwise it
builds one without the backtest, and every series uses ETS.

| Service | URL |
|---|---|
| API docs | http://localhost:8010/docs |
| Grafana | http://localhost:3010 (anonymous viewer; admin password from `.env`) |
| Prometheus | http://localhost:9095 |
| Alertmanager | http://localhost:9096 |

Host ports bind to `127.0.0.1` and change with `COSTCAST_*_PORT`.
`make down` removes the containers and the Postgres volume.

<details>
<summary>Run the demo end to end</summary>

```bash
make up
make demo          # inject the GPU VM, detect, explain, alert
curl -s localhost:8010/metrics | grep costcast_
curl -s localhost:8010/alertmanager      # after ~30 s: the CloudSpendAnomaly alert
make reset-demo
```

Kubernetes allocation, then remove the cluster:

```bash
make k8s           # Kind + Prometheus + OpenCost + workloads, waits 15 min, exports
make k8s-down
```

Rebuild the price seed from Microsoft's export and the Retail Prices API:

```bash
uv run costcast download && uv run costcast profile
```

Read your own Azure costs (read-only, after `az login`):

```bash
AZURE_COST_SCOPE=/subscriptions/<id> uv run costcast azure
```

</details>

## Configuration

Run settings are in [`config.toml`](config.toml): the generator, the backtest,
the anomaly thresholds and the estimate. [`config.ci.toml`](config.ci.toml) is
a small version for CI (3 sites, 300 days, 3 models). Pass another file with
`--config` or `COSTCAST_CONFIG`.

Secrets and options go in `.env`, from [`.env.example`](.env.example):

| Variable | Purpose |
|---|---|
| `SLACK_WEBHOOK_URL` | Slack incoming webhook for alerts. Optional. |
| `GRAFANA_ADMIN_PASSWORD` | Grafana admin user |
| `AZURE_COST_SCOPE` | `/subscriptions/<id>` for `costcast azure` |
| `COSTCAST_LLM_MODEL` | LiteLLM model to rewrite explanations. Optional. |

**Never commit `.env`.**

## Verification

```bash
make test     # 23 tests
make lint     # ruff check + format
make tofu     # tofu validate + tofu test, offline
```

The tests build their own small warehouse from `config.ci.toml` in a
temporary folder, run dbt, and cover the generator, the warehouse models,
metrics, detection scoring, the demo explanation, the estimate, the savings
rules, the required-tag check and the API. They need no Docker and no Azure account. CI runs ruff,
pytest, the whole pipeline on the CI config, and `tofu fmt`, `validate` and
`test` on every push to `main` and every pull request.

## Layout

| Path | Contents |
|---|---|
| [`src/costcast/`](src/costcast/) | Generator, price profile, models, backtest, forecast, anomalies, explanations, estimate, savings, API, CLI |
| [`src/costcast/seed/`](src/costcast/seed/) | Azure unit prices with their sources |
| [`dbt/`](dbt/) | Silver and gold models, schema and singular tests |
| [`deploy/`](deploy/) | Grafana provisioning and dashboard, Prometheus rules, Alertmanager |
| [`k8s/`](k8s/) | Kind config, Prometheus values, labelled workloads, `up.sh` |
| [`infra/`](infra/) | OpenTofu site module with required tags, tests, Infracost usage |
| [`scripts/`](scripts/) | Required-tag check on a plan |
| [`tests/`](tests/) | pytest suite |
| [`reports/`](reports/) | `metrics.json`, the savings plan and the estimate model from the last run |
| [`assets/`](assets/) | Logo, GIFs, screenshot, and their sources in `assets/src/` |

## Built with

Python 3.12, DuckDB 2.0, dbt-core 1.12 with dbt-duckdb, pandas 3.1,
StatsForecast 2.0, statsmodels 0.15, LightGBM 4.7, scikit-learn 1.10,
FastAPI 0.168, the Azure Cost Management SDK, LiteLLM, PostgreSQL 16,
Grafana 13, Prometheus 3.16, Alertmanager, Kind, OpenCost, Helm, OpenTofu 1.13,
Infracost, Docker Compose and GitHub Actions.

## Limits

- The dataset is synthetic. Prices are measured, but the usage, the growth,
  the anomalies and the site sizes are generated, so the metrics say how the
  methods compare on this data, not how they would do on a real bill.
- The Azure adapter ran once, read-only, on an Azure for Students
  subscription. The Query API answered with 0 cost rows for the last 30 days,
  so the pipeline has not been run on real Azure costs.
- The `tofu plan` job ran once and now skips because its secrets were
  removed. Infracost has never commented, since no pull request was opened.
  Nothing was ever applied to Azure.
- Slow drifts such as storage growth are mostly missed (1 of 3 at best).
- The statistical models' intervals are too wide to alert on alone; detection
  uses AutoETS at 95% plus a $10 floor.
- The forecast band in Grafana adds up per-series bounds, so it is wider than
  the true interval of the total.
- OpenCost prices CPU and RAM from one VM size, split with OpenCost's default
  ratio, not from Azure's own breakdown. Storage and network on Kind are not
  measured.
- The Compose stack is for local use: default passwords, no TLS. The API has
  no authentication.

## License

[MIT](LICENSE).
