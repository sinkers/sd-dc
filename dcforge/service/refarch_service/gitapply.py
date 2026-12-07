"""Approved correction -> YAML change -> branch + PR (or direct commit) on the public data repo (DCFORGE_DATA_REPO,
default sinkers/dcforge-data; TOOLKIT.md section 13.4, DEPLOY-CONTRACT.md section 4).

The YAML is patched with ruamel.yaml round-trip, so comments, key order and quoting elsewhere in the file are kept.
Push authenticates with GH_TOKEN through a credential helper that reads the environment at run time; the token is
never written to disk, a remote URL or a log line.

Two ways to write the change:

- `DCFORGE_GIT_REPO=<path>`: a local clone of the data repo; push with GH_TOKEN through a credential helper that
  reads the environment at run time, then `gh pr create`.
- `DCFORGE_GIT_REPO` unset: the GitHub REST API only, on DCFORGE_DATA_REPO, for hosts with no git clone or `gh`
  (AWS Lambda): read the file at the base branch, patch it here, create the branch, put the file, open the PR.
  GH_TOKEN is a fine-grained token limited to that repo (Contents and Pull requests: read and write).
"""
from __future__ import annotations

import datetime as _dt
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import base64
import urllib.parse

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .config import REFARCH_ROOT

FACT_KEYS = {"v", "src", "conf", "note", "tol"}
CONF = ("published", "quoted", "distributor", "derived", "estimate", "allowance", "not_published")


class ApplyError(RuntimeError):
    pass


def _yaml():
    y = YAML()
    y.preserve_quotes = True
    y.width = 120               # the catalogue YAML is written by PyYAML at width 120; keep its line breaks
    y.indent(mapping=2, sequence=2, offset=0)
    y.representer.add_representer(type(None), lambda r, d: r.represent_scalar("tag:yaml.org,2002:null", "null"))
    return y


def is_fact(x):
    return isinstance(x, dict) and "v" in x and set(x) <= FACT_KEYS


def _plain(v):
    """JSON value -> ruamel nodes (so dumps look like the rest of the file)."""
    if isinstance(v, dict):
        m = CommentedMap()
        for k, x in v.items():
            m[k] = _plain(x)
        return m
    if isinstance(v, list):
        s = CommentedSeq()
        for x in v:
            s.append(_plain(x))
        return s
    return v


def provenance_note(c):
    ev = c.get("evidence") or {}
    bits = [f"approved-correction #{c['id']}: submitted by {c.get('submitter_email')} {str(c.get('created_at'))[:10]}, "
            f"approved by {c.get('reviewer_email')} {str(c.get('reviewed_at'))[:10]}"]
    if ev.get("document"):
        bits.append(str(ev["document"]))
    if ev.get("page"):
        bits.append(f"p.{ev['page']}" if str(ev["page"]).isdigit() else str(ev["page"]))
    if ev.get("note"):
        bits.append(str(ev["note"]))
    return "; ".join(bits)


def source_entry(c):
    ev = c.get("evidence") or {}
    e = CommentedMap()
    e["key"] = f"corr-{c['id']}"
    e["kind"] = "other"
    e["title"] = ev.get("document") or ev.get("url") or f"correction #{c['id']}"
    if ev.get("url"):
        e["url"] = ev["url"]
    e["accessed"] = _dt.date.today().isoformat()
    e["public"] = bool(ev.get("public"))
    e["note"] = provenance_note(c)
    return e


def patch_doc(doc, parts, value, c, kind):
    """Patch a loaded YAML doc in place. kind: model (equipment@0.2 facts) | plain (seed items, architectures).
    -> {changed: key path of the node that was replaced or added, append: (top-level list key, new item)}."""
    if c["basis"] not in CONF:
        raise ApplyError(f"basis must be one of {CONF}")
    key = f"corr-{c['id']}"
    note = provenance_note(c)
    node = doc
    fact_at = None
    for i, k in enumerate(parts[:-1]):
        if is_fact(node.get(k) if isinstance(node, dict) else None):
            if fact_at is None:
                fact_at = i
            node = node[k]["v"]
            continue
        if not isinstance(node, dict):
            raise ApplyError(f"cannot descend into {'.'.join(parts)}: {k} is not a mapping")
        if not isinstance(node.get(k), dict):
            node[k] = CommentedMap()
        node = node[k]
    last = parts[-1]
    if not isinstance(node, dict):
        raise ApplyError(f"cannot set {'.'.join(parts)}: parent is not a mapping")
    if kind == "model":
        if fact_at is not None:                           # a field inside a fact's value: update the enclosing fact
            node[last] = _plain(value)
            f = _get(doc, parts[:fact_at + 1])
            changed = parts[:fact_at + 1]
        elif is_fact(node.get(last)):
            f = node[last]
            f["v"] = _plain(value)
            changed = parts
        else:
            f = CommentedMap()
            f["v"] = _plain(value)
            node[last] = f
            changed = parts
        if fact_at is not None:   # one field of a multi-field fact: keep the fact's other sources and its note
            prev = f.get("src")
            prev = list(prev) if isinstance(prev, list) else ([prev] if prev else [])
            f["src"] = CommentedSeq(prev + [key])
            f["note"] = "; ".join(x for x in (f.get("note"), f"{'.'.join(parts[fact_at + 1:])}: {note}") if x)
            if f.get("conf") in CONF and CONF.index(c["basis"]) > CONF.index(f["conf"]):
                f["conf"] = c["basis"]   # the fact is only as good as its weakest field
        else:
            f["conf"] = c["basis"]
            f["src"] = CommentedSeq([key])
            f["note"] = note
        return {"changed": changed, "append": ("sources", source_entry(c))}
    if is_fact(node.get(last)):
        node[last]["v"] = _plain(value)
    else:
        node[last] = _plain(value)
    ent = CommentedMap()
    ent["id"] = key
    ent["path"] = ".".join(parts)
    ent["old"] = _plain(c.get("old_value"))
    ent["new"] = _plain(value)
    ent["basis"] = c["basis"]
    src = source_entry(c)
    for k in ("url", "title", "note"):
        if k in src:
            ent[k] = src[k]
    return {"changed": parts if fact_at is None else parts[:fact_at + 1], "append": ("corrections", ent)}


def _get(doc, path):
    for k in path:
        doc = doc[k]["v"] if is_fact(doc.get(k)) and k != path[-1] else doc[k]
    return doc


# ------------------------------------------------------------------------------------------- surgical text edit
# The catalogue YAML is hand-written or PyYAML-dumped; a full round-trip dump re-flows long scalars and flow mappings
# all over the file. So the patch is spliced into the original text: only the changed key's lines are replaced (or
# a new key inserted), and the new source / correction entry is appended to its list. A reviewer sees a small diff.

def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _significant(line):
    t = line.strip()
    return t and not t.startswith("#")


def _block_end(lines, start, col):
    """First line index after `start` that is no longer inside the value of the key at (start, col)."""
    i = start + 1
    while i < len(lines):
        ln = lines[i]
        if _significant(ln):
            ind = _indent(ln)
            if ind < col or (ind == col and not ln.lstrip().startswith("-")):
                break
            if ind == col and ln.lstrip().startswith("-") and not _seq_value(lines, start):
                break
        i += 1
    while i > start + 1 and not _significant(lines[i - 1]):   # leave trailing blank/comment lines in place
        i -= 1
    return i


def _seq_value(lines, start):
    """Does the key on line `start` hold a block sequence (items at the same column, offset 0)?"""
    if lines[start].rstrip().endswith(":"):
        for ln in lines[start + 1:]:
            if _significant(ln):
                return ln.lstrip().startswith("-") and _indent(ln) == _indent(lines[start])
    return False


def _dump_snippet(obj, col):
    y = _yaml()
    y.width = 4096
    buf = io.StringIO()
    y.dump(obj, buf)
    return [(" " * col + ln) if ln else ln for ln in buf.getvalue().rstrip("\n").split("\n")]


def _flow(node):
    try:
        return bool(node.fa.flow_style())
    except AttributeError:
        return False


def splice(text, patched, changed, append):
    y = _yaml()
    orig = y.load(text)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    # walk the original along the changed path; stop at a missing key or at a flow-style value
    parent, depth = orig, 0
    while depth < len(changed) - 1:
        k = changed[depth]
        nxt = parent.get(k) if isinstance(parent, dict) else None
        if not isinstance(nxt, dict) or _flow(nxt):
            break
        parent, depth = nxt, depth + 1
    k = changed[depth]
    new_parent = _get(patched, changed[:depth]) if depth else patched
    snippet_obj = CommentedMap()
    snippet_obj[k] = new_parent[k]
    if isinstance(parent, dict) and k in parent:
        ln, col = parent.lc.key(k)
        end = _block_end(lines, ln, col)
        lines[ln:end] = _dump_snippet(snippet_obj, col)
    else:
        keys = list(parent.keys()) if isinstance(parent, dict) else []
        if parent is orig or not keys:
            if parent is not orig:
                raise ApplyError(f"cannot place new key {'.'.join(changed[:depth + 1])}")
            at, col = len(lines), 0
        else:
            ln, col = parent.lc.key(keys[-1])
            at = _block_end(lines, ln, col)
        lines[at:at] = _dump_snippet(snippet_obj, col)
    # append the new list item (sources / corrections)
    lkey, item = append
    reloaded = y.load("\n".join(lines) + "\n")
    if isinstance(reloaded.get(lkey), list) and reloaded[lkey]:
        ln, col = reloaded.lc.key(lkey)
        end = _block_end(lines, ln, col)
        item_col = _indent(lines[ln + 1]) if _seq_value(lines, ln) else col + 2
        lines[end:end] = _dump_snippet([item], item_col)
    else:
        if lkey in reloaded:
            raise ApplyError(f"{lkey} is not a block list")
        lines += _dump_snippet({lkey: [item]}, 0)
    return "\n".join(lines) + "\n"


def patch_file(path, parts, value, c):
    path = pathlib.Path(path)
    before_text = path.read_text()
    doc = _yaml().load(before_text)
    # equipment@0.2 model files (dcforge-data catalogue/models/**) carry wrapped facts; others are plain YAML
    kind = "model" if (str((doc or {}).get("schema") or "").startswith("sd-dc/equipment@")
                       or "/models/" in path.as_posix()) else "plain"
    res = patch_doc(doc, parts, value, c, kind)
    after_text = splice(before_text, doc, res["changed"], res["append"])
    import yaml as pyyaml
    check = pyyaml.safe_load(after_text)
    if _plain_get(check, parts) != value:
        raise ApplyError("the patched file does not read back the new value; not applied")
    if kind == "model":
        new = set(model_errors(after_text)) - set(model_errors(before_text))
        if new:
            raise ApplyError("equipment validator: " + "; ".join(sorted(new)[:5]))
    path.write_text(after_text)
    return kind


def _plain_get(d, parts):
    for k in parts:
        if is_fact(d):
            d = d["v"]
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d["v"] if is_fact(d) else d


def model_errors(text):
    """equipment@0.2 validator errors for a YAML text ([] when the validator is not shipped in this image)."""
    import importlib.util
    import yaml as pyyaml
    f = REFARCH_ROOT / "equipment" / "tools" / "schema.py"   # dcforge/equipment/tools
    if not f.exists():
        return []
    spec = importlib.util.spec_from_file_location("refarch_equipment_schema", f)
    eqschema = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(eqschema)
    errors, _ = eqschema.validate(pyyaml.safe_load(text))
    return errors


# ---------------------------------------------------------------------------------------------------------- git

def _git_env(settings):
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if settings.gh_token:
        env["GH_TOKEN"] = settings.gh_token
    return env


def _run(cmd, cwd, env):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        raise ApplyError(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} failed: {' / '.join(msg)}")
    return r.stdout.strip()


def _git(settings, *args):
    base = ["git"]
    if settings.gh_token:
        base += ["-c", "credential.helper=",
                 "-c", 'credential.helper=!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f']
    base += ["-c", "user.name=" + os.environ.get("REFARCH_GIT_AUTHOR_NAME", "dcforge service"),
             "-c", "user.email=" + os.environ.get("REFARCH_GIT_AUTHOR_EMAIL", "refarch-bot@users.noreply.github.com")]
    return base + list(args)


def _texts(c):
    """-> (PR title, PR body, commit message with trailers)."""
    ev = c.get("evidence") or {}
    title = f"dcforge correction #{c['id']}: {c['target']} {'.'.join(c['path'])} = {c['new_value']!r}"[:200]
    body = "\n".join([
        f"Correction #{c['id']} from the dcforge service.",
        "",
        f"- Target: `{c['target']}` field `{'.'.join(c['path'])}`",
        f"- Old: `{c.get('old_value')!r}`  New: `{c['new_value']!r}`  Basis: `{c['basis']}`",
        f"- Evidence: {ev.get('document') or ''} {ev.get('url') or ''} {('page ' + str(ev['page'])) if ev.get('page') else ''}".rstrip(),
        f"- Note: {ev.get('note') or ''}",
        f"- Review comment: {c.get('review_comment') or ''}",
    ])
    msg = (f"{title}\n\n{body}\n\nCorrection-Id: {c['id']}\nSubmitted-by: {c.get('submitter_email')}\n"
           f"Approved-by: {c.get('reviewer_email')}\nEvidence: {ev.get('url') or ev.get('document') or ''}\n")
    return title, body, msg


def apply_correction(settings, c, rel_file, http=None):
    """c: correction dict with id, path, new_value, basis, evidence, submitter_email, reviewer_email, created_at,
    reviewed_at, old_value, title. rel_file: the item's file relative to the data root. -> {mode, ref, branch, file}."""
    if settings.apply_mode == "off":
        raise ApplyError("DCFORGE_APPLY_MODE=off: apply by hand and record it with mark-applied")
    if not settings.git_repo:
        if not settings.data_repo:
            raise ApplyError("set DCFORGE_GIT_REPO (a local clone) or DCFORGE_DATA_REPO (owner/repo, GitHub REST API)")
        return apply_via_api(settings, c, rel_file, http)
    repo = pathlib.Path(settings.git_repo)
    if not (repo / ".git").exists():
        raise ApplyError(f"REFARCH_GIT_REPO {repo} is not a git clone")
    env = _git_env(settings)
    remote, base = settings.git_remote, settings.git_base
    _run(_git(settings, "fetch", remote, base), repo, env)
    start = f"{remote}/{base}"
    branch = f"refarch/correction-{c['id']}"
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=f"refarch-corr-{c['id']}-"))
    wt = tmp / "wt"
    try:
        if settings.apply_mode == "pr":
            _run(_git(settings, "worktree", "add", "-B", branch, str(wt), start), repo, env)
        else:
            _run(_git(settings, "worktree", "add", "--detach", str(wt), start), repo, env)
        target = wt / settings.git_subdir / rel_file if settings.git_subdir else wt / rel_file
        if not target.exists():
            raise ApplyError(f"{rel_file} not found on {start}")
        patch_file(target, list(c["path"]), c["new_value"], c)
        rel = str(target.relative_to(wt))
        _run(_git(settings, "add", rel), wt, env)
        title, body, msg = _texts(c)
        _run(_git(settings, "commit", "-q", "-m", msg), wt, env)
        sha = _run(["git", "rev-parse", "HEAD"], wt, env)
        if settings.apply_mode == "commit":
            _run(_git(settings, "push", remote, f"HEAD:refs/heads/{base}"), wt, env)
            return {"mode": "commit", "ref": sha, "branch": base, "file": rel}
        _run(_git(settings, "push", "-f", remote, f"{branch}:refs/heads/{branch}"), wt, env)
        url = _run([settings.gh_bin, "pr", "create", "--repo", settings.data_repo, "--base", base, "--head", branch, "--title", title,
                    "--body", body + "\n\nOpened by the dcforge service for a maintainer to review and merge."], wt, env)
        return {"mode": "pr", "ref": url.splitlines()[-1] if url else branch, "branch": branch, "sha": sha, "file": rel}
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=repo, capture_output=True)
        subprocess.run(["git", "worktree", "prune"], cwd=repo, capture_output=True)
        if settings.apply_mode == "pr":
            subprocess.run(["git", "branch", "-D", branch], cwd=repo, capture_output=True)
        try:
            tmp.rmdir()
        except OSError:
            pass


# ------------------------------------------------------------------------------------------- GitHub REST API

PR_FOOTER = "\n\nOpened by the dcforge service for a maintainer to review and merge."


def _gh(http, settings, method, path, **kw):
    import httpx
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
               "User-Agent": "dcforge-service"}
    if settings.gh_token:
        headers["Authorization"] = f"Bearer {settings.gh_token}"
    try:
        r = http.request(method, settings.github_api.rstrip("/") + path, headers=headers, timeout=30, **kw)
    except httpx.HTTPError as e:
        raise ApplyError(f"GitHub {method} {path.split('?')[0]}: {type(e).__name__}") from None
    return r


def _ok(r, what):
    if r.status_code >= 300:
        try:
            msg = r.json().get("message", "")
        except ValueError:
            msg = r.text[:200]
        raise ApplyError(f"GitHub {what} failed: HTTP {r.status_code} {msg}"[:500])
    return r.json() if r.content else {}


def apply_via_api(settings, c, rel_file, http=None):
    """The same change as apply_correction, made with the GitHub REST API only. -> {mode, ref, branch, sha, file}."""
    import httpx
    own = http is None
    http = http or httpx.Client()
    repo, base = settings.data_repo.strip("/"), settings.git_base
    q = urllib.parse.quote
    rel = f"{settings.git_subdir.strip('/')}/{rel_file}" if settings.git_subdir else rel_file
    branch = f"refarch/correction-{c['id']}"
    try:
        base_sha = _ok(_gh(http, settings, "GET", f"/repos/{repo}/git/ref/heads/{q(base, safe='')}"),
                       f"read branch {base}")["object"]["sha"]
        f = _gh(http, settings, "GET", f"/repos/{repo}/contents/{q(rel)}?ref={q(base, safe='')}")
        if f.status_code == 404:
            raise ApplyError(f"{rel_file} not found on {repo}@{base}")
        f = _ok(f, f"read {rel}")
        before = base64.b64decode(f["content"]).decode()
        tmp = pathlib.Path(tempfile.mkdtemp(prefix=f"refarch-corr-{c['id']}-"))
        try:
            target = tmp / rel                     # keep the path: patch_file tells model files by it
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(before)
            patch_file(target, list(c["path"]), c["new_value"], c)
            after = target.read_text()
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        title, body, msg = _texts(c)
        if settings.apply_mode == "pr":
            r = _gh(http, settings, "POST", f"/repos/{repo}/git/refs",
                    json={"ref": f"refs/heads/{branch}", "sha": base_sha})
            if r.status_code == 422:              # left over from a failed attempt: restart it from the base
                _ok(_gh(http, settings, "PATCH", f"/repos/{repo}/git/refs/heads/{q(branch, safe='')}",
                        json={"sha": base_sha, "force": True}), f"reset branch {branch}")
            else:
                _ok(r, f"create branch {branch}")
        on = branch if settings.apply_mode == "pr" else base
        put = _ok(_gh(http, settings, "PUT", f"/repos/{repo}/contents/{q(rel)}",
                      json={"message": msg, "branch": on, "sha": f["sha"],
                            "content": base64.b64encode(after.encode()).decode()}), f"write {rel}")
        sha = put["commit"]["sha"]
        if settings.apply_mode == "commit":
            return {"mode": "commit", "ref": sha, "branch": base, "file": rel}
        r = _gh(http, settings, "POST", f"/repos/{repo}/pulls",
                json={"title": title, "head": branch, "base": base, "body": body + PR_FOOTER})
        if r.status_code == 422:                  # a PR for this branch is already open
            owner = repo.split("/")[0]
            prs = _ok(_gh(http, settings, "GET", f"/repos/{repo}/pulls?state=open&head={q(owner + ':' + branch)}"),
                      "find the open PR")
            if not prs:
                _ok(r, "open the PR")
            url = prs[0]["html_url"]
        else:
            url = _ok(r, "open the PR")["html_url"]
        return {"mode": "pr", "ref": url, "branch": branch, "sha": sha, "file": rel}
    finally:
        if own:
            http.close()
