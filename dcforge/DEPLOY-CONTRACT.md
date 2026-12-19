# dcforge deploy contract (code, data, project overlay)

Status: contract, 7 Dec 2026. The deployment repo (Lambda / DynamoDB / S3 / CloudFront, kept separately) builds
against this file. Change it here first, then in code.

## 1. Where things live

| What | Repo | Path | Visibility |
|---|---|---|---|
| Generator, CLI, cabling and thermal modules, DB builder, viewer and builder page, ontology tools, 3D build pipeline, exporters, service application code | `sinkers/sd-dc` | `dcforge/` | public, MIT |
| Public catalogue: equipment, architectures, software, sizing, cabling rules, thermal config, ontology, comparison data, 3D specs, sources, research reports | `sinkers/dcforge-data` | repo root (`catalogue/`, `sources/`, `schema/`) | public, MIT |
| Project overlays (templates, defaults, private equipment and calibrations) | a private repo of your choice | any directory | private |
| Deployment (infrastructure as code, secrets wiring, account ids) | private infra repo | | private |

Product name: **dcforge** (software-defined data centre toolkit). The Python package and service module keep
the internal names `refarch` and `refarch_service`. Environment variables use the `DCFORGE_` prefix; the service
also accepts the older `REFARCH_` names as fallbacks.

No private value is compiled into the code. Code ships with no catalogue; it is pointed at one.

## 2. How code finds data

Resolution order, first hit wins:

1. CLI flag `--data <dir>` (a `dcforge-data` checkout: the directory that holds `catalogue/`).
2. `DCFORGE_DATA=<dir>`.
3. `dcforge/.data/dcforge-data` inside the sd-dc checkout (filled by `python3 dcforge/tools/fetch_data.py`, which
   clones or updates `https://github.com/sinkers/dcforge-data` at `DCFORGE_DATA_REF`, default `main`).
4. Otherwise the tool stops with a message naming the three options above.

Anything that only needs the built catalogue (the generator, `tools/refarch.py build`, the builder page, the service)
reads one JSON file instead:

- `--catalogue <path|url>` or `DCFORGE_CATALOGUE=<path|url>`.
- A URL is fetched once over HTTPS and cached (`DCFORGE_CACHE_DIR`, default `~/.cache/dcforge`).
- Released catalogues: `https://github.com/sinkers/dcforge-data/releases/download/<tag>/catalogue.json` (and
  `dcforge.sqlite`, `SHA256SUMS`). `.../releases/latest/download/catalogue.json` follows the newest release.
- `DCFORGE_CATALOGUE_SHA256=<hex>` (optional) pins the content; a mismatch is a start-up error.
- Deployments should copy the release asset to their own bucket and point `DCFORGE_CATALOGUE` at that copy, so a
  cold start never depends on github.com.

## 3. Project overlay (`--project` / `DCFORGE_PROJECT`)

A directory, never inside sd-dc or dcforge-data. Every file is optional:

| File | Effect |
|---|---|
| `templates.yaml` | rack templates (`projects/<p>/templates.yaml` format) used by `tools/refarch.py generate --project` and `check-templates` |
| `defaults.yaml` | request defaults merged under each request (e.g. storage TB per GPU, drive configuration) |
| `equipment/*.yaml` | extra or replacement equipment items (lean or `equipment@0.2`); same id = overlay wins |
| `architectures/*.yaml` | extra architectures (e.g. a project's own derivation) |
| `overlays/*.yaml` | ontology overlays for those architectures |
| `thermal.yaml` | merged over the public `catalogue/rules/thermal.yaml` (limits, calibrations) |
| `storage-sizing.yaml` | merged over the public storage sizing rules |

`tools/build_db.py --project <dir>` writes a catalogue that includes the overlay and stamps
`catalogue.project = <dir name>` and `catalogue.public = false`. Never publish such a catalogue; the service refuses
to start with a `public: false` catalogue unless `DCFORGE_ALLOW_PRIVATE_CATALOGUE=1`.

## 4. Service environment (`dcforge/service`)

App: ASGI, `refarch_service.app:app` (FastAPI). Run with uvicorn, or behind an ASGI-to-Lambda adapter.

| Variable | Default | Meaning |
|---|---|---|
| `DCFORGE_MODE` | `dev` | `dev` (fake login, localhost only) or `prod` |
| `DCFORGE_PUBLIC_URL` | `http://localhost:8790` | external https URL in prod |
| `DCFORGE_CATALOGUE` | `dcforge/db/catalogue.json` (local build) | path or https URL of `catalogue.json` (section 2) |
| `DCFORGE_CATALOGUE_SHA256` | none | optional content pin |
| `DCFORGE_PROJECT` | none | optional private overlay directory merged at load (private deployments only) |
| `DCFORGE_VIEWER_DIR` | none | static builder/viewer bundle (`tools/viewer/build.py --builder <dir>`); in a CDN deployment serve it from the bucket instead and leave this unset |
| `DCFORGE_DATABASE_URL` | dev: local SQLite | SQLAlchemy URL (Postgres), or `dynamodb://<table>?region=<r>` for the DynamoDB store (`refarch_service/db_dynamo.py`: single table, item and index layout in its docstring; the deployment creates the table, `&create=1` is for local and tests only; needs `requirements-aws.txt`) |
| `DCFORGE_GOOGLE_CLIENT_ID`, `DCFORGE_GOOGLE_CLIENT_SECRET` | none | Google OIDC (prod) |
| `DCFORGE_SESSION_KEY` | none | >= 32 chars (prod) |
| `DCFORGE_ALLOWED_DOMAINS`, `DCFORGE_BOOTSTRAP_ADMINS` | none | comma lists |
| `DCFORGE_DATA_REPO` | `sinkers/dcforge-data` | GitHub repo that approved corrections are proposed to |
| `DCFORGE_GIT_REPO` | none | local clone of `DCFORGE_DATA_REPO` the service may branch in. Unset: corrections are applied through the GitHub REST API on `DCFORGE_DATA_REPO` (branch, file, PR; no clone, no `gh`) |
| `DCFORGE_GIT_BASE` | `main` | base branch for correction PRs |
| `DCFORGE_GIT_SUBDIR` | empty | path of the data root inside that clone |
| `DCFORGE_APPLY_MODE` | `pr` | `pr` (branch + PR), `commit` (direct push, not for dcforge-data), `off` (maintainer applies by hand) |
| `GH_TOKEN` | none | token able to push branches and open PRs on `DCFORGE_DATA_REPO` only (fine-grained: Contents and Pull requests read/write on that repo) |

Secrets come from the runtime environment (secret manager), never from the image or the code. A serverless
deployment with no writable git clone leaves `DCFORGE_GIT_REPO` unset and uses the GitHub REST apply path.

## 5. Build artefacts and versions

- dcforge-data tags `vMAJOR.MINOR.PATCH`; `schema/VERSION` names the catalogue schema
  (`sd-dc/refarch-catalogue@0.1`). A MAJOR bump means code must change.
- On a tag, dcforge-data CI builds with sd-dc `dcforge/tools/build_db.py` at the sd-dc ref recorded in
  `.github/sd-dc-ref` and attaches `catalogue.json`, `dcforge.sqlite`, `SHA256SUMS` to the release.
- `catalogue.json` carries `schema`, `built`, `data_ref` (dcforge-data git sha or tag) and `code_ref` (sd-dc sha);
  the service reports them at `/api/meta`.
- The builder bundle is static (HTML, JS, Python sources for Pyodide, `catalogue.json`, GLB models when built) and
  can be served from any bucket or CDN.
