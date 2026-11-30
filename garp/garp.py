#!/usr/bin/env python3
"""Garp keeps watch over the Pi and says on Discord what changed on it.

Runs in its own container (docker-compose.garp.yml), with the host's file system
read-only under /host, the host's processes (pid: host) and network (network_mode:
host). Every GARP_EVERY seconds (30 min) it takes a picture of what matters on the
machine and compares it with the last one:

- users with a shell or uid 0, members of sudo, docker and adm;
- SSH keys allowed to log in, and the sshd, sudo and ld.so.preload files;
- listening ports, cron jobs, enabled systemd units, Docker containers;
- once a day after GARP_HOUR, the setuid programs of the system disk.

Whatever appeared or went away is posted once, then becomes the new picture. A
process that looks like a miner or runs from /tmp, and an executable left in /tmp,
/var/tmp or /dev/shm, are posted again every 6 hours while they stay.

Every week (Sunday after GARP_HOUR) it audits: Trivy looks for known flaws with a
fix in the images of the running containers, and the last Lynis report of the host
(garp/install.sh) gives its hardening index and what it advises.

    python garp.py           keep watch (the container's command)
    python garp.py watch     one full round now, setuid programs included
    python garp.py audit     the weekly audit now

Only the Python standard library, and the trivy binary for the audit.
"""

import hashlib
import http.client
import json
import os
import re
import socket
import stat
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(os.environ.get("GARP_ROOT", "/host"))
PROC = Path(os.environ.get("GARP_PROC", "/proc"))
STATE_FILE = Path(os.environ.get("GARP_STATE", "/state")) / "state.json"
DOCKER_SOCK = os.environ.get("GARP_DOCKER_SOCK", "/host/run/docker.sock")
WEBHOOK = os.environ.get("GARP_WEBHOOK_URL", "")
HOUR = int(os.environ.get("GARP_HOUR", "3"))
EVERY = int(os.environ.get("GARP_EVERY", "1800"))
TRIVY_CACHE = os.environ.get("GARP_TRIVY_CACHE", "/state/trivy")

# a danger still there is said again after this long (seconds)
REMIND = 6 * 3600
# ports above this are the kernel's ephemeral ones, new on every restart
EPHEMERAL = 32768
MINER = re.compile(r"xmrig|minerd|cpuminer|stratum\+(tcp|ssl)|cryptonight|kdevtmpfsi|kinsing|nicehash", re.I)
TMP_DIRS = ("tmp", "var/tmp", "dev/shm")
WATCHED_GROUPS = ("sudo", "docker", "adm")
WATCHED_FILES = (
    "etc/ssh/sshd_config",
    "etc/ssh/sshd_config.d",
    "etc/sudoers",
    "etc/sudoers.d",
    "etc/ld.so.preload",
    "etc/crontab",
)
CRON_DIRS = ("etc/cron.d", "etc/cron.hourly", "etc/cron.daily", "etc/cron.weekly", "etc/cron.monthly")

LABELS = {
    "users": "Utilisateurs",
    "groups": "Groupes sensibles",
    "keys": "Clés SSH",
    "files": "Fichiers système",
    "ports": "Ports ouverts",
    "cron": "Tâches cron",
    "units": "Services systemd",
    "containers": "Conteneurs",
    "suid": "Programmes setuid",
    "procs": "⚠️ Processus suspects",
    "tmp_exec": "⚠️ Exécutables dans un dossier temporaire",
}
RED, YELLOW, INFO = "🔴", "🟡", "ℹ️"
# per category: what appeared (level, words), what went away, and what to do when
# it was not you
SAY = {
    "users": ((RED, "Nouveau compte qui peut se connecter"), (INFO, "Compte retiré"),
              "Si tu n'as créé aucun compte, regarde `/etc/passwd` : un intrus s'est peut-être fait une porte."),
    "groups": ((RED, "Nouveau membre d'un groupe admin"), (INFO, "Retiré d'un groupe admin"),
               "Être dans sudo ou docker, c'est être root : `sudo gpasswd -d <nom> <groupe>` s'il n'a rien à y faire."),
    "keys": ((RED, "Nouvelle clé SSH autorisée à se connecter"), (YELLOW, "Clé SSH retirée"),
             "Si tu n'as pas ajouté de clé, retire-la de `~/.ssh/authorized_keys` : quelqu'un d'autre peut entrer."),
    "files": ((YELLOW, "Fichier de sécurité apparu"), (INFO, "Fichier de sécurité supprimé"),
              "Ces fichiers règlent SSH, sudo et le chargement des programmes : sans mise à jour de ta part, "
              "regarde ce qui a changé dedans."),
    "ports": ((YELLOW, "Nouveau port ouvert"), (INFO, "Port fermé"),
              "Normal après l'ajout d'une appli. Sinon, vois qui écoute : `sudo ss -tulpn | grep :<port>`."),
    "cron": ((YELLOW, "Nouvelle tâche planifiée"), (INFO, "Tâche planifiée retirée"),
             "Une tâche qu'aucune installation n'explique est un classique pour revenir : `crontab -l`, `ls /etc/cron.d`."),
    "units": ((YELLOW, "Nouveau service lancé au démarrage"), (INFO, "Service qui ne démarre plus tout seul"),
              "Normal après une installation. Sinon : `systemctl status <service>`."),
    "containers": ((INFO, "Nouveau conteneur"), (INFO, "Conteneur supprimé"), ""),
    "suid": ((RED, "Nouveau programme qui s'exécute en root"), (INFO, "Programme root retiré"),
             "Sans installation de paquet, c'est suspect : `dpkg -S <chemin>` dit s'il vient d'un paquet."),
    "procs": ((RED, "Processus suspect (mineur, ou lancé depuis /tmp)"), None,
              "Possible infection : coupe le Pi d'Internet, regarde `ps -ef`, et ne le rebranche qu'une fois compris."),
    "tmp_exec": ((RED, "Programme déposé dans un dossier temporaire"), None,
                 "Un exécutable dans /tmp est souvent un dépôt d'intrus : regarde-le avant de le supprimer."),
}
MODIFIED = (YELLOW, "Fichier de sécurité modifié")
TITLES = {
    RED: "🔴 **Garp : à vérifier tout de suite sur le Pi**",
    YELLOW: "🟡 **Garp : un changement à vérifier sur le Pi**",
    INFO: "ℹ️ **Garp : un changement sur le Pi, sans doute normal**",
}
DANGERS = ("procs", "tmp_exec")


def log(msg):
    print(msg, flush=True)


def read(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def lines(path):
    return [ln.strip() for ln in read(path).splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


# --- the picture -----------------------------------------------------------


def users():
    found = []
    for ln in lines(ROOT / "etc/passwd"):
        f = ln.split(":")
        if len(f) < 7:
            continue
        if f[2] == "0" or not f[6].endswith(("nologin", "false", "sync")):
            found.append(f"{f[0]} (uid {f[2]}, {f[6]})")
    return found


def groups():
    found = []
    for ln in lines(ROOT / "etc/group"):
        f = ln.split(":")
        if len(f) >= 4 and f[0] in WATCHED_GROUPS:
            found += [f"{f[0]}: {m}" for m in f[3].split(",") if m]
    return found


def key_line(owner, ln):
    """'owner: type comment (fingerprint)' of an authorized_keys line."""
    parts = ln.split()
    i = next((n for n, p in enumerate(parts) if p.startswith(("ssh-", "ecdsa-", "sk-"))), None)
    if i is None or i + 1 >= len(parts):
        return f"{owner}: ligne illisible"
    digest = hashlib.sha256(parts[i + 1].encode()).hexdigest()[:12]
    comment = " ".join(parts[i + 2 :]) or "sans nom"
    options = " (avec options)" if i else ""
    return f"{owner}: {parts[i]} {comment} [{digest}]{options}"


def keys():
    homes = [("root", ROOT / "root")] + [(p.name, p) for p in sorted((ROOT / "home").glob("*"))]
    found = []
    for owner, home in homes:
        for name in ("authorized_keys", "authorized_keys2"):
            found += [key_line(owner, ln) for ln in lines(home / ".ssh" / name)]
    return found


def digest_of(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return None


def files():
    found = []
    for rel in WATCHED_FILES:
        path = ROOT / rel
        targets = sorted(path.iterdir()) if path.is_dir() else [path]
        for target in targets:
            d = digest_of(target)
            if d:
                found.append(f"/{target.relative_to(ROOT)} [{d}]")
    return found


def proc_ports(name, listening):
    found = set()
    for ln in read(PROC / "net" / name).splitlines()[1:]:
        f = ln.split()
        if len(f) < 4 or f[3] != listening:
            continue
        addr, port = f[1].rsplit(":", 1)
        port = int(port, 16)
        loopback = addr in ("0100007F", "00000000000000000000000001000000")
        if port < EPHEMERAL and not loopback:
            found.add(f"{name.rstrip('6')} {port}")
    return found


def ports():
    found = set()
    for name in ("tcp", "tcp6"):
        found |= proc_ports(name, "0A")
    for name in ("udp", "udp6"):
        found |= proc_ports(name, "07")
    return sorted(found, key=lambda p: (p.split()[0], int(p.split()[1])))


def cron():
    found = [f"/etc/crontab: {ln}" for ln in lines(ROOT / "etc/crontab") if not ln.split("=")[0].isupper()]
    for tab in sorted((ROOT / "var/spool/cron/crontabs").glob("*")):
        found += [f"{tab.name}: {ln}" for ln in lines(tab)]
    for rel in CRON_DIRS:
        found += [f"/{rel}/{p.name}" for p in sorted((ROOT / rel).glob("*")) if not p.name.startswith(".")]
    return found


def units():
    found = []
    for base in ("etc/systemd/system", "home/*/.config/systemd/user"):
        for wants in sorted(ROOT.glob(f"{base}/*.wants")):
            found += [f"{wants.name.removesuffix('.wants')}: {u.name}" for u in sorted(wants.iterdir())]
    return found


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=30)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(30)
        self.sock.connect(self.path)


def docker(path):
    conn = UnixConnection(DOCKER_SOCK)
    try:
        conn.request("GET", path)
        return json.loads(conn.getresponse().read())
    finally:
        conn.close()


def containers():
    try:
        listed = docker("/containers/json?all=1")
    except (OSError, ValueError) as e:
        log(f"docker: {e}")
        return None
    return sorted(c["Names"][0].lstrip("/") for c in listed)


def procs():
    found = []
    for pid in PROC.glob("[0-9]*"):
        try:
            exe = os.readlink(pid / "exe")
        except OSError:
            continue
        cmd = read(pid / "cmdline").replace("\0", " ").strip()[:120]
        from_tmp = exe.startswith(tuple(f"/{d}/" for d in TMP_DIRS))
        if from_tmp or MINER.search(exe) or MINER.search(cmd):
            found.append(f"{exe} ({cmd or 'sans commande'})")
    return sorted(set(found))


def tmp_exec():
    found = []
    for rel in TMP_DIRS:
        for dirpath, _, names in os.walk(ROOT / rel):
            for name in names:
                path = Path(dirpath) / name
                try:
                    st = path.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and st.st_mode & 0o111:
                    found.append(f"/{path.relative_to(ROOT)}")
    return sorted(found)


def suid():
    """setuid and setgid programs of the system disk (the one / is on)."""
    found = []
    dev = ROOT.stat().st_dev
    for dirpath, dirs, names in os.walk(ROOT):
        here = Path(dirpath)
        dirs[:] = [d for d in dirs if _same_dev(here / d, dev)]
        for name in names:
            path = here / name
            try:
                st = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode) and st.st_mode & (stat.S_ISUID | stat.S_ISGID):
                found.append(f"/{path.relative_to(ROOT)}")
    return sorted(found)


def _same_dev(path, dev):
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_dev == dev


def picture(deep):
    """{category: [facts]} of the machine now; None for what could not be read."""
    shot = {
        "users": users(),
        "groups": groups(),
        "keys": keys(),
        "files": files(),
        "ports": ports(),
        "cron": cron(),
        "units": units(),
        "containers": containers(),
        "procs": procs(),
        "tmp_exec": tmp_exec(),
    }
    if deep:
        shot["suid"] = suid()
    return shot


# --- what changed ----------------------------------------------------------


def compare(old, new):
    """{category: (appeared, gone)} between two pictures, for the categories both
    have; a category seen for the first time is learnt, not reported."""
    changes = {}
    for cat, facts in new.items():
        if facts is None or old.get(cat) is None or cat in DANGERS:
            continue
        appeared = sorted(set(facts) - set(old[cat]))
        gone = sorted(set(old[cat]) - set(facts))
        if appeared or gone:
            changes[cat] = (appeared, gone)
    return changes


def dangers(shot, said, now):
    """{category: facts to say} of the dangers present, those not said for REMIND
    seconds; said ({fact: time}) keeps only those still present."""
    out = {}
    present = set()
    for cat in DANGERS:
        for fact in shot.get(cat) or []:
            present.add(fact)
            if fact not in said or now - said[fact] >= REMIND:
                out.setdefault(cat, []).append(fact)
                said[fact] = now
    for fact in list(said):
        if fact not in present:
            del said[fact]
    return out


def split_files(appeared, gone):
    """A watched file seen with a new digest is modified, not appeared and gone."""
    path = lambda f: f.rsplit(" [", 1)[0]  # noqa: E731
    modified = {path(f) for f in appeared} & {path(f) for f in gone}
    return (sorted(modified), [f for f in appeared if path(f) not in modified],
            [f for f in gone if path(f) not in modified])


def entries(changes, found):
    """[(level, category, line)] of what Garp has to say."""
    out = [(SAY[cat][0][0], cat, f"{SAY[cat][0][1]} : `{f}`") for cat, facts in found.items() for f in facts]
    for cat, (appeared, gone) in changes.items():
        if cat == "files":
            modified, appeared, gone = split_files(appeared, gone)
            out += [(MODIFIED[0], cat, f"{MODIFIED[1]} : `{f}`") for f in modified]
        for (level, words), facts in zip(SAY[cat][:2], (appeared, gone)):
            out += [(level, cat, f"{words} : `{f}`") for f in facts]
    return out


def message(said):
    """The Discord message of entries(): the worst level first, each line with its
    level, what to do for those that need a look, and whether it will be said again."""
    levels = {level for level, _, _ in said}
    worst = next(level for level in (RED, YELLOW, INFO) if level in levels)
    out = [TITLES[worst]] + [f"{level} {line}" for level, _, line in said]
    todo = dict.fromkeys(cat for level, cat, _ in said if level != INFO and SAY[cat][2])
    out += [f"→ {SAY[cat][2]}" for cat in todo]
    if any(cat in DANGERS for _, cat, _ in said):
        out.append("Garp le redira toutes les 6 heures tant que c'est là.")
    else:
        out.append("Si c'est toi (installation, mise à jour, réglage), rien à faire : Garp l'a noté et n'en reparlera plus.")
    return "\n".join(out)


def first_words(shot):
    counts = ", ".join(f"{len(v)} {LABELS[k].lower()}" for k, v in shot.items() if v is not None and k not in DANGERS)
    return f"🛡️ Garp veille sur le Pi : {counts}. Il dira ici ce qui change."


def watch(state, deep, now=None):
    now = now or time.time()
    shot = picture(deep)
    old = state.get("picture")
    found = dangers(shot, state.setdefault("said", {}), now)
    out = entries(compare(old or {}, shot), found)
    if old is None:
        say(first_words(shot))
    if out:
        say(message(out))
    merged = dict(old or {})
    merged.update({k: v for k, v in shot.items() if v is not None and k not in DANGERS})
    state["picture"] = merged
    return out


# --- the weekly audit ------------------------------------------------------


def running_images():
    """{image: [containers]} of the running containers."""
    try:
        listed = docker("/containers/json")
    except (OSError, ValueError) as e:
        log(f"docker: {e}")
        return {}
    images = {}
    for c in listed:
        images.setdefault(c["Image"], []).append(c["Names"][0].lstrip("/"))
    return dict(sorted(images.items()))


def trivy(image):
    """(critical, high, [critical flaws]) with a fix, in an image; None if not scanned."""
    cmd = ["trivy", "image", "--quiet", "--scanners", "vuln", "--severity", "HIGH,CRITICAL", "--ignore-unfixed",
           "--format", "json", "--cache-dir", TRIVY_CACHE, image]
    try:
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        report = json.loads(run.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        log(f"trivy {image}: {e}")
        return None
    vulns = [v for r in report.get("Results") or [] for v in r.get("Vulnerabilities") or []]
    crit = sorted({f"{v['VulnerabilityID']} ({v.get('PkgName', '?')})" for v in vulns if v["Severity"] == "CRITICAL"})
    high = {v["VulnerabilityID"] for v in vulns if v["Severity"] == "HIGH"}
    return len(crit), len(high), crit


def trivy_lines(images):
    """Lines of the audit for {image: [containers]}. A container whose image lost
    its name (rebuilt since it started) cannot be scanned: it is said to recreate."""
    out, clean, failed = [], 0, []
    for image, names in images.items():
        if image.startswith("sha256:"):
            out.append(f"  ♻️ {', '.join(names)} : tourne sur une ancienne image, à recréer")
            continue
        found = trivy(image)
        if found is None:
            failed.append(image)
        elif found[0] or found[1]:
            crit, high, flaws = found
            shown = ", ".join(flaws[:3]) + (" …" if len(flaws) > 3 else "")
            out.append(f"  • `{image}` : {crit} critiques, {high} graves" + (f" — {shown}" if flaws else ""))
        else:
            clean += 1
    out.append(f"  ✅ {clean} images sans faille corrigeable")
    if failed:
        out.append(f"  ❔ pas lues : {', '.join(failed)}")
    if len(out) > 1 + bool(failed):
        out.append("  → Une faille corrigée l'est dans la version suivante de l'image : `docker compose pull && "
                   "docker compose up -d` en enlève la plupart. Celles qui restent attendent leur éditeur.")
    return out


def lynis_report(path):
    """{'index', 'warnings', 'suggestions'} of a lynis-report.dat."""
    found = {"index": None, "warnings": [], "suggestions": []}
    for ln in read(path).splitlines():
        key, _, value = ln.partition("=")
        if key == "hardening_index":
            found["index"] = value
        elif key in ("warning[]", "suggestion[]"):
            test, text = (value.split("|") + [""])[:2]
            found["warnings" if key == "warning[]" else "suggestions"].append(f"{text} ({test})")
    return found


def lynis_lines(state):
    path = ROOT / "var/log/lynis-report.dat"
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return ["  ❔ pas de rapport Lynis (sudo ./garp/install.sh)"]
    report = lynis_report(path)
    new = sorted(set(report["suggestions"]) - set(state.get("lynis", report["suggestions"])))
    state["lynis"] = report["suggestions"]
    out = [f"  Indice de durcissement : {report['index']}/100, {len(report['suggestions'])} conseils"]
    if age > 8 * 86400:
        out.append(f"  ⚠️ le rapport date de {int(age // 86400)} jours")
    out += [f"  ⚠️ {w}" for w in report["warnings"]]
    out += [f"  ➕ {s}" for s in new]
    out.append("  → L'indice monte en suivant les conseils ; le détail d'un conseil : `sudo lynis show details <CODE>`.")
    return out


def audit(state):
    out = ["🔎 **Audit de la semaine**", "**Images Docker** (Trivy)"]
    out += trivy_lines(running_images())
    out.append("**Système** (Lynis)")
    out += lynis_lines(state)
    say("\n".join(out))
    return out


# --- Discord and the loop --------------------------------------------------


def chunks(text, size=1900):
    part = ""
    for ln in text.splitlines():
        if part and len(part) + len(ln) + 1 > size:
            yield part
            part = ""
        part = f"{part}\n{ln}" if part else ln[:size]
    if part:
        yield part


def say(text):
    log(text)
    if not WEBHOOK:
        return
    url = WEBHOOK.removesuffix("/").removesuffix("/slack")
    for part in chunks(text):
        body = json.dumps({"content": part, "username": "Garp"}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "garp"})
        try:
            urllib.request.urlopen(req, timeout=15)
        except OSError as e:
            log(f"Discord: {e}")


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(STATE_FILE)


def due(state, key, now, weekday=None):
    """Whether the daily job `key` (weekly when weekday is given) has to run now:
    once a day after HOUR, and the daily one right away the very first time."""
    last = state.get(key)
    if last is None and weekday is None:
        return True
    if weekday is not None and now.weekday() != weekday:
        return False
    return now.hour >= HOUR and last != now.strftime("%Y-%m-%d")


def round_(state, now):
    deep = due(state, "deep_day", now)
    watch(state, deep)
    if deep:
        state["deep_day"] = now.strftime("%Y-%m-%d")
    if due(state, "audit_day", now, weekday=6):
        audit(state)
        state["audit_day"] = now.strftime("%Y-%m-%d")


def main(argv):
    state = load_state()
    if argv[1:] == ["watch"]:
        watch(state, deep=True)
    elif argv[1:] == ["audit"]:
        audit(state)
    else:
        while True:
            round_(state, datetime.now())
            save_state(state)
            time.sleep(EVERY)
    save_state(state)


if __name__ == "__main__":
    main(sys.argv)
