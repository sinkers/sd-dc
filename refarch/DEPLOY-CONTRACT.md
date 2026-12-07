# refarch deploy contract (code, data, project overlay)

Status: contract, 7 Dec 2026. The deployment repo (Lambda / DynamoDB / S3 / CloudFront, kept separately) builds
against this file. Change it here first, then in code.

## 1. Where things live

| What | Repo | Path | Visibility |
|---|---|---|---|
| Generator, CLI, cabling and thermal modules, DB builder, viewer and builder page, ontology tools, 3D build pipeline, exporters, service application code | `sinkers/sd-dc` | `refarch/` | public, MIT |
| Public catalogue: equipment, architectures, software, sizing, cabling rules, thermal config, ontology, comparison data, 3D specs, sources, research reports | `sinkers/refarch-data` | repo root (`catalogue/`, `sources/`, `schema/`) | public, MIT |
| Project overlays (templates, defaults, private equipment and calibrations) | a private repo of your choice | any directory | private |
| Deployment (infrastructure as code, secrets wiring) | private infra repo | | private |

No private value is compiled into the code. Code ships with no catalogue; it is pointed at one.

## 2. How code finds data

Resolution order, first hit wins:

1. CLI flag `--data <dir>` (a `refarch-data` checkout: the directory that holds `catalogue/`).
2. `REFARCH_DATA=<dir>`.
3. `refarch/.data/refarch-data` inside the sd-dc checkout (filled by `python3 refarch/tools/fetch_data.py`, which
   clones or updates `https://github.com/sinkers/refarch-data` at `REFARCH_DATA_REF`, default `main`).
4. Otherwise the tool stops with a message naming the three options above.

Anything that only needs the built catalogue (the generator, `refarch.py build`, the builder page, the service)
reads one JSON file instead:

- `--catalogue <path|url>` or `REFARCH_CATALOGUE=<path|url>`.
- A URL is fetched once over HTTPS and cached (`REFARCH_CACHE_DIR`, default `~/.cache/refarch`).
- Released catalogues: `https://github.com/sinkers/refarch-data/releases/download/<tag>/catalogue.json` (and
  `refarch.sqlite`, `SHA256SUMS`). `.../releases/latest/download/catalogue.json` follows the newest release.
- `REFARCH_CATALOGUE_SHA256=<hex>` (optional) pins the content; a mismatch is a start-up error.
- Deployments should copy the release asset to their own bucket and point `REFARCH_CATALOGUE` at that copy, so a
  cold start never depends on github.com.

## 3. Project overlay (`--project` / `REFARCH_PROJECT`)

A directory, never inside sd-dc or refarch-data. Every file is optional:

| File | Effect |
|---|---|
| `templates.yaml` | rack templates (`projects/<p>/templates.yaml` format) used by `refarch.py generate --project` and `check-templates` |
| `defaults.yaml` | request defaults merged under each request (e.g. storage TB per GPU, drive configuration) |
| `equipment/*.yaml` | extra or replacement equipment items (lean or `equipment@0.2`); same id = overlay wins |
| `architectures/*.yaml` | extra architectures (e.g. a project's own derivation) |
| `overlays/*.yaml` | ontology overlays for those architectures |
| `thermal.yaml` | merged over the public `catalogue/rules/thermal.yaml` (limits, calibrations) |
| `storage-sizing.yaml` | merged over the public storage sizing rules |

`tools/build_db.py --project <dir>` writes a catalogue that includes the overlay and stamps
`catalogue.project = <dir name>` and `catalogue.public = false`. Never publish such a catalogue; the service refuses
to start with a `public: false` catalogue unless `REFARCH_ALLOW_PRIVATE_CATALOGUE=1`.

## 4. Service environment (`refarch/service`)

App: ASGI, `refarch_service.app:app` (FastAPI). Run with uvicorn, or behind an ASGI-to-Lambda adapter.

| Variable | Default | Meaning |
|---|---|---|
| `REFARCH_MODE` | `dev` | `dev` (fake login, localhost only) or `prod` |
| `REFARCH_PUBLIC_URL` | `http://localhost:8790` | external https URL in prod |
| `REFARCH_CATALOGUE` | none (required) | path or https URL of `catalogue.json` (section 2) |
| `REFARCH_CATALOGUE_SHA256` | none | optional content pin |
| `REFARCH_PROJECT` | none | optional private overlay directory merged at load (private deployments only) |
| `REFARCH_VIEWER_DIR` | none | static builder/viewer bundle (`tools/viewer/build.py --builder <dir>`); in a CDN deployment serve it from the bucket instead and leave this unset |
| `REFARCH_DATABASE_URL` | dev: local SQLite | SQLAlchemy URL (Postgres in prod). A DynamoDB store would be a new adapter behind `refarch_service.db`; propose it as a PR to sd-dc |
| `REFARCH_GOOGLE_CLIENT_ID`, `REFARCH_GOOGLE_CLIENT_SECRET` | none | Google OIDC (prod) |
| `REFARCH_SESSION_KEY` | none | >= 32 chars (prod) |
| `REFARCH_ALLOWED_DOMAINS`, `REFARCH_BOOTSTRAP_ADMINS` | none | comma lists |
| `REFARCH_DATA_REPO` | `sinkers/refarch-data` | GitHub repo that approved corrections are proposed to |
| `REFARCH_GIT_REPO` | none | local clone of `REFARCH_DATA_REPO` the service may branch in |
| `REFARCH_GIT_BASE` | `main` | base branch for correction PRs |
| `REFARCH_GIT_SUBDIR` | empty | path of the data root inside that clone |
| `REFARCH_APPLY_MODE` | `pr` | `pr` (branch + PR), `commit` (direct push, not for refarch-data), `off` (maintainer applies by hand) |
| `GH_TOKEN` | none | token able to push branches and open PRs on `REFARCH_DATA_REPO` only |

Secrets come from the runtime environment (secret manager), never from the image or the code. A serverless
deployment with no writable git clone should run `REFARCH_APPLY_MODE=off` until a GitHub-API apply path exists.

## 5. Build artefacts and versions

- refarch-data tags `vMAJOR.MINOR.PATCH`; `schema/VERSION` names the catalogue schema
  (`sd-dc/refarch-catalogue@0.1`). A MAJOR bump means code must change.
- On a tag, refarch-data CI builds with sd-dc `refarch/tools/build_db.py` at the sd-dc ref recorded in
  `.github/sd-dc-ref` and attaches `catalogue.json`, `refarch.sqlite`, `SHA256SUMS` to the release.
- `catalogue.json` carries `schema`, `built`, `data_ref` (refarch-data git sha or tag) and `code_ref` (sd-dc sha);
  the service reports them at `/api/meta`.
- The builder bundle is static (HTML, JS, Python sources for Pyodide, `catalogue.json`, GLB models when built) and
  can be served from any bucket or CDN.
