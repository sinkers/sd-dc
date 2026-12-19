# Schneider Galaxy VXL (500–1250 kW): what can be read, set or triggered over Modbus

Researched 2026-12-18. All register numbers below are copied from Schneider's published register map. None are inferred.

## Answer

On the Galaxy VXL, Modbus is almost entirely a **read-only monitoring interface**. There is one exception: a small, authenticated "Protected Modbus" block (registers 57344–57433). It lets an external system:

- turn **Peak Shaving** on and off and tune it: grid-draw cap %, minimum battery state of charge %, and charge-while-shaving on or off;
- request **DER / Fast Frequency Reserve** participation, which hands the load to the battery, and set the **DER ramp-in time** that applies afterwards.

Schneider must enable both features at commissioning. Writes are accepted only after a key exchange.

The register map lists **no** Modbus registers for any of these:

- start or stop the inverter;
- transfer to or from bypass;
- battery test or runtime calibration;
- eConversion / ECO on or off;
- charger mode;
- input current limit;
- AI-load power smoothing or Fault Ride-Through settings.

They are done from the 10-inch display, and some only by Schneider service. Many of the matching *settings* can be read over Modbus (ramp-in timer, charge rate, charge capacity, slew rate, parallel config, battery test schedule), and every operating mode can be read, including eConversion, ECO, battery test and SPoT.

Modbus TCP and Modbus RTU are both supported through the integrated NMC (NMC4), plus an optional second NMC.

The documents found cover only the 380/400/415 V IEC VXL. I found **no 480 V VXL** register map, manual or specification sheet. In the US, the 480 V platform appears to be Galaxy VX (UL).

## Sources (all Schneider Electric; downloaded and text-extracted)

| Key | Document | Number / revision | URL |
|---|---|---|---|
| **MAP** | Modbus Register Map: Galaxy VXL 500-1250 kW (400V) (NMC4) | TME61060**E**, July 2026; "compatible with firmware version 29.4.0 and higher". (Search listings still show rev B, Aug 2025, file TME61060B-EN.pdf. The file served today is rev E.) | https://www.se.com/ww/en/download/document/SPD_SNAI-NMCGVXLMODMAP_EN (direct: https://download.schneider-electric.com/files?p_Doc_Ref=SPD_SNAI-NMCGVXLMODMAP_EN) |
| **OPS** | Galaxy VXL 500-1250 kW UPS 380/400/415 V (IEC) Operation | 990-55222E (8/2026) | https://download.schneider-electric.com/files?p_Doc_Ref=990-55222_EN (older rev C: https://www.productinfo.schneider-electric.com/galaxyvxl_iec/990-55222-galaxy-vxl-operation/English/990-55222C_EN.pdf) |
| **SPEC** | Galaxy VXL 500-1250 kW UPS 380/400/415 V (IEC) Technical Specifications | 990-55333E (6/2026) | https://download.schneider-electric.com/files?p_Doc_Ref=990-55333_EN |
| **APPN** | Galaxy UPS AI Load Tolerant Application Note (VX, VL, VXL) | 998-24007150 (2025) | https://www.se.com/ww/en/download/document/GALAXY_AILOADTOLERNT_APPN_EN |
| **EGUIDE** | Powering the AI revolution with AI-tolerant UPS infrastructure (eGuide) | GALAXY_AILOADTOLERNT_EGUIDE_EN (Oct 2026) | https://www.se.com/ww/en/download/document/GALAXY_AILOADTOLERNT_EGUIDE_EN |
| **VXMAP** | NMC4 Modbus Register Map: Galaxy VX (3:3 250–1500 kW) | 990-5915F (12/2025) | https://www.se.com/us/en/download/document/SPD_CDIG_GalaxyVX-MM-EN |
| **VXOPS** | Galaxy VX UPS Operation (UL) | 990-5452N (7/2025) | https://www.productinfo.schneider-electric.com/galaxyvx_ul/5b69ada2313cae0001704e8d/990-5452F%20Galaxy%20VX%20Operation/English/990-5452N_EN.pdf |
| **VLMAP** | Modbus Register Map: Galaxy VL 200-500 kW | 990-6447 (2020) | https://www.se.com/ww/en/download/document/Modbus_Register_Map_Galaxy_VL |

Protocol facts, from the notes in MAP:

- "Function code 3 is supported." "Function code 16 is supported for writing the registers."
- "Modbus serial RTU and Modbus TCP are supported."
- Registers are big-endian, 32-bit values have the high word first, and addresses are 0-based (address 0 = 40001).

OPS p.50–51 adds:

- RTU settings: 2400–38400 baud, parity, stop bits, ID 1–247. RTU and BACnet MS/TP cannot both be enabled.
- TCP settings: port 502 or 5000–32768.
- Each setting can be made for the integrated NMC and the optional NMC.

**Legend:**

- **(a)** confirmed over Modbus, with register evidence.
- **(b)** the feature exists on the UPS, but the documents set it only from the display or by Schneider service; no Modbus register was found.
- **(c)** marketed, but not found in the technical documents.

"Read" means the setting or value can be seen over Modbus. "Write" and "command" mean an RW register exists.

## Feature map

### Operating modes and commands

| Feature | What it does | Modbus | Evidence + source |
|---|---|---|---|
| Operating mode (UPS and system) | Reports the current mode | **(a) Read** | Reg **5892** "present operation mode of the UPS": 0 initialize … 2 battery, 3 normal, 4 forced static bypass, 5 requested static bypass, 6 maintenance bypass, 7 emergency static bypass, 8 inverter standby, 9 static bypass standby, 10 battery test, 11–13 inverter/charger/battery SPoT, 14 eConversion, 15 ECO. Reg **5891** gives the system mode (0 off … 6 eConversion, 7 ECO). Both are mirrored at **57416/57417**. Mode bits are also in regs 1, 5, 6. (MAP) |
| Double conversion / eConversion / ECO selection | Chooses Disable, ECO or eConversion; harmonics compensator; transfer-loop duration of 10 s / 10 / 30 / 60 min; schedule | **(b)** Read-only status, no write | OPS p.35: "Tap Configuration > High efficiency. Select the High efficiency mode: Disable, ECO mode, eConversion." OPS: "ECO mode must be enabled by service before it is available." MAP has read-only status bits only: reg 8 bit 8 "UPS output load is too low to allow eConversion", bit 12 "power factor is too low", bit 14 "High efficiency mode disabled by system", bit 15 "…bypass UTHD above limit"; reg 18 bit 2 "High efficiency mode disabled [from a dry contact input]". Reg 4218 is the cumulative time in eConversion. |
| Disable high-efficiency mode remotely | Forces the UPS out of ECO/eConversion | **(b)** Dry-contact input, not Modbus | OPS p.40, input-contact function "High efficiency mode is disabled: If this input is activated, the UPS is prevented from entering high efficiency mode (ECO mode and eConversion mode) or will exit any active high efficiency mode." |
| Transfer to / from static bypass | Requested bypass transfer | **(b)** Not found in MAP | OPS p.17 menu: "Control > Operation mode > Transfer to bypass operation / Transfer to normal operation" (administrator login). MAP has status only (reg 5, bit 4 "Requested static bypass"; reg 18 bit 1 "UPS locked in static bypass mode" dry contact). |
| Inverter on / off | Starts or stops the inverter | **(b)** Not found | OPS p.17: "Control > Inverter > Inverter on / Inverter off". MAP: reg 7 bit 7 "Inverter is off due to a request by the user" (status). |
| Battery self-test | Tests the batteries by capacity (~10% discharge) or by voltage/time | **(b)** Command not found; **(a)** schedule and status are Read | OPS p.72 lists the prerequisites: >50% charged, >4 min runtime, bypass available, normal/eConversion/ECO mode. MAP Read registers: **8212** auto-test interval (never or 1–52 weeks), **8213** start time (s), **8215** day, **5643** self-test status (running / aborted / completed), **5644** battery health result (OK / weak / poor). |
| Runtime calibration | Discharges to low-DC warning to calibrate the runtime estimate | **(b)** Not found | OPS p.71: "the UPS transfers to battery operation and the batteries are discharged to the low DC warning level." The menu is Maintenance > Runtime calibration. The MAP shows only mode 10 "battery test" in reg 5892. |
| Charger mode (float / boost / equalize) | Manual charger mode | **(b)** Command not found; **(a)** state is Read | OPS p.17: "Control > Charger – Float / Boost / Equalization". MAP **5632** charger condition (float, boost, cyclic resting, not charging, equalization, test, cyclic float). **5645** gives resting / charging / discharging. |
| Battery SPoT test | Self power test of the battery path | **(b)** | OPS Maintenance menu "Battery SPoT mode". MAP reg 5892 values 11–13 (Read). |
| Forced battery operation ("Prioritize battery operation when input contact is activated") | Takes the load off the grid on a contact signal | **(b)** Dry contact; status is Read | OPS p.36: "the UPS will transfer to battery operation on an input contact signal … only configurable by Schneider Electric Service Representatives." MAP reg 9 bit 3 "UPS forced to battery operation"; reg 18 bit 8 "Force to battery operation – input contact activated". |
| Delayed transfer from battery to normal | Holds the load on battery after mains returns | **(b)** Dry contact (Schneider-configured); status is Read | OPS p.41 input-contact function. MAP reg 9 bit 9 "Delayed transfer from battery to normal operation is active". |
| Autostart of inverter after outage | Restarts automatically when input returns | **(a) Read** / **(b)** set at the display | MAP **8201** (enabled / disabled). OPS p.28: "not allowed in a parallel system." |

### Grid interaction and load handling

| Feature | What it does | Modbus | Evidence + source |
|---|---|---|---|
| **Peak Shaving** ("Software Defined Power") | Limits power drawn from the grid; the battery supplies the rest | **(a) Write / command (protected)** | MAP block "Peak Shaving", detailed below: **57380** RW "Activate Peak Shaving mode via Modbus" (0/1); **57381** RW "maximum allowed power to be drawn from the utility grid in Peak Shaving mode" (%); **57382** RW "how much energy must be available in the battery (state of charge) for Peak Shaving mode to be active" (%); **57383** RW "enable and disable battery charging when in Peak Shaving mode"; **57377** RO enable flag. OPS p.37: "must be enabled locally by Schneider Electric … but it must be controlled via a remote software application … connected through protected write for Modbus." |
| **DER / Fast Frequency Reserve (FFR)** | An external controller orders a transfer to battery on an under-frequency event, then ramps the load back onto the grid | **(a) Write (protected)** + Read | MAP block "DER": **57430** RW "DER box requests the dispatchable UPS as participant"; **57432** RW "input ramp-in time used in DER mode" (s); **57433** RW "Random alive number from DER box" (heartbeat); **57403** RO DER mode (0 Disable, 1 "FFR mode1"); **57402** RO UPS ready to participate; **57419** RO UPS alive feedback. Reg 9 bit 7 alarm "DER box communication lost". OPS p.38: the external system requests "transfer from double conversion operation to battery operation when a frequency drop is detected on the grid … then ramp in the load to the power grid. The UPS system must be installed in an fast frequency reserve (FFR) setup." |
| **AI load power smoothing** | Limits the rate of change of UPS input current; the battery buffers | **(b)** Settings not in MAP; **(a)** one alarm bit is Read | OPS p.44–45: modes Never / Always / "Active when supplied by generator"; ramp-up and ramp-down rates; target SoC; smoothing charge rate. Numbers are in the next section. Supported only in 4-wire installations. MAP reg 9 bit 11 "AI load smoothing capability limited" (Read). |
| Fault Ride-Through (HVRT / LVRT / PFAPR) | Stays connected through voltage sags and swells | **(b)** Not in MAP | OPS p.46–47: the only user setting is "Post-fault active power recovery when on generator". HVRT can be switched only by service. Not supported in eConversion or ECO. |
| Input current limit ("customized input current limit") | Caps input current in inverter operation, with a separate cap on generator | **(b)** Service-only setting; **(a)** alarm bits are Read | OPS p.29: "Enable customized input current limit … This feature can only be enabled and configured by Schneider Electric service." Separate values for "Maximum input current limit in inverter operation (A)" and "…while on generator (A)". MAP reg 11 bit 12 "Static bypass operation due to customized input current limit"; bit 13 "Customized input current limit is lower than minimum allowed level". Reg 8 bit 13 "PFC AC current limitation threshold lowered due to high temperature". |
| Power walk-in / ramp-in | Gradual transfer of load from battery back to mains | **(a) Read** (normal); **(a) Write** in DER mode only | MAP **8194** RO "Ramp in timer for input current limitation during transfer from battery to normal operation" (s). The DER-mode ramp-in is RW at **57432**. SPEC: "Ramp-in: Programmable and adaptive: 1-300 seconds". |
| Generator mode | Genset indication changes charger and smoothing behaviour | **(b)** Dry contact; **(a)** status is Read | OPS p.40 input contact "Genset is supplying the UPS". OPS p.33 "Battery charge power during genset supply … 0% … 10%, 25%, 50%, 75%, or 100%". MAP reg 17 bit 10 "Genset is supplying the UPS" (Read). |
| Overload threshold / load warning | User threshold for the overload alarm | **(a) Read** / **(b)** set at the display | MAP **8202** "user-defined threshold for output overload status" (%, ÷10). Alarm reg 12 bits 2–6 and 9 cover overload, overload above 100% within the continuous range, and the warning level. |
| 112% continuous overload | Higher continuous rating | **(b)** | SPEC footnote: "112% continuous overload in normal operation … Contact Schneider Electric to enable this function." |

### Battery, charging and sync settings

| Feature | What it does | Modbus | Evidence + source |
|---|---|---|---|
| Battery charge rate / charge capacity | Caps charger power | **(a) Read** / **(b)** set at the display | MAP **8204** "Setting for charge current rate by user" (÷100, so a C-rate) and **8220** "charging capacity based on system kW rating" (%). OPS p.33 "Charge capacity (%) – Set the maximum charge capacity in percentage of the UPS nominal power rating." Reg 3 bit 13 alarm "Battery charge power is reduced". |
| Charger autoboost / cyclic charge / deep discharge / battery type | Charger policy | **(a) Read** / **(b)** service | MAP **8203** autoboost, **8205** auto-cyclic, **8208** deep discharge allowed, **8211** battery solution (including Li-ion SKUs), **8228** chemistry (VRLA / vented / Li-ion / NiCd), **8196** storage type (battery / flywheel / ultracap). OPS p.33: "Only configurable by Schneider Electric Service." |
| Battery temperature thresholds | Alarm thresholds | **(a) Read** | MAP **8209** minimum and **8210** maximum (°C, ÷10). |
| Synchronisation / slew rate | Inverter tracking rate to bypass | **(a) Read** / **(b)** | MAP **8217** slew rate 0.25 / 0.5 / 1 / 2 / 4 / 6 Hz/s. **8198** output frequency and tolerance (50/60 Hz ±1/±3/±10). **8219** "break duration … when shifting to an asynchronous bypass" (ms). Alarms: reg 5 bits 1–2 (free running, out of phase); reg 11 bits 4–8 (external sync). SPEC: "External synchronization: Yes". |
| Output voltage / compensation | Nominal voltage, cable and transformer compensation | **(a) Read** / **(b)** | MAP **8192** voltage enum (380 / 400 / 415 / 480 / … V). **8197** voltage compensation (%). **8218** transformer drop compensation (%). **8200** voltage tolerance (%). OPS p.31 gives the ranges: ±3% and 0–3%. |

### Parallel system, Live Swap and monitoring

| Feature | What it does | Modbus | Evidence + source |
|---|---|---|---|
| Parallel system settings | Unit number, units present, redundancy, minimum units to start | **(a) Read** / **(b)** | MAP **8222** parallel UPS number, **8223** units present (bits for units 1–5), **8224** N+0 / N+1, **8225** minimum units for autostart, **8226** enough UPSs for inverter. Alarms in reg 13 (PBUS lost, redundancy lost, mixed operation mode, firmware mismatch). OPS: "up to 4 UPSs in parallel for capacity and up to 4+1 … for redundancy". |
| Live Swap | Power-module hot insertion and removal in any mode | **(b)** Physical procedure; module **status** is Read | OPS p.77: "designed and evaluated for power module insertion and removal in any operation mode: Live Swap." MAP reg 14 (power module inoperable / overheated / fan / disabled); reg 7 bit 3 "Available UPS power lower than configured"; reg 8 bit 7 "Internal power module redundancy lost". |
| Measurements: output per phase | kVA, A, crest factor, PF, kW, V (L-N and L-L), frequency, totals, energy, neutral current | **(a) Read** | MAP regs **4864–4894**: kVA ÷10, A ÷10, PF ÷100, kW ÷10, V ÷10, L-L V ÷100, Hz ÷10, kWh UINT32 ÷10. Reg **4889** gives output % of available current. Regs **6150–6155** give alternative scaling (A ×1, % load). |
| Measurements: input per phase | kVA, A, PF, kW, V, L-L V, Hz, totals, kWh | **(a) Read** | MAP **5120–5141**; also **6144–6146**. |
| Measurements: bypass per phase | kVA, A, PF, kW, V, L-L V, Hz | **(a) Read** | MAP **5376–5396**. Note 14: valid only when "Transfer to Static Bypass feature" is enabled. |
| Measurements: battery | Temperature, DC kW, breaker state, runtime, recharge time, SoC, V, I, Ah | **(a) Read** | MAP **5633** temperature (÷10 °C), **5634** DC kW (INT16, 1 kW resolution), **5636** runtime (s, UINT32), **5638** recharge time (s), **5640** SoC %, **5641** V (÷10), **5642** I (INT16, 1 A; + = charging), **5646** Ah. The DER block repeats these at finer resolution: **57401** DC kW ÷10, **57410** I ÷10. |
| Efficiency | — | **(a)** indirectly | No efficiency register. Derive it from input kW (5140) and output kW (4891 / 6155). SPEC efficiency at 1250 kW, 400 V, 100% load: 96.9% normal, 99.5% ECO, 99.4% eConversion, 96.0% battery. |
| Alarms / status | About 20 alarm words | **(a) Read** | MAP regs **1–23** (bypass, energy storage, general, input, output, parallel, power module, SBS, switchgear, SLC/UC, network/environment) and **4608** summary alarm level. **5888** breaker states (UIB / UOB / SSIB / MBB / SIB / LBB). **5889** firmware update state. **5894** ambient temperature. **6400–6401** external sensor. **4208–4224** statistics timers. |

## Protected Modbus write block (all RW registers in MAP TME61060E)

Only eight registers in the whole map are RW. Every other register is RO.

| Address (dec / hex / Modicon) | RW/RO | Data point | Type / values |
|---|---|---|---|
| 57344 / 0xE000 / 97345 | RO | "Exchange Key for Protected Modbus writes for Software Defined Power (SDP) Peak Shaving" | 4 × UINT16 |
| **57360 / 0xE010 / 97361** | **RW** | "Authentication code for Protected Modbus writes for Software Defined Power (SDP) Peak Shaving" | 4 × UINT16 |
| 57376 / 0xE020 / 97377 | RO | "System status of the Software Defined Power (SDP) Protected Modbus system" | 0 Inactive, 1 Active, 4 Hold Maintenance |
| 57377 / 0xE021 / 97378 | RO | "Setting to enable Peak Shaving function" | 0 disabled / 1 enabled |
| **57380 / 0xE024 / 97381** | **RW** | "Activate Peak Shaving mode via Modbus" | 0 Disable / 1 Enable |
| **57381 / 0xE025 / 97382** | **RW** | "maximum allowed power to be drawn from the utility grid in Peak Shaving mode" | UINT16, % |
| **57382 / 0xE026 / 97383** | **RW** | "how much energy must be available in the battery (state of charge) for Peak Shaving mode to be active" | UINT16, % |
| **57383 / 0xE027 / 97384** | **RW** | "enable and disable battery charging when in Peak Shaving mode" | 0 / 1 |
| 57400 / 0xE038 | RO | DER Modbus release version | UINT16 |
| 57401–57417 | RO | DER telemetry: battery DC kW (÷10), ready-to-participate, DER mode (0 Disable / 1 FFR mode1), runtime, SoC, battery temperature, input kW, battery V, battery I (÷10), output kW, input and output kWh, UPS and system mode | various |
| 57419 / 0xE04B | RO | "Feedback alive number from UPS" | UINT16 |
| **57430 / 0xE056 / 97431** | **RW** | "DER box requests the dispatchable UPS as participant" | 0 / 1 (enum labels in the map read "State is OK / not OK") |
| **57432 / 0xE058 / 97433** | **RW** | "Configure the value of the input ramp-in time used in DER mode" | UINT16, s |
| **57433 / 0xE059 / 97434** | **RW** | "Random alive number from DER box to indicate DER box is alive" | UINT16 |

OPS p.37 describes the handshake. Protected Modbus is "an encrypted bi-directional handshake protocol using exchange keys and authentication codes". Pre-shared keys are viewed or regenerated at the display under Configuration > Grid interactive UPS > Protected Modbus. Neither the map nor the manual documents the algorithm itself, and it would have to be reproduced in a simulator.

## Grid / energy-storage and load-handling features: published numbers

**AI load power smoothing** (OPS 990-55222E p.44–45; firmware feature, display-configured):

- Purpose: "limits the rate of change of UPS input current to the grid … by using the battery as an energy buffer".
- Modes: Never active / Always active / Active when supplied by generator. It can be set to stop when runtime falls below the Low-runtime-warning threshold.
- Ramp-up rate and ramp-down rate are set separately. Each is "% of UPS kW rating per second". The choices are 0.5, 0.6, 0.7, 0.8, 0.9 and 1–20 %/s in 1% steps. **Default 10 %/s.** At 1250 kW that is a range of 6.25–250 kW/s, with a default of 125 kW/s.
- Target SoC is 40–90%, **default 85%**.
- Smoothing charge-current rate is 0.1–10.0 C, **default 0.8 C**.
- "Power smoothing level" is fixed at 100%, which means it acts on any load variation.
- It is not available at the same time as eConversion (EGUIDE footnote: "FRT and power smoothing are not available concurrently with eConversion").
- It is supported only in 4-wire installations.

**AI-load tolerance** (APPN 998-24007150; VX, VL and VXL):

- Load crest factor up to 3.
- 110% steady-state continuous overload in double conversion.
- "'Instantaneous' load step rated from 0% up to 100% load without loading the battery".
- 150% for 1 min.

The peak zones, defined with T0 = 100 ms, are:

| Zone | Peak load | Behaviour | Battery chemistry |
|---|---|---|---|
| Level 1 | 100–110% | No battery use | Li-ion or VRLA |
| Level 2 | 111–123% | "incidental use of batteries" | Li-ion |
| Level 3 | 124–150% | "PFC input stage power limit capped at 123%", so the battery makes up the difference | Li-ion |
| Above 150% | — | "on the limit of transferring to bypass" | — |

- In eConversion, peaks are supported only up to 100%. Above that the UPS "will exit eConversion and change to double conversion mode without any interruptions".
- Per-UPS peak with N+1 redundancy, for Level 1 / Level 2 / Level 3: 4+1 gives 88 / 98 / 120%; 2+1 gives 73 / 82 / 100%.
- Lead-acid "in general is not recommended" for repetitive peak support.

**Overload** (SPEC, all ratings):

- Normal operation: 150% for 1 min, 125% for 10 min, 112% continuous (the 112% must be enabled by Schneider).
- Battery operation: 110% for 1 min.
- Bypass: 150% for 1 min, 125% for 10 min, 110% continuous.

**Input current limit and walk-in** (SPEC):

- Ramp-in is "Programmable and adaptive: 1-300 seconds".
- Input current limitation at 380 / 400 / 415 V:

| Rating | Input current limitation (A) |
|---|---|
| 500 kW | 951 / 931 / 898 |
| 600 kW and 625 kW | 1189 / 1163 / 1122 |
| 750 kW | 1426 / 1396 / 1347 |
| 875 kW | 1664 / 1628 / 1571 |
| 1000 kW | 1902 / 1861 / 1796 |
| 1125 kW | 2139 / 2094 / 2020 |
| 1250 kW | 2377 / 2326 / 2244 |

- Input voltage window: EGUIDE gives ±15%. At 1000 kW, 400 V, the window at 100% load is 340–460 V.
- Input frequency: 40–70 Hz.

**Battery charging** (SPEC):

- Charging power as a % of output power at 400/415 V: 40% at 0–80% load, falling to 20% at 100% load. At 380 V it falls to 15%.
- Maximum charging power and maximum charge current, at 400 V:

| Rating | Max charging power at 0% load | Max charging power at 100% load | Max charge current |
|---|---|---|---|
| 500 kW | 200 kW | 100 kW | 420 A |
| 750 kW | 300 kW | 150 kW | 630 A |
| 1000 kW | 400 kW | 200 kW | 840 A |
| 1250 kW | 500 kW | 250 kW | 1050 A |

- Genset charge-power reduction: 0 / 10 / 25 / 50 / 75 / 100% (OPS p.33).

**Fault Ride-Through** (OPS p.46–47):

| Grid voltage | Behaviour |
|---|---|
| > 120% | Not required to ride through; transfers to battery |
| HVRT: up to 1.2 pu at 400 V (1.15 pu at 380/415 V) | Continuous |
| LVRT: 85–100% | Continuous |
| LVRT: 50–85% | Continuous, in mixed mode (draws battery current if needed) |
| LVRT: 15–50% | 1.5 s, all power from battery |
| LVRT: 0–15% | 0.25 s, then transfers to battery and disconnects |

- Post-fault active power recovery: full grid draw "within 0.3 seconds". If disabled on generator, the standard ramp-in is used.
- RoCoF of 2–5 Hz/s is "within the capabilities of the UPS".
- FRT is not supported in eConversion or ECO.

**Peak shaving / DER**:

- Published *numbers* found: none. No grid-draw cap ranges, response times or FFR activation times were found.
- The DER participation conditions (OPS p.38) are:
  - DER mode is enabled.
  - The genset contact is not active.
  - The battery is operable.
  - The UPS is in inverter, eConversion or ECO mode.
  - SoC is above the configured minimum.
  - The output is not overloaded.
  - The link to the external controller is active.
  - A participation-allowed command is active.
  - No input-contact timeout has occurred.
- EGUIDE describes FFR as disconnecting "the data center from the grid for up to 30 seconds".

**Marketing-only items (c)**:

- A Galaxy VX brochure (998-22339634, as seen in search results; the PDF itself returned 404 on download) mentions "dispatching stored battery capacity or deploying fast frequency reserve".
- The Schneider blog ("The new power dynamic: AI data centers begin at the UPS", July 2026) refers to "future features such as AI load smoothing and FRT". The OPS rev E now documents both, so for VXL they are documented features rather than marketing only.
- No source mentions a continuous grid-frequency *regulation* (droop) mode or a reactive-power / VAR service. Only switching to battery on command (FFR / DER) and peak shaving are documented.

## Platform notes: Galaxy VX and Galaxy VL

- **Galaxy VX** (NMC4 map 990-5915F, 12/2025; 250–1500 kW, also covers 480 V UL):
  - Read-only. FC 3 and 4; no RW registers and no peak-shaving or DER block.
  - It has similar status, alarm and measurement content, including eConversion / ECO mode enums and a genset dry-contact bit.
  - The VX operation manual 990-5452N p.30 has the same "Peak shaving … must be controlled via a remote software application" text under "Software Defined Power", plus "Distributed Energy Reserve" controlled by "an external controller that monitors the grid frequency". So the VX may have a separate SDP Modbus interface that the NMC4 map does not show.
- **Galaxy VL** (map 990-6447, 2020): read-only, FC 3, no write block. A newer VL map may exist; I did not check for one.

## Open questions

1. **480 V VXL**: no 480 V / UL VXL register map, operation manual or specification sheet was found. The VXL map enum 8192 includes "480VAC PhPh", but every VXL document found is 380/400/415 V (IEC). Confirm with Schneider whether a 480 V VXL exists, or whether the US offer is Galaxy VX (UL) / Galaxy VL.
2. **Protected Modbus handshake**: the key-exchange and authentication-code algorithm behind registers 57344 and 57360 is not published. Is there a Schneider integration guide for "Software Defined Power" or the "DER box"?
3. **Peak shaving / DER timing**: what are the response time from a write to 57380 or 57430 to the UPS actually shedding grid load, the granularity and range of the grid-draw cap (57381), and the heartbeat (57433) timeout?
4. **Revision drift**: the map is rev E (Jul 2026, FW ≥ 29.4.0); search listings show rev B (Aug 2025). Which revision first added the peak-shaving, DER and "AI load smoothing capability limited" registers, and which firmware is needed?
5. **Commands over Modbus**: none are listed (inverter on/off, bypass transfer, battery test, runtime calibration, mode change). Can these be done over the NMC4 web UI, SNMP or the EcoStruxure IT / Network Management Card REST interface? These were not researched here.
6. **AI power smoothing, FRT and customized input current limit**: will these settings ever be exposed over Modbus? Today only the alarm bits are (reg 9 bit 11; reg 11 bits 12–13).
7. **Input current limit on generator**: OPS lists a separate cap but gives no default and no range. The value is service-set.
8. **DER enum labels**: the "State is OK / not OK" labels on RW register 57430 look like a copy-paste in the map. Confirm the actual semantics (presumably 0/1 = not requested / requested).
9. **Scaling quirks**: map notes 13 and 15 say that scaling for some registers differs from GVS/GPX and from older firmware (≤15.36.x). Simulators should match firmware ≥ 29.4.0.
10. **Battery current resolution**: reg 5642 has 1 A resolution and reg 57410 has 0.1 A. Is 57410 readable without DER mode enabled?
