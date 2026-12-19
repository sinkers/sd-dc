# GB200/GB300 NVL72 power shelves, GB300 power smoothing, and AI-training grid dynamics: sourced parameters

Research date: 2026-12-18. Provenance classes: **V** = vendor-published (NVIDIA or OEM/PSU vendor document), **P** = paper / measured, **T** = third-party estimate or press, **D** = derived by me from sourced numbers (arithmetic shown; not a published figure), **R** = regulator / grid operator document.

## Answer first

- **Rack power train (GB200 and GB300 NVL72, Oberon/MGX rack):** up to **8 power shelves** per rack, each **1RU, 33 kW**, holding **6 x 5.5 kW PSUs** plus a power-management controller. AC input is wide-range: **3P+N+PE 311-457 VAC (L-L), 3P+PE 180-260 VAC, or L+N 176-305 VAC, 45-65 Hz** (Vertiv), i.e. 200-277 VAC L-N / 346-480 VAC WYE (Lenovo, Flex). Output is a **50 VDC busbar** (50 V no-load, 49 V at 100 %, 48.5 V at 150 % load: a droop characteristic), compute-tray input window 47.5-51.5 V. Redundancy is **N+N (4+4 shelves)** in NVIDIA DGX; Lenovo also sells a non-redundant 6-shelf build. Efficiency is published as **>96.5 % at 50-100 % load (240 VAC)**, "up to 97.5 % peak". No source found calls the 5.5 kW PSU 80 PLUS Titanium; no full efficiency curve is published.
- **GB300 energy storage:** electrolytic capacitors in each PSU, co-designed with LITEON, about half the PSU volume, **65 J per GPU** (NVIDIA). This works out to about **4.7 kJ per rack (D)**. Vertiv's GB300 PSU datasheet lists **"20 ms @100% load, 150J energy reserve"** per PSU, which would be **7.2 kJ for 48 PSUs (D)**. The usable voltage swing and capacitance are **not published**. The storage only shapes the load and never exports to the grid.
- **GB300 smoothing stack (NVIDIA blog):** (1) a **power cap** at job start that is raised gradually at a "grid-tolerable" ramp; (2) **capacitor storage** for steady-state iteration swings; (3) a **power burner / power floor** that holds power when the GPU goes idle, then ramps down at a set rate. Measured result: the GB300 PSU cut the grid-side **average peak by 30 %** against a GB200 PSU on a Megatron LLM run. The four tunables (GPU-active floor power, GPU-idle floor power, idle time before ramp-down, ramp-down rate) are set via **nvidia-smi or Redfish**. NVML exposes **ramp-up rate (mW/s), ramp-down rate (mW/s), ramp-down hysteresis (ms), % TMP floor, secondary power floor (mW)** and primary-floor window/offset parameters. **NVIDIA publishes no default values or ranges** for these, apart from the GB200 limits in the Microsoft/NVIDIA/OpenAI paper: **power floor at most 90 % of TDP, EDP at least 1.1 x TDP**.
- **Cluster dynamics:**
  - Swing period runs from **about 1 s to tens of seconds** per iteration. Training FFT energy sits at **0.2-3 Hz**. A proposed spec limits the **0.1-20 Hz** band to 20 % of harmonic energy.
  - Measured row-level swings reach **37.5 % of provisioned power within 2 s** (Azure, ASPLOS'24). The communication-phase dip falls to **20-75 % of TDP**, depending on the model.
  - Llama 3 reports **tens of MW** swings from 16K H100s.
  - A power floor at 90 % of TDP cost **10.5 % extra energy** in simulation.
  - Grid operators are converging on ramp/variation limits. ERCOT's draft rule is **10 MW peak-to-peak per rolling 5 s, 0.1-55 Hz** (not verified first-hand: ERCOT blocked direct fetch). NERC's Sept 2025 Level 2 alert asks TOs to set **load ramp limits in MW/min** and to avoid oscillation interaction with inter-area, local and sub-synchronous modes.
- **GB300 per-GPU / rack power:**
  - **Up to 1,400 W max TGP** per Blackwell Ultra GPU (NVIDIA). Lenovo lists **1,100 W TGP**, a conflict.
  - Rack: **132 kW** (HPE, Supermicro), **135 kW TDP / up to 155 kW peak (EDP)** (Lenovo), with HPE advising **192 kW** busway provisioning (via a third-party summary).
  - GB300 idle power is **not published**. NVIDIA says only that racks swing from "idle ... around 30%" to 100 %.

## Parameter table

| # | Parameter | Value | Unit | Source | Class |
|---|---|---|---|---|---|
| 1 | Power shelves per NVL72 rack (GB200 & GB300) | 8 ("up to eight") | shelves | NVIDIA DGX GB200 User Guide; NVIDIA 800 V HVDC blog; DGX GB300 SuperPOD RA | V |
| 2 | Shelves, non-redundant option (Lenovo GB300) | 6 (198 kW), redundant 8 (264 kW) | shelves | Lenovo Press LP2357 | V |
| 3 | PSUs per shelf | 6 | PSUs | Vertiv DC-00606; Flex GB300 datasheet; NVIDIA DGX GB200 guide | V |
| 4 | PSU rating | 5.5 | kW | Vertiv; Flex; NVIDIA | V |
| 5 | Shelf rating | 33 (1RU) | kW | Vertiv; Flex; NVIDIA | V |
| 6 | Redundancy | N+N (Vertiv: "up to 4+4") | - | NVIDIA DGX GB200 guide; Vertiv | V |
| 7 | Installed shelf capacity, 8 shelves | 264 | kW | Lenovo; (8x33) | V |
| 8 | Usable capacity under N+N | 132 | kW | D (4x33); equals Supermicro/HPE rack figure | D |
| 9 | AC input, 3-phase WYE | 311-457 VAC L-L (3P+N+PE) | VAC | Vertiv DC-00606 | V |
| 10 | AC input, 3-phase delta | 180-260 VAC (3P+PE) | VAC | Vertiv DC-00606 | V |
| 11 | AC input, single-phase | 176-305 VAC (L+N) | VAC | Vertiv DC-00606 | V |
| 12 | AC input nominal | 200-277 VAC L-N / 346-480 VAC WYE | VAC | Lenovo LP2357; Flex | V |
| 13 | Input frequency | 45-65 | Hz | Vertiv | V |
| 14 | Shelf feed (Lenovo) | one 60 A IEC 60309 whip per shelf | - | Lenovo LP2357 | V |
| 15 | DC output, no load / 100 % / 150 % | 50.0 / 49.0 / 48.5 | VDC | Vertiv DC-00606 | V |
| 16 | Compute-tray input range | 47.5-51.5 | VDC | Lenovo LP2357 | V |
| 17 | Busbar rating | 1,400 | A | Lenovo LP2357 | V |
| 18 | Shelf output current | 700 (Vertiv) / 670 (Flex) | A | Vertiv; Flex | V |
| 19 | PSU output current | 112 A at 49.0 V (5,500 W max) | A | Vertiv | V |
| 20 | PSU OVP | latch off >52.5 V for 200 ms or >54 V instantaneous | V | Vertiv | V |
| 21 | PSU over-current | <=180 % for <=0.5 ms; <=150 % for <=50 ms; 100 % continuous | % | Vertiv | V |
| 22 | PSU efficiency | >96.5 % @ 50-100 % load, 240 VAC | % | Vertiv | V |
| 23 | PSU peak efficiency | up to 97.5 % | % | Flex; Lenovo ("Minimum 97.5% ... Peak 96.5% @230Vac": inconsistent as printed) | V |
| 24 | Power factor (GB300 PSU) | >0.95 @ 20-50 %, >0.99 @ 50-100 % | - | Vertiv | V |
| 25 | iTHD | <8 % @ 20-50 %, <5 % @ 50-100 % | % | Vertiv | V |
| 26 | Hold-up time | 20 ms @ 100 % load | ms | Vertiv (GB200 and GB300 PSUs) | V |
| 27 | GB300 PSU energy reserve | 150 | J per PSU | Vertiv (GB300 column only) | V |
| 28 | GB300 smoothing storage | 65 | J per GPU | NVIDIA GB300 power blog | V |
| 29 | GB300 storage per rack | ~4,680 | J | D (65x72) | D |
| 30 | GB300 storage per PSU if 48 PSUs share it | ~97.5 | J | D (4,680/48) | D |
| 31 | Storage technology | electrolytic capacitors, ~half PSU volume, LITEON co-design | - | NVIDIA blog | V |
| 32 | Capacitor voltage / usable swing / capacitance | not published | - | - | - |
| 33 | Peak grid demand reduction (GB300 vs GB200 PSU, Megatron) | 30 ("up to 30 %") | % of average peak | NVIDIA blog | V (vendor-measured) |
| 34 | Smoothing tunables | GPU-active floor, GPU-idle floor, idle time before ramp-down, ramp-down rate | - | NVIDIA blog Table 1 | V |
| 35 | NVML ramp-up / ramp-down rate unit | mW/s | - | NVML API "Power Smoothing" group | V |
| 36 | NVML ramp-down hysteresis unit | ms | - | NVML API | V |
| 37 | NVML % TMP floor | 0.00-100.00 | % | NVML API | V |
| 38 | NVML secondary power floor, primary floor act. offset | mW | - | NVML API | V |
| 39 | NVML primary floor act./target window multipliers | 0-255 | - | NVML API | V |
| 40 | Max power floor (MPF), GB200 | 90 | % of TDP | Choukse et al. 2025 Sec IV-B | P |
| 41 | Min EDP, GB200 | 1.1 | x TDP | Choukse et al. 2025 | P |
| 42 | Minimum residual dynamic range | >=20 | % of TDP | Choukse et al. 2025 | P |
| 43 | Power floor in GB200 microbenchmark | 65 | % of TDP | Choukse et al. 2025 Fig 5 | P |
| 44 | Energy overhead of 90 % floor on real waveform | 10.5 | % | Choukse et al. 2025 Fig 6 (simulated) | P |
| 45 | Default ramp rates / floors | not published | - | - | - |
| 46 | EDP overshoot duration; TDP averaging window | ~50 ms; 1 s | - | Choukse et al. 2025 Sec III-C | P |
| 47 | Iteration / swing period at scale | "once per second or less" to "tens of seconds" | s | Choukse et al. 2025 Sec II-C | P |
| 48 | Example iteration period (RoBERTa, DGX A100) | ~1 | s | Patel et al. ASPLOS'24 | P |
| 49 | Training power FFT energy band | 0.2-3 | Hz | Choukse et al. 2025 Fig 3 | P |
| 50 | Example spec critical band; limit | 0.1-20 Hz; <=20 % of harmonic energy | Hz; % | Choukse et al. 2025 Sec III-A | P |
| 51 | Grid resonance bands | <1 Hz inter-area; 1-2.5 Hz; 7->100 Hz torsional | Hz | Choukse et al. 2025 Sec III-B | P |
| 52 | Oscillation bands (planning) | 0.01-0.15 / 0.15-1 / 1-5 / >5 Hz | Hz | PNNL-39459 Table 1 | P |
| 53 | Bi-periodic AI load model | 0.1-1 Hz rest-compute + 5-30 Hz intra-compute, duty 0.5 | Hz | PNNL-39459 Sec 3.2.3 | P |
| 54 | Comm-phase power | 75 % (RoBERTa), 50 % (GPT-NeoX), 20 % (Flan-T5, ~idle) | % of TDP | Patel et al. ASPLOS'24 | P |
| 55 | Max training-row power spike in 2 s | 37.5 | % of provisioned | Patel et al. Table 4 (Azure production) | P |
| 56 | Training peak power utilisation | 97 | % of provisioned | Patel et al. Table 4 | P |
| 57 | Training cluster oversubscription headroom | ~3 | % | Patel et al. | P |
| 58 | Cluster swing magnitude | "tens of megawatts" (16K H100 @ 700 W) | MW | Llama 3 paper Sec 3.3.4 | P |
| 59 | Rack idle-to-full swing | "idle ... around 30% to 100%" in ms | % | NVIDIA 800 VDC ecosystem blog | V |
| 60 | Telemetry to catch 20 Hz | 50 ms injection / 1 ms processing | ms | Choukse et al. 2025 Sec IV-A | P |
| 61 | Software secondary-workload overhead | <5 % (MPS) | % | Choukse et al. 2025 Sec IV-A | P |
| 62 | Utility scheduling interval | 5-15 | min | Choukse et al. 2025 Sec III-A | P |
| 63 | Grid generation response time | 1-90 | min | NVIDIA GB300 blog | V |
| 64 | ERCOT draft LCL variation limit | 10 MW peak-to-peak per rolling 5 s, filtered 0.1-55 Hz | MW | ERCOT LCL discussion (Jun 2026) / Board update (Sep 2026): from search snippets | R (unverified text) |
| 65 | NERC ramp-limit data requested | MW/min, normal and post-disturbance | MW/min | NERC Level 2 Alert, 9 Sep 2025 | R |
| 66 | NERC load-loss events | "1,000+ MW" events, mostly 2024-25 | MW | NERC Level 2 Alert | R |
| 67 | Blackwell Ultra max TGP | up to 1,400 | W | NVIDIA "Inside Blackwell Ultra" blog Table 2 | V |
| 68 | Blackwell (GB200) max TGP | up to 1,200 | W | same Table 2 | V |
| 69 | B300 TGP (Lenovo table) | 1,100 | W | Lenovo LP2357 Table 10 | V (conflicts with #67) |
| 70 | Grace CPU TDP incl. memory | 300 | W | Lenovo LP2357 | V |
| 71 | GB300 NVL72 rack | 132 (aggregate/nominal) | kW | HPE via flopper.io; Supermicro (8x33 kW, 132 kW) | V / T |
| 72 | GB300 NVL72 rack | 135 TDP, up to 155 peak | kW | Lenovo LP2357 | V |
| 73 | GB300 busway provisioning | 192 | kW | HPE, per flopper.io summary | T |
| 74 | GB200 NVL72 rack | ~120 | kW | NVIDIA DGX GB200 User Guide | V |
| 75 | DGX SuperPOD SU (8 racks) TDP | 1.2 | MW | DGX GB300 (and GB200) SuperPOD RA | V |
| 76 | GB300 per-GPU idle power | not published | W | - | - |
| 77 | 800 VDC: Kyber 1 MW racks | 2027; 13.8 kV AC -> 800 VDC; 64:1 LLC 800->12 V | - | NVIDIA 800 V HVDC blog; 800 VDC ecosystem blog | V |
| 78 | 800 VDC storage tiers | caps/supercaps ms-s near racks; BESS s-min at interconnect | - | NVIDIA 800 VDC ecosystem blog | V |
| 79 | Delta 33 kW BBU shelf | 5.5 kW modules, 4 min backup after 4 years, 97 % eff. (search snippet; page did not render) | - | Delta product page | V (unverified) |

## Notes by section

### 1. Power shelf architecture

- **NVIDIA DGX GB200 User Guide, Hardware** (https://docs.nvidia.com/dgx/dgxgb200-user-guide/hardware.html). The rack has eight power shelves, each with "six air-cooled 5.5kW PSUs" (33 kW per shelf), with N+N redundancy. The bus bar runs at a nominal 50-51 V DC, and the rack draws about 120 kW. **V.**
- **DGX SuperPOD Reference Architecture featuring DGX GB300** (NVIDIA PDF, Nov 2025; public URL not re-found). It says the shelf "has six 5.5kW PSUs configured as N redundant and can deliver up to 33kW", with "eight total power shelves" per GB300 NVL72. It adds that, compared with previous shelves, "the DGX GB300 power shelf is equipped with larger energy storage to reduce the peak load requirement". The SU needs "1.2 Megawatts" TDP. **V.**
- **Vertiv PowerDirect 3000 33 kW datasheet DC-00606 R05/26** (https://www.vertiv.com/4a861a/globalassets/shared/vertiv-powerdirect-3000-33kw-nvidia-gb200-gb300-nvl72_datasheet_global_english.pdf). It gives separate columns for GB200 (PSS5033-19N2) and GB300 (PSS5033-19N3, PSU R50-5500V3). The input, output, efficiency, PF, iTHD, OVP and OCP values are in the table. The GB300 column alone adds "150J energy reserve", and the text says the GB300 system "incorporates additional energy storage within each PSU to efficiently manage dynamic GPU pulse loads". The controller speaks northbound IPMI/Redfish/SNMP and southbound PMBus. **V.**
- **Flex GB300 33 kW datasheet** (https://flex.com/downloads/nvidia-gb300-datasheet). Six 5.5 kW PSUs, "up to 97.5% (peak)", 50 V, 670 A, AC 200-277 V L-N / 346-480 V, single or dual AC feed. **V.**
- **Lenovo Press LP2357, Lenovo NVIDIA GB300 NVL72** (https://lenovopress.lenovo.com/lp2357-lenovo-nvidia-gb300-nvl72-rack-scale-ai). Options are 6 shelves (non-redundant) or 8 (redundant). Each shelf takes one 60 A IEC 60309 whip, and current sharing is active or droop. The busbar is rated 1,400 A, with a 47.5-51.5 V tray input. "Each rack consumes 135 kW TDP; up to 155 kW peak depending on workload and EDP behavior." The efficiency row reads "Minimum 97.5% PSUs Peak 96.5% @230Vac", which looks transposed as printed. **V.**
- **Titanium:** no source ties the 5.5 kW NVL72 PSU to an 80 PLUS Titanium rating or publishes a load-efficiency curve. The only figures are >96.5 % at 50-100 % load and 97.5 % peak. If you need a curve, you must estimate one; none is published.
- **800 VDC / Kyber.** "NVIDIA 800 VDC Architecture Will Power the Next Generation of AI Factories" (https://developer.nvidia.com/blog/nvidia-800-v-hvdc-architecture-will-power-the-next-generation-of-ai-factories) says GB200/GB300 racks use "up to eight power shelves". 54 VDC shelves for Kyber would take "up to 64 U". The architecture converts 13.8 kV AC to 800 VDC at the perimeter, targets 1 MW racks from 2027, and claims "up to 5%" better end-to-end efficiency. "Building the 800 VDC Ecosystem..." (https://developer.nvidia.com/blog/building-the-800-vdc-ecosystem-for-efficient-scalable-ai-factories) describes a 64:1 LLC (800 V to 12 V) next to the GPU. It sets storage tiers: capacitors and supercapacitors for "milliseconds to seconds", and facility BESS for "seconds to minutes". It also says racks swing from "idle ... around 30% to 100%". **V.** Neither blog gives storage sizing or ramp specs.

### 2. GB300 NVL72 power smoothing

- **Primary source:** NVIDIA Technical Blog, "How New GB300 NVL72 Features Provide Steady Power for AI" (https://developer.nvidia.com/blog/how-new-gb300-nvl72-features-provide-steady-power-for-ai/), updated 27 Aug 2025.
  - Electrolytic capacitors sit in the GB300 power shelves, co-designed with LITEON. "About half of the volume is occupied by capacitors", filled with "65 joules/GPU of energy storage", and a new charge-management controller runs them. The storage "does not provide energy back to the utility".
  - **Start of workload:** the power controller caps GPU power and sends new maximum levels that are "gradually increased" in line with grid-tolerable ramp rates.
  - **Ramp-down:** a hardware "power burner" plus a driver algorithm watches running-average power. When it drops to idle levels, the burner holds constant power for a wait period, then tapers at a grid-compatible rate. It disengages instantly if the work resumes.
  - **Table 1 parameters** (set via NVIDIA SMI or Redfish): GPU-active floor power, GPU-idle floor power, GPU idle time before ramp-down, ramp-down rate. **No values given.**
  - **Measurement:** a GB200 power shelf was instrumented with AC in and DC out to a compute tray. A GB200 PSU and a GB300 PSU ran the same rack and workload (Megatron). The GB300 showed "a 30% lower average peak". The blog says the smoothing is "also coming to GB200 NVL72 systems". **V (vendor measurement).**
- **NVML API, Power Smoothing group** (https://docs.nvidia.com/deploy/nvml-api/api/group__nvmlPowerSmoothing.html).
  - Functions (Blackwell or newer, root only): `nvmlDevicePowerSmoothingActivatePresetProfile`, `nvmlDevicePowerSmoothingSetState`, `nvmlDevicePowerSmoothingUpdatePresetProfileParam`.
  - Parameters: `NVML_POWER_SMOOTHING_PROFILE_PARAM_RAMP_UP_RATE` (mW/s), `..._RAMP_DOWN_RATE` (mW/s), `..._RAMP_DOWN_HYSTERESIS` (ms), `..._PERCENT_TMP_FLOOR` (0-100 %), `..._SECONDARY_POWER_FLOOR` (mW), `..._PRIMARY_FLOOR_ACT_OFFSET` (mW), `..._PRIMARY_FLOOR_ACT_WIN_MULT` and `..._PRIMARY_FLOOR_TAR_WIN_MULT` (0-255). **V.**
- **nvidia-smi documentation** (https://docs.nvidia.com/deploy/nvidia-smi/index.html).
  - Subcommands `nvidia-smi power-smoothing -h` and `nvidia-smi power-profiles -h`.
  - The `-q` output includes: Current TMP / TMP Floor (W), Max/Min % TMP Floor, **HW Lifetime % Remaining**, Ramp Up/Down Rate (mW/s), Ramp Down Hysteresis (ms), Secondary Power Floor (W), Admin Overrides, and **"Energy Storage Power Smoothing" Enabled/Disabled**.
  - "EDPp Multiplier" cannot be configured via NVML or nvidia-smi.
  - The flag syntax itself is not on the page. **V.**
- **Choukse et al., "Power Stabilization for AI Training Datacenters"**, arXiv:2508.14318 (Microsoft, OpenAI, NVIDIA; https://arxiv.org/abs/2508.14318), Sec IV-B.
  - GB200 profile settings: ramp-up/ramp-down rates "in a watts per second format", Minimum Power Floor (MPF), and a stop delay.
  - "maximum MPF of 90% of TDP, and a minimum EDP of 1.1x of TDP", which leaves "at least 20% of the TDP as the dynamic range".
  - GB200 has "a built-in lifetime counter because its durability is limited" (the burner wears).
  - Fig 5 uses a 65 % floor. Fig 6 uses a 90 % floor, giving "10.5%" energy overhead.
  - It recommends rack-level DC energy storage plus GPU smoothing for ramps, plus BESS at larger scale. **P.**
- **Other vendors:** the eeNews Europe and ServeTheHome coverage adds no numbers. STH notes a LITEON GB200 rack at OCP 2024 with "batteries in the power racks", with no capacity given (https://www.servethehome.com/nvidia-starts-to-tackle-gpu-power-smoothing-with-the-nvidia-gb300-nvl72/). **T.** Delta lists a 33 kW BBU shelf with 5.5 kW BBU modules and a "4 minutes backup time after 4 years" claim (https://www.deltaww.com/en-US/products/dc-power-systems/battery-backup-system-33kw). That comes from a search snippet; the page body did not render and it does not name GB300. I found no LITEON or Delta datasheet that gives GB300 capacitor energy, voltage or capacitance.
- **Derived (D), for sizing your capacitor model only:**
  - 65 J x 72 = 4.68 kJ per rack.
  - At 30 % of a 132 kW rack (about 40 kW deviation), that buffers about 0.12 s.
  - A 50 % duty, 1 s period square wave at +/-20 kW needs about 10 kJ per half-cycle, more than 4.68 kJ.
  - So the published 65 J/GPU can only flatten sub-second structure, or else it relies on the GPU floor/cap working alongside it. NVIDIA does not publish the iteration period of the Megatron test, so I cannot reconcile this with the 30 % claim.
  - Vertiv's 150 J/PSU (7.2 kJ for 48 PSUs) is larger than 65 J/GPU. It may include the 20 ms hold-up reserve (5.5 kW x 20 ms = 110 J).

### 3. Training power dynamics at cluster scale

- **Llama 3 Herd of Models** (arXiv:2407.21783, https://arxiv.org/abs/2407.21783), Sec 3.3.4. Training ran on "up to 16K H100 GPUs, each running at 700W TDP". "Tens of thousands of GPUs may increase or decrease power consumption at the same time", due to "checkpointing or collective communications", giving swings "on the order of tens of megawatts". Over a 54-day snapshot the run had 466 interruptions (419 unexpected; GPU issues 58.7 %), and there was a "diurnal 1-2% throughput variation". **P.**
- **Choukse et al. 2025** (above).
  - Comm-phase power "can be close to the idle power". Swings occur "once per second or less, to once every tens of seconds", and can reach "tens of megawatts within a single datacenter". GPUs are ">50%" of provisioned server power.
  - FFT energy "concentrated between 0.2-3 Hz".
  - Utility time-domain spec: ramp-up and ramp-down in MW/s, plus a dynamic power range, but **no numbers**. Frequency spec example: 0.1-20 Hz, capped at 20 % of harmonic energy. A worked example uses a 10 MW range on a 100 MW job (10 %), which "cannot be met with GPU power smoothing today".
  - Resonances: <1 Hz, 1-2.5 Hz, 7->100 Hz. A 2019 forced-oscillation event had a source of about 200 MW.
  - Mitigations: Firefly secondary workload (<5 % overhead, 1 ms telemetry), GB200 smoothing, rack storage, BESS, and a fast telemetry backstop.
  - Checkpoints are named as a cause but not quantified. Fig 1 shows a normalized trace from DGX-H100 racks over about 200 s, with no absolute values. **P.**
- **Patel et al., "Characterizing Power Management Opportunities for LLMs in the Cloud"**, ASPLOS'24 (https://par.nsf.gov/servlets/purl/10505206). A RoBERTa iteration lasts "~1 second", with a small dip mid-iteration and a big dip at sync. The comm phase sits at 75 % / 50 % / 20 % of TDP across models. Production training rows: 97 % peak utilisation, "coordinated swings every few seconds", "up to 37.5% of the provisioned power capacity within 2 seconds", about 3 % headroom. **P.**
- **PNNL-39459, "A Methodology to Evaluate the Grid Reliability Impact of Oscillations Induced by Large Loads"** (June 2026, PNNL + Dominion; https://pnnldoc.pnnl.gov/main/publications/external/technical_reports/PNNL-39459.pdf).
  - Bands: SSO ~5-59 Hz, local effect; electromechanical 0.1-1.5 Hz, wide-area.
  - Table 1 band split: 0.01-0.15 / 0.15-1 / 1-5 / >5 Hz.
  - Its AI load model is bi-periodic: 0.1-1 Hz rest-to-compute plus 5-30 Hz intra-compute, duty 0.5.
  - Test perturbations: 50-100 MW square waves at 0.38 Hz and 1 Hz.
  - It cites Mishra et al. 2025 on "14.7 Hz oscillations emerging from a data center". **P.**
- **NERC Level 2 Alert, "Large Load Interconnection, Study, Commissioning, and Operations"** (9 Sep 2025, https://www.nerc.com/pa/rrm/bpsa/Alerts%20DL/NERC%20Alert%20Level%202%20%20Large%20Loads.pdf).
  - It cites events with "1,000+ MW of unexpected Large Loads output reduction". It recommends "operational load ramp limits ... for normal and Emergency System states", and asks for limits in MW/min.
  - It wants designs that mitigate oscillation interaction with "inter-area modes, sub-regional area modes, local modes, and sub-synchronous unit modes", plus high-resolution DFR monitoring.
  - It sets no numeric limits. **R.**
  - Search results report a later NERC **Level 3** alert (May 2026) on computational loads that asks for min/max MW, PF and ramp rates. I did not read it first-hand.
- **ERCOT Large Computational Load (LCL) power variation limit.**
  - Feb 2026: proposed "10 MW / 5-second" limit.
  - Jun 2026 wording: "The peak-to-peak value of active power variation ... filtered to preserve frequency components from 0.1 Hz to 55.0 Hz, shall not exceed 10 MW over any rolling 5-second interval."
  - Sep 2026 board update: a draft NOGRR "Large Load MW Variation Requirements".
  - Sources: https://www.ercot.com/files/docs/2026/06/19/ERCOT-LCL-Power-Variation-Limit-Discussion_fin.pdf and https://www.ercot.com/files/docs/2026/09/17/10-Interconnection-and-Grid-Analysis-Update-REVISED.pdf. ERCOT returned HTTP 403 to direct fetch, so these quotes come from search-result extracts. Verify them before use. **R (unverified).**
- **Not found anywhere:** published utility ramp limits in MW/s for AI sites (ERCOT's is a variation band, not a ramp rate); measured MW/s ramp rates of real training jobs; quantified checkpoint, job-start or failure-restart power steps for a named cluster; compute-vs-comm power fractions for GB200/GB300 specifically.

### 4. Per-GPU and rack numbers, GB300

- NVIDIA, "Inside NVIDIA Blackwell Ultra: The Chip Powering the AI Factory Era" (https://developer.nvidia.com/blog/inside-nvidia-blackwell-ultra-the-chip-powering-the-ai-factory-era/), Table 2, "Max power (TGP)": Hopper "Up to 700W", Blackwell "Up to 1,200W", Blackwell Ultra "Up to 1,400W". **V.**
- Lenovo LP2357 lists B300 "Total Graphics Power (TGP) 1100W" and Grace 300 W. This conflicts with NVIDIA's figure; it may be a configured TGP rather than the maximum. **V, conflict.**
- Rack figures:
  - HPE GB300 NVL72 datasheet, via flopper.io (https://flopper.io/system/hpe-nvidia-gb300-nvl72/spec-sheet.pdf; original HPE collateral a50009244enw): "132 kW nominal thermal design power, around 155 kW electrical design power at peak", and provisioning busways for 192 kW. Third-party summary of HPE: **T/V.**
  - Supermicro SRS-GB300-NVL72 (https://www.supermicro.com/en/products/system/gpu/48u/srs-gb300-nvl72): 8x 1U 33 kW shelves, 132 kW (search snippet). **V.**
  - Lenovo: 135 kW TDP, 155 kW peak. **V.**
  - NVIDIA itself publishes no GB300 NVL72 rack kW on its product page. A "142 kW" figure appears only on a third-party blog (Spheron); not verified, do not use.
- Idle power per GB300 GPU or rack: **not published.** The closest figure is NVIDIA's "idle ... around 30%" of rack power (800 VDC ecosystem blog). Patel et al. measured A100 comm-phase power at about 20 % of TDP, equal to idle.

## Open questions (nothing published found)

1. GB300 PSU capacitor bank: capacitance, bus voltage it sits on (PFC bulk ~400 V DC is likely, but not documented), usable voltage window, and charge-controller bandwidth / time constant.
2. Whether the 65 J/GPU and Vertiv's 150 J/PSU are the same energy, and how storage is split between hold-up and smoothing.
3. Default and allowed ranges for ramp-up/ramp-down rate (mW/s), floors, and hysteresis on GB300. Whether the GB300 MPF ceiling is still 90 % of TDP.
4. The iteration period and swing depth of NVIDIA's Megatron test behind the 30 % claim (needed to calibrate the storage model).
5. 5.5 kW PSU efficiency curve at 10/20/50/100 % load, and whether it is Titanium-certified.
6. GB300 per-GPU idle power, and Grace + switch-tray baseline power per rack.
7. Measured MW/s ramp rates for job start, stop, checkpoint and crash at a named GB200/GB300 site.
8. Final ERCOT NOGRR number/status and exact applicability threshold; text of NERC Level 3 alert (May 2026).
9. Public URL for the DGX SuperPOD GB300 reference architecture (a local copy was used).
10. Kyber / 800 VDC sidecar storage sizing (J per GPU or kWh per rack): NVIDIA says only "stay tuned".
