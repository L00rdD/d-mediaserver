"""Invitations: a Portkey link that brings someone's iPhone the d-mediaserver-mobile app,
without the App Store nor TestFlight (an ad hoc build, signed for the iPhones it knows).

The link opens a page. First, "Enregistrer mon iPhone" hands the iPhone a configuration
profile of the "Profile Service" kind: installing it makes iOS post the iPhone's UDID (signed
by the iPhone) back to the link, and nothing is installed for good. The admin page then shows
the iPhone and its UDID, to add to the Apple developer account. Once an ad hoc build that
knows that UDID is put in APP_DIR (app.ipa and app.json, by d-mediaserver-mobile's
scripts/adhoc.sh), the same page offers "Installer l'app", iOS's over-the-air install
(itms-services, over the tunnel's https).

Standard library only, used by portkey.py."""

import hashlib
import hmac
import html
import json
import os
import secrets
import plistlib
import re
import time
import uuid
from xml.sax.saxutils import escape

APP_DIR = os.environ.get("PORTKEY_APP", "/state/app")
# the secret behind the update links, made on first use
UPDATE_KEY = os.environ.get("PORTKEY_UPDATE_KEY", "/state/update.key")
ROUTE = re.compile(r"^/i/([A-Za-z0-9_-]{20,64})(?:/(profile\.mobileconfig|udid|manifest\.plist|app\.ipa))?/?$")
# an installed app's update: /u/<update_token>/manifest.plist, then app.ipa
UPDATE = re.compile(r"^/u/([0-9a-f]{32})/(manifest\.plist|app\.ipa)$")
# what iOS sends back from the profile: the device's attributes, in a plist inside a CMS signature
SIGNED_PLIST = re.compile(rb"<\?xml.*?</plist>", re.S)
UDID = re.compile(r"^[0-9A-Fa-f-]{24,40}$")
MAX_REPLY = 64 * 1024


def profile(token, base):
    """The configuration profile that has iOS post the iPhone's UDID to the link."""
    payload = {
        "PayloadContent": {
            "URL": f"{base}/i/{token}/udid",
            "DeviceAttributes": ["UDID", "PRODUCT", "VERSION", "DEVICE_NAME"],
            "Challenge": token,
        },
        "PayloadOrganization": "Media Server",
        "PayloadDisplayName": "Media Server : enregistrer cet iPhone",
        "PayloadDescription": "Donne au serveur l'identifiant de cet iPhone, pour qu'il puisse recevoir l'app. "
                              "Rien ne reste installé.",
        "PayloadIdentifier": f"media-server.invite.{token[:12]}",
        "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, token)).upper(),
        "PayloadType": "Profile Service",
        "PayloadVersion": 1,
    }
    return plistlib.dumps(payload)


def device_from(reply):
    """The iPhone an answer of the profile describes: udid, product, version, name. None when
    the answer holds no UDID."""
    found = SIGNED_PLIST.search(reply[:MAX_REPLY])
    if not found:
        return None
    try:
        attributes = plistlib.loads(found.group(0))
    except Exception:  # plistlib raises several kinds on a broken plist
        return None
    if not isinstance(attributes, dict):
        return None
    udid = str(attributes.get("UDID", ""))
    if not UDID.match(udid):
        return None
    return {
        "udid": udid,
        "product": str(attributes.get("PRODUCT", ""))[:32],
        "version": str(attributes.get("VERSION", ""))[:16],
        "name": str(attributes.get("DEVICE_NAME", ""))[:64],
    }


def build(folder=None):
    """The ad hoc build put in APP_DIR: app.json (version, bundle, the UDIDs it is signed for)
    next to app.ipa. None when there is none."""
    folder = folder or APP_DIR
    try:
        with open(os.path.join(folder, "app.json")) as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    if not os.path.isfile(os.path.join(folder, "app.ipa")) or not isinstance(info.get("udids"), list):
        return None
    return info


def installable(link, info):
    """Whether the build knows the iPhone the invitation received."""
    device = link.get("device") or {}
    known = {u.upper() for u in (info or {}).get("udids", [])}
    return bool(device.get("udid")) and device["udid"].upper() in known


def manifest(ipa, info):
    """What iOS reads to install the app over the air, from the address ipa."""
    return plistlib.dumps({"items": [{
        "assets": [{"kind": "software-package", "url": ipa}],
        "metadata": {
            "bundle-identifier": info.get("bundle", "com.l0rdd.mediaserver"),
            "bundle-version": str(info.get("version", "1.0")),
            "kind": "software",
            "title": "Media Server",
        },
    }]})


def update_token(info, path=None):
    """The token of the update links of a build: it changes with each build, and only the
    apps that asked the server (on its own network) know it. None without a build."""
    if not info:
        return None
    path = path or UPDATE_KEY
    try:
        with open(path, "rb") as f:
            key = f.read()
    except OSError:
        key = b""
    if len(key) < 32:
        key = secrets.token_bytes(32)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "wb") as f:
            f.write(key)
    return hmac.new(key, str(info.get("version", "")).encode(), hashlib.sha256).hexdigest()[:32]


def update(info, base, path=None):
    """What an installed app reads to know about a newer version (contract "updates"): the
    build's number and name, and the link that installs it ("" while the tunnel has no address)."""
    token = update_token(info, path)
    install = f"itms-services://?action=download-manifest&url={base}/u/{token}/manifest.plist" if base else ""
    return {"version": str(info.get("version", "")), "short": str(info.get("short", "")), "install": install}


def waiting(build, now=None):
    """Where the app stands for a registered iPhone the build does not know yet: not started,
    under way (since when, on the Mac or GitHub), or failed. The page reloads itself meanwhile."""
    build = build or {}
    state = build.get("state")
    if state == "running":
        minutes = max(0, int(((now or time.time()) - build.get("since", now or time.time())) // 60))
        where, usual = ("sur le Mac", "une à deux minutes") if build.get("where") == "mac" else ("sur GitHub", "trois à cinq minutes")
        since = "vient de démarrer" if minutes < 1 else f"a démarré il y a {minutes} min"
        return f"""<p><b>L'app se construit</b> {where} : elle {since}, ça prend d'habitude {usual}.</p>
<p class="small">Cette page se met à jour toute seule : le bouton pour l'installer apparaîtra ici.</p>"""
    if state == "failed":
        return """<p>La construction de l'app a échoué. On la relance : garde cette page, elle se met à jour toute seule.</p>"""
    return """<p>L'app n'est pas encore lancée pour ton iPhone. Dès qu'elle se construit, cette page le dira
(elle se met à jour toute seule) et le bouton pour l'installer apparaîtra ici.</p>"""


def page(token, link, info, base, now=None):
    """The invitation's page: register the iPhone, wait for the app, install it."""
    name = html.escape(link.get("path", ""))
    device = link.get("device")
    if installable(link, info):
        install = escape(f"itms-services://?action=download-manifest&url={base}/i/{token}/manifest.plist")
        body = f"""<p>Ton iPhone est prêt à recevoir l'app.</p>
<a class="b" href="{install}">Installer l'app</a>
<p class="small">L'icône Media Server apparaît sur l'écran d'accueil. À la première ouverture, si iOS te le demande,
active <b>Réglages → Confidentialité et sécurité → Mode développeur</b>.</p>"""
    elif device:
        body = f"""<p>Ton iPhone ({html.escape(device.get("name") or device.get("product", ""))}) est enregistré.</p>
{waiting(link.get("build"), now)}"""
    else:
        body = f"""<p>Pour recevoir l'app, ton iPhone doit d'abord se faire connaître.</p>
<a class="b" href="/i/{token}/profile.mobileconfig">Enregistrer mon iPhone</a>
<ol class="small"><li>Touche le bouton, puis <b>Autoriser</b>.</li>
<li>Ouvre <b>Réglages</b> : en haut, <b>Profil téléchargé</b>, puis <b>Installer</b>.</li>
<li>Tu reviens ici tout seul ; rien ne reste installé.</li></ol>"""
    refresh = '<meta http-equiv="refresh" content="20">' if device and not installable(link, info) else ""
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">{refresh}
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Media Server</title>
<style>body{{font:17px/1.5 system-ui;background:#02070d;color:#e6f6ff;margin:0;padding:40px 24px;text-align:center}}
h1{{color:#73e3ff;font-weight:600}}p{{color:#9fb6c3;max-width:30em;margin:14px auto}}.small{{font-size:15px;color:#8fb0c2;
max-width:26em;margin:20px auto;text-align:left}}a.b{{display:inline-block;margin-top:22px;padding:14px 26px;border-radius:999px;
background:#73e3ff;color:#02070d;text-decoration:none;font-weight:600}}</style></head><body>
<h1>Media Server</h1><p>Invitation pour {name}</p>{body}</body></html>"""
