# rd110-40mw: four RD110 blocks, 40 MW of GB300 NVL72

A 40 MW site built from four copies of Schneider Electric's public Reference Design 110 ("10 MW GB300"), carried
through every sd-dc tool. The electrical model, the rack layout and the power simulation are all built from the same
block, so a figure in one can be traced to the others.

| | Where | What |
|---|---|---|
| Electrical model | IndustroML `examples/models/rd110_40mw.yaml`, from `examples/tools/make_rd110_40mw.py` | 1,193 assets, 1,480 cables: four RD110 blocks as read from the one-line, plus an 110/11 kV intake |
| Single line diagrams | IndustroML `examples/outputs/drawings/rd110_40mw/` | 9 sheets (DXF, PDF, PNG): the intake and 11 kV board, then each block's IT room and mechanical plant |
| Rack layout | [`layout/`](layout/README.md) | dcforge: 4 halls × 48 GB300 NVL72 racks (13,824 GPUs), with `racks.json` for the simulation |
| Simulation | `power-sim`, simulation `site-40mw` (`viewer/site.html`) | a year at TAS1 spot prices and against Tasmanian frequency, and the training job's swing at site scale |

Nothing here describes a real site. RD110 is a public reference design; the 110 kV connection, the 11 kV board and the
operating assumptions are invented for review, and each is marked as an assumption where it is used.

## The site

| | Per block | Site | Basis |
|---|---|---|---|
| GB300 NVL72 racks | 48 | 192 | RD110 one-line, 6 rack groups of 8 AI + 8 network racks |
| AI rack design load | 6,816 kW | 27,264 kW | 142 kW per rack (RD110; NVIDIA Enterprise RA NVL72) |
| IT design load (dcforge) | 7,716 kW | 30,863 kW | adds dcforge's network, storage and management racks |
| UPS | 12 × 1 MW Galaxy VXL, lineups A–D | 48 MW | RD110 one-line |
| 11/0.4 kV transformers | 4 × 3,150 kVA IT, 2 × 2,500 kVA mechanical | 24 | RD110 (Paris); primaries changed from 10 kV to 11 kV |
| Generators | 4 × 3,000 kW IT, 2 × 2,000 kW mechanical | 24 | RD110 one-line |
| 110/11 kV transformers | – | 2 × 60 MVA, each carrying the whole site | assumption |
| 11 kV board | – | sections A and B, 3,150 A, 31.5 kA, normally open bus coupler | assumption |

The 11 kV board's section A feeds every block's TX-A, TX-C and MECH-TX-A; section B feeds TX-B, TX-D and MECH-TX-B. So
RD110's A/B split carries through to the two grid transformers, and losing either one leaves every block with two of
its four IT lineups.

## Open items

1. The 110 kV connection, transformer impedances and 11 kV fault level are placeholders. They need a connection
   enquiry and a fault study.
2. The 11 kV feeder cables (3c 95 mm² Cu, 200 m) are not routed. Lengths are assumed.
3. RD110's battery autonomy is not on the one-line. The simulation assumes 5 minutes at rated load.
4. dcforge sizes 43 network, storage and management racks per hall against RD110's 48 network racks. See
   [`layout/README.md`](layout/README.md) for this and the other catalogue gaps.
