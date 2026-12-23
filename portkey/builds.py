"""Builds: the "Envoyer l'app" of an invitation. Portkey starts d-mediaserver-mobile's ad hoc
build on GitHub (its workflow adhoc.yml, with the invitation's iPhone to register), follows
the run, and once it succeeds puts the run's artifact, app.ipa and app.json, in APP_DIR:
the invitation's page then offers the app (see invites.py).

A fine-grained GitHub token in GITHUB_TOKEN (the app's repository, Actions: read and write)
is all it needs; without one, invitations work as before, the build being put in APP_DIR by
hand (scripts/adhoc.sh). Standard library only, used by portkey.py."""

import io
import json
import os
import time
import urllib.error
import urllib.request
import zipfile

import invites

TOKEN = os.environ.get("GITHUB_TOKEN", "")
REPO = os.environ.get("GITHUB_REPO", "L00rdD/d-mediaserver-mobile")
WORKFLOW = os.environ.get("GITHUB_WORKFLOW", "adhoc.yml")
API = os.environ.get("GITHUB_API", "https://api.github.com")
EVERY = 30  # seconds between two looks at a build under way
TOO_LONG = 3 * 3600  # a build not seen finished after this is given up


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The artifact's download answers with a redirect to storage that refuses GitHub's token."""

    def redirect_request(self, *args):
        return None


def github(path, body=None, method=None, opener=None):
    """GitHub's answer to path: (status, JSON or bytes, Location)."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(API + path, data=data, method=method or ("POST" if data else "GET"))
    request.add_header("Authorization", f"Bearer {TOKEN}")
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("X-GitHub-Api-Version", "2022-11-28")
    open_ = opener or urllib.request.build_opener(NoRedirect).open
    try:
        with open_(request, timeout=30) as answer:
            raw = answer.read()
            return answer.status, _json(raw), answer.headers.get("Location")
    except urllib.error.HTTPError as error:
        return error.code, _json(error.read()), error.headers.get("Location")


def _json(raw):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return raw


def ready():
    return bool(TOKEN)


def start(token, link, now=None, call=github):
    """Starts the build for the invitation's iPhone: the state to keep on the link."""
    device = link.get("device") or {}
    if not device.get("udid"):
        raise ValueError("cette invitation n'a pas encore reçu d'iPhone")
    request = f"{token[:10]}-{int(now or time.time())}"
    inputs = {"request": request, "udid": device["udid"], "name": (device.get("name") or link["path"])[:50]}
    status, answer, _ = call(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches", {"ref": "main", "inputs": inputs})
    if status != 204:
        raise ValueError(f"GitHub a refusé la construction ({status})")
    return {"request": request, "state": "running", "since": int(now or time.time())}


def find_run(request, call=github):
    """The run of a build, by the name the workflow gives it (run-name: adhoc <request>)."""
    status, answer, _ = call(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?event=workflow_dispatch&per_page=30")
    if status != 200 or not isinstance(answer, dict):
        return None
    return next((r for r in answer.get("workflow_runs", []) if r.get("display_title") == f"adhoc {request}"), None)


def fetch_app(run, folder=None, call=github, download=urllib.request.urlopen):
    """Puts the run's artifact in APP_DIR: the ipa first, then what says whom it is for."""
    folder = folder or invites.APP_DIR
    status, answer, _ = call(f"/repos/{REPO}/actions/runs/{run['id']}/artifacts")
    artifact = next((a for a in (answer or {}).get("artifacts", []) if a.get("name") == "app"), None)
    if status != 200 or not artifact:
        raise ValueError("la construction n'a rien laissé")
    status, _, location = call(f"/repos/{REPO}/actions/artifacts/{artifact['id']}/zip")
    if status != 302 or not location:
        raise ValueError(f"l'app ne se télécharge pas ({status})")
    with download(location, timeout=300) as answer:
        archive = zipfile.ZipFile(io.BytesIO(answer.read()))
    os.makedirs(folder, exist_ok=True)
    for name in ("app.ipa", "app.json"):
        with open(os.path.join(folder, name + ".tmp"), "wb") as f:
            f.write(archive.read(name))
    for name in ("app.ipa", "app.json"):
        os.replace(os.path.join(folder, name + ".tmp"), os.path.join(folder, name))


def follow(build, now=None, call=github, fetch=fetch_app):
    """A build under way looked at again: its new state."""
    now = now or time.time()
    run = find_run(build["request"], call)
    if run is None:
        gone = now - build["since"] > TOO_LONG
        return dict(build, state="failed", why="la construction n'a pas démarré") if gone else build
    if run.get("status") != "completed":
        return dict(build, run=run.get("html_url", ""))
    if run.get("conclusion") != "success":
        return dict(build, state="failed", run=run.get("html_url", ""), why="la construction a échoué")
    try:
        fetch(run, call=call)
    except (ValueError, OSError, KeyError, zipfile.BadZipFile) as error:
        return dict(build, state="failed", run=run.get("html_url", ""), why=str(error))
    return dict(build, state="done", run=run.get("html_url", ""), at=int(now))
