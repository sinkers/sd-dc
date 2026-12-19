# Tasmania (TAS1) spot price and system frequency, December 2025 to December 2026

Public AEMO data for a year-long simulation of a 40 MW load in Tasmania: energy cost against the 5-minute spot price, and UPS battery frequency response against measured frequency.

All times are NEM market time: AEST, UTC+10, no daylight saving. Every AEMO source below publishes in this time base.

## Files

| File | Content | Size |
|---|---|---|
| `power-sim/tools/fetch_tas_data.py` | Fetches the sources and rebuilds every file below. Standard library only. | 34 kB |
| `power-sim/model/dtpower/data/tas/price_5min.csv.gz` | `interval_end_aest, rrp, demand_mw` | 0.84 MB |
| `power-sim/model/dtpower/data/tas/freq_1min.csv.gz` | `minute_start_aest, f_min_hz, f_max_hz, f_mean_hz, n_good, n_not_good` | 4.4 MB |
| `power-sim/model/dtpower/data/tas/freq_events/` | 20 excursions at 4 s resolution, ±10 min, plus `index.csv` | 0.3 MB |
| `power-sim/model/dtpower/data/tas/provenance.json` | Source URLs, coverage, gaps, quality rule, all statistics quoted here | 0.08 MB |

Rebuild: `python3 power-sim/tools/fetch_tas_data.py --raw-dir <dir outside the repo> --end 2026-12-19`. The raw download is about 1.3 GB.

## Sources

| Ref | Source | Used for |
|---|---|---|
| [P] | AEMO aggregated price and demand, `https://aemo.com.au/aemo/data/nem/priceanddemand/PRICE_AND_DEMAND_YYYYMM_TAS1.csv`, 202512 to 202612 | RRP, TOTALDEMAND |
| [F1] | NEMweb `Reports/ARCHIVE/FPPRUN/PUBLIC_FPP_RUN_YYYYMMDD.zip`, 2025-12-08 to 2026-12-17 (375 daily files) | Frequency |
| [F2] | NEMweb `Reports/CURRENT/FPPRUN/PUBLIC_FPP_RUN_YYYYMMDDHHMM_*.zip`, 288 files for 2026-12-18 | Frequency |
| [F3] | MMSDM `2025/MMSDM_2025_12/.../PUBLIC_ARCHIVE#FPP_REGION_FREQ_MEASURE#FILE01#202512010000.zip` (448 MB) | Frequency, 2025-12-01 to 2025-12-07 |
| [DM] | AEMO MMS Electricity Data Model Report, table `FPP_REGION_FREQ_MEASURE`, `nemweb.com.au/Reports/CURRENT/MMSDataModelReport/` | Column definitions |
| [MPT] | MMSDM 2026_11 `MARKET_PRICE_THRESHOLDS` | Market price cap and floor |
| [FOS] | AEMC Reliability Panel, *Frequency operating standard*, effective 9 October 2023 | Frequency bands |
| [FM-Q1], [FM-Q2], [FM-Q3] | AEMO, *Frequency Monitoring – Quarter 1/2/3 2026*, `aemo.com.au/-/media/files/electricity/nem/security_and_reliability/ancillary_services/frequency-and-time-error-reports/quarterly-reports/2026/frequency-monitoring-qN-2026.pdf` | Cross-check |
| [IC] | MMSDM `DISPATCHINTERCONNECTORRES`, 2025-12 to 2026-11, interconnector `T-V-MNSP1` (Basslink) | Cross-check only; not fetched by the script |

### Where Tasmanian frequency is published

| Candidate | Finding (checked 2026-12-19) |
|---|---|
| `Causer_Pays_Scada`, `Causer_Pays` (Current and Archive) | Directories empty. Causer pays ended with the introduction of Frequency Performance Payments. |
| `FPPDAILY` (`NEXT_DAY_FPP`, `NEXT_DAY_FPPMW`, `NEXT_DAY_FPPMW_2`) | Tables `CONTRIBUTION_FACTOR`, `FPP_PERFORMANCE`, `UNIT_MW`. Per-unit data; no frequency. |
| `FPP` (`FPP_DCF`), `FPPRATES`, `FPP_HIST_REG_PERF` | Contribution factors, rates, historical performance. No frequency. |
| **`FPPRUN`** | **Table `FPP.REGION_FREQ_MEASURE`: 4-second frequency deviation per region, including TAS1.** Archive holds about 13 months of daily files (first file 2025-12-08). |
| MMSDM `FPP_REGION_FREQ_MEASURE` | Same table, monthly, about 450 MB a month for all regions. |

`FREQ_DEVIATION_HZ` is the "4 second frequency deviation in Hz for that region" [DM]. Values are quantised to 0.001 Hz. The dataset takes f = 50 + `FREQ_DEVIATION_HZ`. The data model does not state the sign. The sign is confirmed by the data: the 20 largest excursions are all negative and coincide with Basslink import stopping (see the events table), and the minima of AEMO's reported events match to 0.001 Hz (see the cross-check).

## Coverage

| Dataset | Resolution | First | Last | Records | Gaps |
|---|---|---|---|---|---|
| Price [P] | 5 min | interval ending 2025-12-01 00:05 | interval ending 2026-12-19 00:00 | 110,304 of 110,304 | None |
| Frequency [F1–F3] | 4 s | 2025-12-01 00:00:00 | 2026-12-18 23:59:56 | 8,257,062 good of 8,272,800 (99.81 %) | See below |

Frequency samples that are not good [F1–F3, provenance.json]:

| Kind | Samples | Time |
|---|---|---|
| No row published (3 gaps: 2026-03-10 23:55–00:00, 2026-10-13 18:15–18:45, 2026-11-25 12:55–19:15) | 6,225 | 6.9 h |
| `HZ_QUALITY_FLAG` = 0 (bad), scattered; 6 runs longer than 1 min, the longest 116 s | 9,513 | 10.6 h |
| `HZ_QUALITY_FLAG` = 2 (suspect) or −1 (not used) | 0 | — |

Reruns of an FPP interval publish the same sample again. 765,975 duplicate rows were resolved by keeping the highest `VERSIONNO`, then the latest `LASTCHANGED`.

### Quality rule

- Only samples with `HZ_QUALITY_FLAG` = 1 are used, in `freq_1min`, the excursions, the events and every frequency statistic in this note.
- Bad (flag 0) rows carry `FREQ_DEVIATION_HZ` = 0.000, a placeholder, so they cannot be read as frequency. `n_not_good` counts them together with missing rows. In the event files `f_hz` is blank for them.
- Bad samples cluster at the onset of fast transients: 1,635 of the 1,779 good samples below 49.5 Hz have a bad neighbour. Good-only extremes therefore understate the true nadir and peak (see the cross-check). The simulation should treat event minima here as upper bounds on depth.

## Price statistics

Source: [P]; caps from [MPT]. All intervals are 5 minutes, so the interval statistics are time-weighted.

| Statistic | Value (AUD/MWh) |
|---|---|
| Mean RRP | 75.43 |
| Demand-weighted mean RRP | 77.23 |
| Minimum | −1,000.00 (market floor, 1 interval) |
| Maximum | 23,200.00 (2026-07-13 16:20) |
| P1 / P5 / P10 | −21.59 / −5.31 / 0.74 |
| P25 / P50 / P75 | 50.20 / 85.04 / 97.95 |
| P90 / P95 / P99 / P99.9 | 110.16 / 121.15 / 181.16 / 445.19 |

| Count | Intervals | Share of time |
|---|---|---|
| RRP > $300 | 222 | 0.20 % |
| RRP > $1,000 | 29 | 0.026 % |
| RRP > $5,000 | 11 | 0.010 % |
| RRP at the market price cap | 6 | 0.005 % |
| RRP < $0 | 7,779 | 7.05 % |
| RRP ≤ $0 | 8,151 | 7.39 % |

Market price cap [MPT]: $20,300/MWh from 1 July 2025, $23,200/MWh from 1 July 2026; floor −$1,000/MWh. Intervals at the cap (interval end): 2026-01-12 16:55 and 17:00 ($20,300), 2026-06-21 18:00 ($20,300), 2026-07-13 16:20, 2026-11-11 13:35 and 2026-12-16 05:55 ($23,200).

Monthly, by interval start [P]:

| Month | Intervals | Mean RRP | Max RRP | Min RRP | RRP < 0 | RRP > 300 | Mean demand (MW) |
|---|---|---|---|---|---|---|---|
| 2025-12 | 8,928 | 59.34 | 350.02 | −107.18 | 298 | 2 | 922 |
| 2026-01 | 8,928 | 100.93 | 20,300.00 | −15.00 | 37 | 53 | 946 |
| 2026-02 | 8,064 | 90.28 | 350.30 | −58.91 | 3 | 5 | 908 |
| 2026-03 | 8,928 | 91.04 | 247.88 | −15.00 | 10 | 0 | 928 |
| 2026-04 | 8,640 | 85.24 | 241.62 | −13.96 | 11 | 0 | 1,017 |
| 2026-05 | 8,928 | 96.14 | 449.16 | 52.10 | 0 | 4 | 1,085 |
| 2026-06 | 8,640 | 76.83 | 20,300.00 | −15.00 | 38 | 7 | 1,157 |
| 2026-07 | 8,928 | 71.04 | 23,200.00 | −15.74 | 700 | 72 | 1,181 |
| 2026-08 | 8,928 | 57.95 | 450.08 | −35.16 | 688 | 5 | 1,105 |
| 2026-09 | 8,640 | 38.86 | 490.01 | −1,000.00 | 1,825 | 4 | 1,017 |
| 2026-10 | 8,928 | 61.59 | 359.12 | −157.83 | 1,666 | 8 | 978 |
| 2026-11 | 8,640 | 84.51 | 23,200.00 | −991.63 | 1,094 | 19 | 958 |
| 2026-12 (to 18th) | 5,184 | 62.23 | 23,200.00 | −77.79 | 1,409 | 43 | 935 |

TAS1 demand over the period [P]: mean 1,014 MW, minimum 573 MW, maximum 1,622 MW.

## Frequency standard (Tasmania)

[FOS] Table A.1, frequency bands (Hz):

| Band | Mainland, normal | Tasmania, normal | Tasmania, island |
|---|---|---|---|
| Primary frequency control band | 49.985–50.015 | 49.985–50.015 | 49.985–50.015 |
| Normal operating frequency band (NOFB) | 49.85–50.15 | 49.85–50.15 | 49.0–51.0 |
| Normal operating frequency excursion band (NOFEB) | 49.75–50.25 | 49.75–50.25 | 49.0–51.0 |
| Operational frequency tolerance band | 49.0–51.0 | **48.0–52.0** | 48.0–52.0 |
| Extreme frequency excursion tolerance limit | 47.0–52.0 | **47.0–55.0** | 47.0–55.0 |

Tasmanian requirements that differ from the mainland [FOS]:

| Item | Mainland | Tasmania | Clause |
|---|---|---|---|
| Generation and load change band | 49.5–50.5 | **48.0–52.0** | Table A.8 |
| Recovery to NOFB after a generation or load event | 5 min | **10 min** | Table A.2 item 3; Table A.6 |
| RoCoF after a credible contingency | ±1 Hz/s over 500 ms | **±3 Hz/s over 250 ms** | Table A.2 item 8 |
| Largest single generation, load or network event | N/A | **144 MW** | Table A.2 item 10 |
| Generation and load event threshold | 50 MW | **20 MW** | Table A.8 |
| Load event includes HVDC flow starting, stopping or reversing through 0 MW | — | **Yes** | Table A.8, "load event" |

Common to both, with no contingency event [FOS Table A.2 item 2]: frequency stays in the NOFEB; it is outside the NOFB for no more than 5 minutes on any occasion and no more than 1 % of the time over any 30-day period.

## Frequency statistics

Source: [F1–F3], good samples only (8,257,062 samples, 4 s each). Shares include contingency events; the FOS 1 % rule excludes them.

| Statistic | Value |
|---|---|
| Mean / standard deviation | 50.0001 Hz / 0.0426 Hz |
| Minimum | 48.969 Hz (2026-05-31 18:45:56) |
| Maximum | 50.692 Hz (2026-05-12 00:57:20) |
| P0.01 / P0.1 / P1 / P5 | 49.371 / 49.806 / 49.891 / 49.935 Hz |
| P50 | 50.001 Hz |
| P95 / P99 / P99.9 / P99.99 | 50.062 / 50.097 / 50.173 / 50.363 Hz |

| Band | Samples outside | Share of time | Time |
|---|---|---|---|
| Outside 49.985–50.015 (PFCB) | — | 68.1 % | — |
| Outside 49.85–50.15 (NOFB) | 35,545 (22,618 low, 12,927 high) | 0.430 % | 39.5 h |
| Outside 49.75–50.25 (NOFEB) | 6,922 | 0.084 % | 7.7 h |
| Outside 49.5–50.5 | 1,851 | 0.022 % | 2.1 h |
| Outside 49.0–51.0 | 1 | 0.00001 % | 4 s |
| Outside 48.0–52.0 | 0 | 0 | 0 |

| Item | Value |
|---|---|
| Worst rolling 30-day share outside the NOFB | 0.87 % (2025-12-13 to 2026-01-11) |
| Excursions outside the NOFB (runs < 60 s apart merged) | 10,451 |
| Merged excursions spanning more than 5 min | 53 |
| Longest excursion | 2026-09-12 07:12:16 to 07:36:28, 1,440 s outside the NOFB, minimum 49.559 Hz |

Monthly share of time outside the NOFB and NOFEB:

| Month | Outside NOFB | Outside NOFEB |
|---|---|---|
| 2025-12 | 0.808 % | 0.129 % |
| 2026-01 | 0.535 % | 0.126 % |
| 2026-02 | 0.742 % | 0.158 % |
| 2026-03 | 0.550 % | 0.110 % |
| 2026-04 | 0.406 % | 0.074 % |
| 2026-05 | 0.529 % | 0.095 % |
| 2026-06 | 0.534 % | 0.092 % |
| 2026-07 | 0.190 % | 0.035 % |
| 2026-08 | 0.181 % | 0.053 % |
| 2026-09 | 0.292 % | 0.087 % |
| 2026-10 | 0.349 % | 0.033 % |
| 2026-11 | 0.191 % | 0.044 % |
| 2026-12 (to 18th) | 0.222 % | 0.044 % |

Minutes in `freq_1min.csv.gz` by extreme (a minute counts if any good sample is outside):

| Condition | 2025-12-01 to 2026-12-18 | 2025-12-19 to 2026-12-18 (365 days) |
|---|---|---|
| `f_min_hz` < 49.85 | 10,085 | 9,259 |
| `f_min_hz` < 49.5 | 1,490 | 1,369 (on 292 days) |
| `f_max_hz` > 50.15 | 5,212 | 4,872 |

### Dips below 49.5 Hz are Basslink start, stop and reversal

Sub-49.5 Hz minutes occur on most days. They are short dips, typically 49.2–49.5 Hz with recovery to 49.85 Hz within 8–20 s. Checked against Basslink dispatch [IC] (a one-off check, not part of the fetch script):

| Test | Result |
|---|---|
| Dips below 49.5 Hz (samples more than 10 min apart counted once), 2025-12-01 to 2026-11-30 | 1,289 |
| With Basslink target flow starting, stopping or reversing through 0 MW within ±1 dispatch interval | 1,070 (83 %) |
| Same test at 5,000 random times | 8.7 % |
| Rises above 50.5 Hz with such a Basslink transition | 42 of 65 |

[FOS] Table A.8 classes a Tasmanian HVDC flow change to or from 0 MW as a load event, with a 48.0–52.0 Hz containment band. [FM-Q1] and [FM-Q3] list Basslink flow reversals as the largest RoCoF events in several months (−0.41, −0.54, −0.31 Hz/s). These dips are measured frequency, not data errors, and a model of the island should expect them daily.

### Cross-check against AEMO's quarterly frequency reports

| Item | AEMO report | This dataset (good samples) |
|---|---|---|
| Q1 2026 longest event, 15 Mar 2026 01:46 [FM-Q1] | min 49.752 Hz; 1,304 s outside NOFB over 1,688 s | min 49.752 Hz; 1,284 s outside over 1,684 s |
| Q3 2026 longest event, 12 Sep 2026 07:11 [FM-Q3] | min 49.559 Hz; 1,452 s outside over 1,684 s | min 49.559 Hz; 1,464 s outside over 1,940 s (window boundaries differ) |
| Q2 2026 longest event, 11 Apr 2026 15:10 [FM-Q2] | 296 s outside over 344 s | 300 s outside 15:00–15:30 |
| Q1 2026 min / max [FM-Q1 Table 1] | 49.018 / 50.631 Hz | 49.075 / 50.631 Hz |
| Q2 2026 min / max [FM-Q2 Table 1] | 48.891 / 50.842 Hz | 48.969 / 50.692 Hz |
| Q3 2026 min / max [FM-Q3 Table 1] | 49.091 / 50.794 Hz | 49.159 / 50.671 Hz |
| Time in NOFB, excluding contingencies [FM-Q1–Q3] | > 99 % each quarter | 99.57 % including contingencies, whole period |

AEMO samples Tasmanian frequency at 4 s from the network operations and control system [FM-Q3 §1]. Event durations and minima agree. AEMO's quarterly extremes are 0.06–0.15 Hz deeper because AEMO's series has values where the FPP series marks the transient sample bad. Example: the 11 April 2026 13:57 Farrell line trips (about 180 MW of generation lost, RoCoF −1.83 Hz/s [FM-Q2 Table 6]) show a minimum of 49.637 Hz here, with 3 bad samples at the onset.

## Twenty largest excursions

Ranked by peak deviation from 50 Hz, then by time outside 49.85–50.15 Hz [F1–F3, good samples]. An excursion inside the ±10 min window of a higher-ranked one is not listed separately. Each file in `freq_events/` holds the 4 s samples from 10 min before the first to 10 min after the last sample outside the NOFB. "Isolated" means no other good sample outside the NOFB within 12 s of the peak; the neighbouring samples are flagged bad. Basslink is the dispatch target of `T-V-MNSP1` in the intervals before, during and after the peak [IC], positive = export from Tasmania. No [IC] data is in the archive yet for December 2026.

| # | Peak (AEST) | Min f (Hz) | Outside NOFB (s) | Outside NOFEB (s) | Isolated | Not-good samples in window | Basslink target (MW) |
|---|---|---|---|---|---|---|---|
| 1 | 2026-05-31 18:45:56 | 48.969 | 36 | 4 | yes | 10 | 0 → 0 → −78 |
| 2 | 2026-10-28 08:49:32 | 49.021 | 52 | 12 | no | 7 | −177 → −17 → −94 |
| 3 | 2026-12-16 13:29:16 | 49.063 | 24 | 12 | no | 6 | n/a |
| 4 | 2026-02-27 04:35:44 | 49.075 | 24 | 4 | yes | 4 | −60 → 0 → 0 |
| 5 | 2025-12-05 07:23:00 | 49.085 | 16 | 12 | no | 4 | −88 → 0 → −103 |
| 6 | 2026-11-27 06:32:12 | 49.101 | 32 | 8 | no | 8 | −83 → 0 → 33 |
| 7 | 2026-02-09 13:20:56 | 49.103 | 20 | 16 | no | 4 | −58 → −1 → −1 |
| 8 | 2026-01-10 22:01:20 | 49.104 | 184 | 32 | no | 7 | −53 → −20 → −22 |
| 9 | 2025-12-29 12:00:48 | 49.113 | 24 | 8 | no | 6 | −60 → −9 → −71 |
| 10 | 2026-05-26 03:50:36 | 49.125 | 4 | 4 | yes | 3 | −45 → 0 → 0 |
| 11 | 2026-11-30 05:13:08 | 49.131 | 44 | 12 | no | 4 | −132 → 0 → −3 |
| 12 | 2026-10-26 17:52:48 | 49.132 | 40 | 8 | no | 7 | −99 → 0 → 2 |
| 13 | 2026-01-09 20:40:48 | 49.136 | 20 | 8 | no | 4 | −49 → 0 → 0 |
| 14 | 2026-01-31 22:45:48 | 49.141 | 44 | 16 | no | 8 | −60 → 0 → −61 |
| 15 | 2025-12-29 13:11:36 | 49.145 | 96 | 24 | no | 5 | −57 → 0 → 0 |
| 16 | 2025-12-29 15:56:04 | 49.146 | 12 | 8 | no | 2 | 0 → 60 → 71 |
| 17 | 2026-11-20 13:42:36 | 49.150 | 16 | 4 | yes | 4 | −91 → 0 → −125 |
| 18 | 2025-12-22 18:03:24 | 49.151 | 24 | 12 | no | 7 | −114 → 0 → −61 |
| 19 | 2026-06-17 08:00:52 | 49.152 | 140 | 16 | no | 6 | −20 → 40 → 0 |
| 20 | 2026-01-10 21:30:52 | 49.155 | 40 | 20 | no | 4 | −24 → −17 → −19 |

All 20 are under-frequency events. In 18 of the 19 with dispatch data, Basslink import to Tasmania stops, falls sharply or reverses in the interval of the peak. The largest over-frequency sample is 50.692 Hz (2026-05-12 00:57:20); it ranks below all 20.

## Limits

- 4 s SCADA samples, not averages, do not resolve RoCoF or the true nadir of a contingency. AEMO derives RoCoF from PMU data [FM-Q3 §1], which is not public at this resolution.
- Bad-flagged samples at transient onsets make good-only extremes shallower than AEMO's reported quarterly extremes, by up to 0.15 Hz.
- NEMweb keeps about 13 months of `FPPRUN` daily archives. Rebuilding this period after late 2027 needs the MMSDM monthly `FPP_REGION_FREQ_MEASURE` files (about 450 MB a month); the script falls back to them for any day missing from the NEMweb archive.
- `price_5min` RRP is the energy price only; FCAS, FPP and network charges are not included.
