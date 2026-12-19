"""Approved correction -> YAML patch -> branch + PR (or commit) through the GitHub REST API only (no git clone, no gh)."""
import base64
import hashlib
import json
import urllib.parse

import httpx
import yaml

from refarch import paths

from test_corrections import EV, NODE, NODE_FILE, approved

REPO = "sinkers/dcforge-data"
TOKEN = "github_pat_test_only"


class FakeGitHub:
    """Branches, file contents and PRs of one repo, as the REST endpoints the service calls see them."""

    def __init__(self, files, base="main"):
        self.base = base
        self.commits = {"c0": dict(files)}
        self.refs = {base: "c0"}
        self.pulls = []
        self.calls = []
        self.n = 0

    def _sha(self, text):
        return hashlib.sha1(text.encode()).hexdigest()

    def handler(self, req: httpx.Request):
        assert req.headers["authorization"] == f"Bearer {TOKEN}"
        path = urllib.parse.unquote(req.url.path)
        q = dict(urllib.parse.parse_qsl(req.url.query.decode()))
        body = json.loads(req.content) if req.content else {}
        self.calls.append((req.method, path))
        pre = f"/repos/{REPO}"
        assert path.startswith(pre), path
        p = path[len(pre):]
        if req.method == "GET" and p.startswith("/git/ref/heads/"):
            b = p[len("/git/ref/heads/"):]
            return httpx.Response(200, json={"object": {"sha": self.refs[b]}}) if b in self.refs else httpx.Response(404)
        if req.method == "POST" and p == "/git/refs":
            b = body["ref"][len("refs/heads/"):]
            if b in self.refs:
                return httpx.Response(422, json={"message": "Reference already exists"})
            self.refs[b] = body["sha"]
            return httpx.Response(201, json={})
        if req.method == "PATCH" and p.startswith("/git/refs/heads/"):
            self.refs[p[len("/git/refs/heads/"):]] = body["sha"]
            return httpx.Response(200, json={})
        if p.startswith("/contents/"):
            rel = p[len("/contents/"):]
            if req.method == "GET":
                files = self.commits[self.refs[q["ref"]]]
                if rel not in files:
                    return httpx.Response(404, json={"message": "Not Found"})
                return httpx.Response(200, json={"sha": self._sha(files[rel]),
                                                 "content": base64.b64encode(files[rel].encode()).decode()})
            if req.method == "PUT":
                files = dict(self.commits[self.refs[body["branch"]]])
                if body["sha"] != self._sha(files[rel]):
                    return httpx.Response(409, json={"message": "sha does not match"})
                files[rel] = base64.b64decode(body["content"]).decode()
                self.n += 1
                sha = f"{self.n:040x}"
                self.commits[sha] = files
                self.refs[body["branch"]] = sha
                self.last_message = body["message"]
                return httpx.Response(200, json={"commit": {"sha": sha}})
        if p == "/pulls" and req.method == "POST":
            if any(pr["head"] == body["head"] for pr in self.pulls):
                return httpx.Response(422, json={"message": "A pull request already exists"})
            pr = dict(body, html_url=f"https://github.com/{REPO}/pull/{len(self.pulls) + 1}")
            self.pulls.append(pr)
            return httpx.Response(201, json=pr)
        if p == "/pulls" and req.method == "GET":
            head = q["head"].split(":", 1)[1]
            return httpx.Response(200, json=[pr for pr in self.pulls if pr["head"] == head])
        return httpx.Response(404, json={"message": f"unexpected {req.method} {p}"})


def _setup(svc, mode="pr"):
    gh = FakeGitHub({NODE_FILE: (paths.data_root() / NODE_FILE).read_text()})
    s = svc.settings
    s.git_repo, s.data_repo, s.git_subdir, s.git_base = "", REPO, "", "main"
    s.apply_mode, s.gh_token = mode, TOKEN
    svc.github_http = httpx.Client(transport=httpx.MockTransport(gh.handler))
    return gh


def test_pr_via_rest_api(svc, users):
    gh = _setup(svc)
    c = approved(svc, users)
    done = svc.apply_correction(users["rita"], c["id"])
    assert done["status"] == "applied", done.get("apply_error")
    assert done["applied_ref"] == f"https://github.com/{REPO}/pull/1"
    branch = f"refarch/correction-{c['id']}"
    assert gh.pulls[0]["head"] == branch and gh.pulls[0]["base"] == "main"
    assert gh.refs["main"] == "c0"                                   # base untouched
    doc = yaml.safe_load(gh.commits[gh.refs[branch]][NODE_FILE])
    assert doc["weight_kg"]["v"] == 130 and doc["weight_kg"]["src"] == [f"corr-{c['id']}"]
    assert any(s["key"] == f"corr-{c['id']}" and s["url"] == EV["url"] for s in doc["sources"])
    assert f"Correction-Id: {c['id']}" in gh.last_message and "Approved-by: rita@example.com" in gh.last_message
    assert TOKEN not in json.dumps(done)


def test_commit_mode_via_rest_api(svc, users):
    gh = _setup(svc, mode="commit")
    c = approved(svc, users)
    done = svc.apply_correction(users["rita"], c["id"])
    assert done["status"] == "applied", done.get("apply_error")
    assert gh.refs["main"] == done["applied_ref"] and not gh.pulls


def test_retry_reuses_branch_and_open_pr(svc, users):
    gh = _setup(svc)
    c = approved(svc, users)
    branch = f"refarch/correction-{c['id']}"
    gh.refs[branch] = "c0"                                           # left over from an earlier attempt
    gh.pulls.append({"head": branch, "base": "main", "html_url": f"https://github.com/{REPO}/pull/9"})
    done = svc.apply_correction(users["rita"], c["id"])
    assert done["status"] == "applied" and done["applied_ref"].endswith("/pull/9")
    assert ("PATCH", f"/repos/{REPO}/git/refs/heads/{branch}") in gh.calls


def test_rest_api_failure_is_recorded_without_the_token(svc, users):
    gh = _setup(svc)
    gh.commits["c0"] = {}                                            # the file is not on the base branch
    c = approved(svc, users)
    done = svc.apply_correction(users["rita"], c["id"])
    assert done["status"] == "apply_failed" and "not found" in done["apply_error"]
    assert TOKEN not in done["apply_error"]
    svc.github_http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={
        "message": "Bad credentials"})))
    done = svc.apply_correction(users["rita"], c["id"])
    assert done["status"] == "apply_failed" and "401" in done["apply_error"] and TOKEN not in done["apply_error"]
