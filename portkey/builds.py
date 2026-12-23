"""Builds: the "Envoyer l'app" of an invitation. Portkey has d-mediaserver-mobile's ad hoc
build made with the invitation's iPhone to register, follows it, and once it succeeds puts
app.ipa and app.json in APP_DIR: the invitation's page then offers the app (see invites.py).
"Publier une nouvelle version" is the same build with no iPhone to register: the installed
apps then offer the update.

Two builders. The Mac's build service first (MAC_BUILDER, the app's scripts/build_agent.py,
about a minute), when it answers and is free; GitHub otherwise (its workflow adhoc.yml, a
few minutes), and also when the Mac stops answering or fails half way.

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
MAC = os.environ.get("MAC_BUILDER", "")  # http://<the Mac's ZeroTier address>:8597
MAC_KEY = os.environ.get("MAC_BUILDER_KEY", "")
MAC_GRACE = 5 * 60  # a Mac not answering this long is given up for GitHub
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


def mac(path, body=None, timeout=30, opener=urllib.request.urlopen):
    """The Mac's build service's answer: (status, JSON or bytes); status 0 when it does not answer."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(MAC + path, data=data, headers={"X-Build-Key": MAC_KEY})
    try:
        with opener(request, timeout=timeout) as answer:
            return answer.status, _json(answer.read())
    except urllib.error.HTTPError as error:
        return error.code, _json(error.read())
    except (OSError, ValueError):
        return 0, None


def ready():
    return bool(TOKEN or MAC)


def start(token, link, now=None, call=github, ask_mac=mac):
    """Starts the build for the invitation's iPhone, on the Mac when it can, else on GitHub:
    the state to keep on the link."""
    device = link.get("device") or {}
    if not device.get("udid"):
        raise ValueError("cette invitation n'a pas encore reçu d'iPhone")
    now = int(now or time.time())
    build = {"request": f"{token[:10]}-{now}", "udid": device["udid"],
             "name": (device.get("name") or link["path"])[:50], "state": "running", "since": now}
    return start_mac(build, now, ask_mac) or start_github(build, now, call)


def release(now=None, call=github, ask_mac=mac):
    """"Publier une nouvelle version": the app built again for the iPhones already registered,
    none added. The apps installed see it and offer it (see invites.update_token)."""
    now = int(now or time.time())
    build = {"request": f"release-{now}", "udid": "", "name": "", "state": "running", "since": now}
    return start_mac(build, now, ask_mac) or start_github(build, now, call)


def start_mac(build, now, ask_mac=mac):
    """The build on the Mac, None when it is not there or busy."""
    if not MAC:
        return None
    status, health = ask_mac("/health", timeout=3)
    if status != 200 or not isinstance(health, dict) or health.get("busy"):
        return None
    status, _ = ask_mac("/build", {k: build[k] for k in ("request", "udid", "name")})
    return dict(build, where="mac", seen=now) if status == 202 else None


def start_github(build, now, call=github):
    if not TOKEN:
        raise ValueError("ni le Mac ni GitHub ne peuvent construire l'app maintenant")
    inputs = {k: build[k] for k in ("request", "udid", "name")}
    status, answer, _ = call(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches", {"ref": "main", "inputs": inputs})
    if status != 204:
        raise ValueError(f"GitHub a refusé la construction ({status})")
    return dict(build, where="github", since=now)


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


def follow(build, now=None, call=github, fetch=fetch_app, ask_mac=mac):
    """A build under way looked at again: its new state."""
    if build.get("where") == "mac":
        return follow_mac(build, now, call, ask_mac)
    return follow_github(build, now, call, fetch)


def fetch_mac(build, folder=None, ask_mac=mac):
    """Puts the Mac's app.ipa and app.json in APP_DIR, the ipa first."""
    folder = folder or invites.APP_DIR
    got = {}
    for name in ("app.ipa", "app.json"):
        status, data = ask_mac(f"/build/{build['request']}/{name}", timeout=300)
        if status != 200:
            raise ValueError(f"le Mac ne donne pas {name} ({status})")
        got[name] = data if isinstance(data, bytes) else json.dumps(data).encode()
    os.makedirs(folder, exist_ok=True)
    for name, data in got.items():
        with open(os.path.join(folder, name + ".tmp"), "wb") as f:
            f.write(data)
    for name in got:
        os.replace(os.path.join(folder, name + ".tmp"), os.path.join(folder, name))


def follow_mac(build, now=None, call=github, ask_mac=mac, fetch=fetch_mac):
    """A build on the Mac: done, under way, or handed to GitHub when the Mac fails or goes quiet."""
    now = int(now or time.time())
    status, answer = ask_mac(f"/build/{build['request']}", timeout=10)
    state = answer.get("state") if status == 200 and isinstance(answer, dict) else None
    if state == "running":
        return dict(build, seen=now)
    if state == "done":
        try:
            fetch(build, ask_mac=ask_mac)
            return dict(build, state="done", at=now)
        except (ValueError, OSError) as error:
            return to_github(build, now, call, str(error))
    if state == "failed":
        return to_github(build, now, call, answer.get("why", "la construction a échoué sur le Mac"))
    return to_github(build, now, call, "le Mac ne répond plus") if now - build.get("seen", now) > MAC_GRACE else build


def to_github(build, now, call, why):
    """The Mac could not: the same build on GitHub, or failed when GitHub cannot either."""
    try:
        return dict(start_github(dict(build, request=f"{build['request']}-gh"), now, call), mac=why)
    except ValueError as error:
        return dict(build, state="failed", why=f"{why} ; {error}")


def follow_github(build, now=None, call=github, fetch=fetch_app):
    """A build on GitHub looked at again."""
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
