# SD-DC as a service: brief in, design package out

Status: proposal, 4 Dec 2026. `PLAN.md` §1a makes each tool a service; this document is the layer above: one job
that takes a site and broad requirements and returns a complete, checked design package. Nothing here is built
beyond what the "Exists" column says.

## 1. The job

**Input:** a brief in the `sd-dc/brief@1` shape (`reference-sites/*.brief.json`): site boundary and entries,
climate, grid connection, IT load by hall and rack type, power and cooling requirements, phasing, targets,
standards.

**Output:** a design package, every item traceable to the brief and to the checks run on it:

| Deliverable | Form |
|---|---|
| Design basis and specification | Markdown/PDF, generated from the model, every figure with source and grade |
| Calculation register and test report | every check run, its inputs, result and pass/fail (`CALCS.md` style) |
| Site layout and yard plant | plan sheets (DXF/PDF), layout JSON, rule report |
| Electrical: single line, cable schedules, feeder sizing | DXF/PDF SLD, CSV schedules, sizing results to AS/NZS 3008.1.1 |
| Mechanical: P&ID, pipe sizing, plant schedule | DXF/PDF P&ID, CSV schedules |
| Hourly energy, PUE, water, peak demand | cooling-sim results, workbook |
| Hall thermal check | twin / CFD results per hall type |
| 3D model | FreeCAD, STEP, glTF |
| Construction drawing set | sheet set with title blocks and a drawing register |
| Construction staging | stage plans, sequence, 4D view, per-phase energisation |

## 2. One model in the middle

Every stage reads from and writes back to one IndustroML model, with provenance on what it wrote. The model, not a
conversation, holds the state, so a job can stop and resume at any stage, and an agent can be cut off mid-turn
without losing work.

- **Ontology** (being merged into IndustroML now): what must connect to what, at what multiplicity, per domain.
  Generates the connections and checks them.
- **Catalogue**: equipment types with ratings and geometry (`PLAN.md` §0.1).
- **Geometry**: poses and extents on assets, polylines on routes (IndustroML's next gap to close).

## 3. Pipeline

| # | Stage | Tool(s) | Exists | Gap |
|---|---|---|---|---|
| 0 | Intake: validate brief, climate file, site boundary | `reference-sites` briefs | briefs (3) | brief JSON Schema; real climate and boundary import |
| 1 | Concept sizing: lineups, plant counts, grid and water check | `cooling-sim` (size), `power-sim` | cooling-sim in build | electrical lineup sizer (IT → transformers, generators, UPS) |
| 2 | Model: instantiate assets and connections from brief + ontology + catalogue | IndustroML | schema, validator, ontology (in build) | brief → model generator |
| 3 | Site layout: yard plant, roads, setbacks, clearances | `site-placement` | yes, search + 14 rule types | multi-building campus; reads unit counts from stage 1 |
| 4 | Hall layout: rows, containment, CDUs, fan walls | — | digital-twin example hall generator only | a hall layout engine (`PLAN.md` §2) |
| 5 | Routing and sizing: feeders, trays, pipes | `cable-sizing`, `trays`, `cable-tray-ezystrut`, `piping` | yes (services with REST + MCP) | batch from the model; routes written back as polylines |
| 6 | Simulation and validation | `cooling-sim`, `liquid-twin`, `digital-twin`, `cfd-cabinet-cooling`, `power-sim` | yes, per tool | driven from the model, not hand inputs |
| 7 | Geometry: compile model → 3D | FreeCAD (headless `freecadcmd`), `model-review` export | export of existing models | IndustroML + catalogue → FreeCAD compiler |
| 8 | Drawings | `plans` (DXF sheets), IndustroML `drawings/` (SLD, P&ID) | yes, separately | one sheet set, numbering and register from config |
| 9 | Staging | construction-sequence skill, `flythrough` | skill on an unpushed local branch | per-phase plans from `phasing` in the brief |
| 10 | Package and report | — | — | assembler: spec, calc register, drawing register, model files |

## 4. Service shape

```
 agent / chat UI ──MCP──▶ orchestrator ──HTTP──▶ tool services (cable-sizing, piping, trays, cooling-sim, ...)
       ▲                    │   │                        │
       │                    │   └──queue──▶ FreeCAD workers (freecadcmd), CFD on EC2 batch
       └── job status ◀─────┤                            │
                            ▼                            ▼
                   IndustroML model + artefact store (object storage, keyed by job and content hash)
```

- **Orchestrator**: `POST /jobs {brief}` returns a job id; stages run as a DAG; `GET /jobs/<id>` returns stage
  state, checks and artefacts. Every stage is deterministic for its inputs, so results are cached by input hash and a
  change to the brief re-runs only what it affects.
- **Tool services**: the `PLAN.md` §1a pattern (`service.py` + REST + MCP, `/api/health`, `/api/meta` with
  verification state, batch endpoints). cable-sizing, piping and trays already follow it; power-sim and the twin have
  servers; the rest need the wrapper.
- **Heavy workers**: FreeCAD and CFD run from a queue, not in a request. FreeCAD headless already runs on the build
  host; CFD already runs on EC2 (`cfd-cabinet-cooling/remote/ec2-run.sh`).
- **Agent interface**: one MCP surface on the orchestrator (`submit_brief`, `job_status`, `explain_check`,
  `change_requirement`, `rerun_stage`), plus the per-tool MCP tools for fine work. The agent chooses and explains;
  deterministic tools decide pass or fail.
- **Data**: code public, project data private (`sd-dc-config` today; per-tenant storage in a service). Briefs and
  results of real projects never enter the public repo.

## 5. Checks gate the job

A stage is done when its checks pass, not when it returns. Checks are the existing ones collected in one registry:
site-placement rules, cable-sizing verification, CALCS.md entries, cooling-sim V-tests, twin envelope checks. A
failing check either sends the job back to an earlier stage with a reason (more chillers, a bigger site, another
lineup) or stops and asks the user which requirement gives. The report lists every check with its result.

## 6. Testing on the reference sites

`rs-10`, `rs-50` and `rs-500` are the end-to-end fixtures:

- Each tool gets generated inputs from the three briefs and pins golden results for them.
- CI runs `rs-10` end to end and `rs-50` for every stage that runs in minutes; `rs-500` runs nightly.
- A change that moves a golden result shows the delta in the PR.

## 7. Build order

| Phase | Content | Done when |
|---|---|---|
| A | Reference sites across every tool; brief schema; ontology in IndustroML | every tool runs on rs-10/50/500 in CI |
| B | Orchestrator skeleton: stages 0, 1, 3, 5, 6 with existing tools on rs-10, calc report out | rs-10 brief → calc register with all checks |
| C | Brief → IndustroML model generator; every stage reads and writes the model | rs-50 resumes from any stage |
| D | Hall layout engine; IndustroML → FreeCAD compiler; drawing set from plans + IndustroML drawings | rs-10 drawing set and STEP |
| E | Staging from phasing; package assembler; rs-500 | rs-500 package with five stages |
| F | Hosted service: auth, per-tenant storage, chat UI, cost controls | a brief submitted from chat returns a package |

## 8. Open questions

- Hall layout engine: build in sd-dc (`PLAN.md` §2), or generate halls parametrically per rack type first.
- Electrical lineup sizing has no tool yet; it is the main gap in stage 1.
- Where the service runs: the existing twin host pattern (EC2 + systemd) for B–C; containers for F.
- Licensing of standards tables (AS/NZS 3008) for a hosted service: tables stay private and are loaded per deployment.
- Drawing standards and numbering per client: from config, not code.
