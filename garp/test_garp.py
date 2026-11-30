import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import garp  # noqa: E402


def setUpModule():
    patcher = mock.patch.object(garp, "log")
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ me@mac"
TCP = """  sl  local_address rem_address   st tx_queue rx_queue
   0: 00000000:2181 00000000:0000 0A 00000000:00000000
   1: 0100007F:B25F 00000000:0000 0A 00000000:00000000
   2: 00000000:C5A6 00000000:0000 0A 00000000:00000000
   3: E501A8C0:0016 1101A8C0:D2F0 01 00000000:00000000
"""
UDP = """  sl  local_address rem_address   st
   0: 00000000:14E9 00000000:0000 07 00000000:00000000
"""
LYNIS = """hardening_index=65
warning[]=SSH-7408|PermitRootLogin is set|-|-|
suggestion[]=PKGS-7370|Install debsums|-|-|
suggestion[]=FIRE-4590|Configure a firewall|-|-|
"""


class Host(unittest.TestCase):
    """A fake host under a temporary folder, ROOT and PROC pointing at it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "host"
        self.proc = Path(self.tmp.name) / "proc"
        self.root.mkdir()
        self.proc.mkdir()
        for name, value in (("ROOT", self.root), ("PROC", self.proc), ("WEBHOOK", "")):
            patcher = mock.patch.object(garp, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def put(self, rel, text="", mode=None, base=None):
        path = (base or self.root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if mode is not None:
            path.chmod(mode)
        return path


class Picture(Host):
    def test_users_keeps_shells_and_uid_0(self):
        self.put("etc/passwd", "root:x:0:0::/root:/bin/bash\nd:x:1000:1000::/home/d:/bin/bash\n"
                 "daemon:x:1:1::/:/usr/sbin/nologin\ntoor:x:0:0::/:/usr/sbin/nologin\nbad\n")
        self.assertEqual(garp.users(), ["root (uid 0, /bin/bash)", "d (uid 1000, /bin/bash)",
                                        "toor (uid 0, /usr/sbin/nologin)"])

    def test_groups_lists_members_of_watched_groups(self):
        self.put("etc/group", "sudo:x:27:d\ndocker:x:990:d,eve\nvideo:x:44:d\nadm:x:4:\n")
        self.assertEqual(garp.groups(), ["sudo: d", "docker: d", "docker: eve"])

    def test_keys_of_root_and_homes(self):
        self.put("root/.ssh/authorized_keys", "# none\n")
        self.put("home/d/.ssh/authorized_keys", KEY + "\n" + 'command="x" ' + KEY + "\nnot a key\n")
        found = garp.keys()
        self.assertEqual(len(found), 3)
        self.assertTrue(found[0].startswith("d: ssh-ed25519 me@mac ["))
        self.assertTrue(found[1].endswith("(avec options)"))
        self.assertEqual(found[2], "d: ligne illisible")

    def test_key_without_comment(self):
        self.assertIn("sans nom", garp.key_line("d", "ssh-rsa AAAA"))

    def test_files_hashes_files_and_folders(self):
        self.put("etc/ssh/sshd_config", "PasswordAuthentication no\n")
        self.put("etc/sudoers.d/d", "d ALL=(ALL) NOPASSWD: ALL\n")
        found = garp.files()
        self.assertEqual([f.split(" [")[0] for f in found], ["/etc/ssh/sshd_config", "/etc/sudoers.d/d"])

    def test_ports_skip_loopback_ephemeral_and_connections(self):
        self.put("net/tcp", TCP, base=self.proc)
        self.put("net/tcp6", "header\n", base=self.proc)
        self.put("net/udp", UDP, base=self.proc)
        self.assertEqual(garp.ports(), ["tcp 8577", "udp 5353"])

    def test_cron_reads_tabs_and_folders(self):
        self.put("etc/crontab", "SHELL=/bin/sh\n17 * * * * root run-parts /etc/cron.hourly\n")
        self.put("var/spool/cron/crontabs/d", "# m h\n*/2 * * * * $HOME/run.sh\n")
        self.put("etc/cron.daily/logrotate")
        self.put("etc/cron.d/.placeholder")
        self.assertEqual(garp.cron(), ["/etc/crontab: 17 * * * * root run-parts /etc/cron.hourly",
                                       "d: */2 * * * * $HOME/run.sh", "/etc/cron.daily/logrotate"])

    def test_units_enabled_in_wants_folders(self):
        self.put("etc/systemd/system/multi-user.target.wants/errol.service")
        self.put("home/d/.config/systemd/user/default.target.wants/x.service")
        self.assertEqual(garp.units(), ["multi-user.target: errol.service", "default.target: x.service"])

    def test_containers_names_or_none(self):
        with mock.patch.object(garp, "docker", return_value=[{"Names": ["/ohara"]}, {"Names": ["/home"]}]):
            self.assertEqual(garp.containers(), ["home", "ohara"])
        with mock.patch.object(garp, "docker", side_effect=OSError("no socket")):
            self.assertIsNone(garp.containers())

    def test_procs_flags_miners_and_tmp(self):
        def proc(pid, exe, cmd):
            (self.proc / pid).mkdir()
            if exe:
                os.symlink(exe, self.proc / pid / "exe")
            self.put(f"{pid}/cmdline", cmd.replace(" ", "\0"), base=self.proc)

        proc("1", "/usr/bin/python3", "python app.py")
        proc("2", "/tmp/.x/kworker", "")
        proc("3", "/usr/bin/x", "x -o stratum+tcp://pool")
        proc("4", None, "")
        self.assertEqual(garp.procs(), ["/tmp/.x/kworker (sans commande)", "/usr/bin/x (x -o stratum+tcp://pool)"])

    def test_tmp_exec_lists_executables(self):
        self.put("tmp/a.sh", "x", mode=0o755)
        self.put("tmp/notes.txt", "x", mode=0o644)
        self.put("dev/shm/.hidden", "x", mode=0o700)
        os.symlink("/bin/sh", self.root / "tmp/link")
        self.assertEqual(garp.tmp_exec(), ["/dev/shm/.hidden", "/tmp/a.sh"])

    def test_suid_walks_the_system_disk(self):
        self.put("usr/bin/sudo", "x", mode=0o4755)
        self.put("usr/bin/ls", "x", mode=0o755)
        self.put("usr/bin/wall", "x", mode=0o2755)
        os.symlink("/nowhere", self.root / "usr/broken")
        self.assertEqual(garp.suid(), ["/usr/bin/sudo", "/usr/bin/wall"])

    def test_same_dev_rejects_missing_and_files(self):
        self.assertFalse(garp._same_dev(self.root / "missing", 0))
        self.assertFalse(garp._same_dev(self.put("f"), self.root.stat().st_dev))

    def test_picture_adds_suid_when_deep(self):
        with mock.patch.object(garp, "containers", return_value=[]), mock.patch.object(garp, "suid", return_value=["/s"]):
            self.assertNotIn("suid", garp.picture(False))
            self.assertEqual(garp.picture(True)["suid"], ["/s"])


class Changes(unittest.TestCase):
    def test_compare_reports_appeared_and_gone(self):
        old = {"ports": ["tcp 22"], "keys": ["a"], "containers": ["x"], "procs": []}
        new = {"ports": ["tcp 22", "tcp 4444"], "keys": [], "containers": None, "suid": ["/s"], "procs": ["p"]}
        self.assertEqual(garp.compare(old, new), {"ports": (["tcp 4444"], []), "keys": ([], ["a"])})

    def test_dangers_said_again_after_remind(self):
        said = {"gone": 1}
        shot = {"procs": ["miner"], "tmp_exec": None}
        self.assertEqual(garp.dangers(shot, said, 1000), {"procs": ["miner"]})
        self.assertEqual(garp.dangers(shot, said, 2000), {})
        self.assertEqual(garp.dangers(shot, said, 1000 + garp.REMIND), {"procs": ["miner"]})
        self.assertEqual(set(said), {"miner"})

    def test_entries_word_each_change(self):
        changes = {"ports": (["tcp 4444"], ["tcp 80"]),
                   "files": (["/etc/sudoers [b]", "/etc/new [c]"], ["/etc/sudoers [a]", "/etc/old [d]"])}
        self.assertEqual(garp.entries(changes, {"procs": ["miner"]}), [
            ("🔴", "procs", "Processus suspect (mineur, ou lancé depuis /tmp) : `miner`"),
            ("🟡", "ports", "Nouveau port ouvert : `tcp 4444`"),
            ("ℹ️", "ports", "Port fermé : `tcp 80`"),
            ("🟡", "files", "Fichier de sécurité modifié : `/etc/sudoers`"),
            ("🟡", "files", "Fichier de sécurité apparu : `/etc/new [c]`"),
            ("ℹ️", "files", "Fichier de sécurité supprimé : `/etc/old [d]`"),
        ])

    def test_message_normal_change(self):
        text = garp.message(garp.entries({"units": ([], ["timers.target: lynis.timer"])}, {}))
        self.assertEqual(text.splitlines(), [
            "ℹ️ **Garp : un changement sur le Pi, sans doute normal**",
            "ℹ️ Service qui ne démarre plus tout seul : `timers.target: lynis.timer`",
            "Si c'est toi (installation, mise à jour, réglage), rien à faire : Garp l'a noté et n'en reparlera plus.",
        ])

    def test_message_to_check_says_what_to_do_once(self):
        text = garp.message(garp.entries({"ports": (["tcp 1", "tcp 2"], [])}, {}))
        self.assertTrue(text.startswith("🟡 **Garp : un changement à vérifier"))
        self.assertEqual(text.count("→ "), 1)
        self.assertIn("ss -tulpn", text)

    def test_message_danger_is_said_again(self):
        text = garp.message(garp.entries({"keys": (["d: ssh-rsa x"], [])}, {"tmp_exec": ["/tmp/x"]}))
        self.assertTrue(text.startswith("🔴 **Garp : à vérifier tout de suite"))
        self.assertEqual(text.count("→ "), 2)
        self.assertTrue(text.endswith("Garp le redira toutes les 6 heures tant que c'est là."))

    def test_watch_learns_then_reports(self):
        shots = [{"ports": ["tcp 22"], "containers": ["a"], "procs": []},
                 {"ports": ["tcp 22", "tcp 4444"], "containers": None, "procs": []}]
        state = {}
        with mock.patch.object(garp, "picture", side_effect=shots), mock.patch.object(garp, "say") as say:
            self.assertEqual(garp.watch(state, False), [])
            self.assertIn("1 ports ouverts, 1 conteneurs", say.call_args[0][0])
            self.assertEqual(garp.watch(state, False), [("🟡", "ports", "Nouveau port ouvert : `tcp 4444`")])
            self.assertIn("`tcp 4444`", say.call_args[0][0])
        self.assertEqual(state["picture"], {"ports": ["tcp 22", "tcp 4444"], "containers": ["a"]})


class Audit(Host):
    def test_running_images(self):
        listed = [{"Image": "b", "Names": ["/x"]}, {"Image": "a", "Names": ["/y"]}, {"Image": "b", "Names": ["/z"]}]
        with mock.patch.object(garp, "docker", return_value=listed):
            self.assertEqual(garp.running_images(), {"a": ["y"], "b": ["x", "z"]})
        with mock.patch.object(garp, "docker", side_effect=ValueError):
            self.assertEqual(garp.running_images(), {})

    def test_trivy_counts_fixable_flaws(self):
        report = {"Results": [{"Vulnerabilities": [
            {"VulnerabilityID": "CVE-1", "PkgName": "openssl", "Severity": "CRITICAL"},
            {"VulnerabilityID": "CVE-2", "Severity": "HIGH"},
            {"VulnerabilityID": "CVE-2", "Severity": "HIGH"}]}, {"Vulnerabilities": None}]}
        done = subprocess.CompletedProcess([], 0, json.dumps(report), "")
        with mock.patch.object(garp.subprocess, "run", return_value=done):
            self.assertEqual(garp.trivy("img"), (1, 1, ["CVE-1 (openssl)"]))
        with mock.patch.object(garp.subprocess, "run", side_effect=subprocess.TimeoutExpired("trivy", 1)):
            self.assertIsNone(garp.trivy("img"))

    def test_trivy_lines(self):
        found = {"bad": (4, 2, ["C1", "C2", "C3", "C4"]), "high": (0, 3, []), "ok": (0, 0, []), "err": None}
        with mock.patch.object(garp, "trivy", side_effect=found.get):
            out = garp.trivy_lines({"bad": ["b"], "high": ["h"], "ok": ["o"], "err": ["e"], "sha256:ab": ["tunnel"]})
        self.assertEqual(out, ["  • `bad` : 4 critiques, 2 graves — C1, C2, C3 …", "  • `high` : 0 critiques, 3 graves",
                               "  ♻️ tunnel : tourne sur une ancienne image, à recréer", "  ✅ 1 images sans faille corrigeable", "  ❔ pas lues : err", out[-1]])
        self.assertTrue(out[-1].startswith("  → Une faille corrigée"))
        with mock.patch.object(garp, "trivy", return_value=(0, 0, [])):
            self.assertEqual(garp.trivy_lines({"ok": ["o"]}), ["  ✅ 1 images sans faille corrigeable"])
        self.assertTrue(out[-1].startswith("  → Une faille corrigée"))
        with mock.patch.object(garp, "trivy", return_value=(0, 0, [])):
            self.assertEqual(garp.trivy_lines({"ok": ["o"]}), ["  ✅ 1 images sans faille corrigeable"])

    def test_lynis_report(self):
        report = garp.lynis_report(self.put("r.dat", LYNIS))
        self.assertEqual(report["index"], "65")
        self.assertEqual(report["warnings"], ["PermitRootLogin is set (SSH-7408)"])
        self.assertEqual(len(report["suggestions"]), 2)

    def test_lynis_lines_new_advice_and_age(self):
        self.assertIn("pas de rapport", garp.lynis_lines({})[0])
        path = self.put("var/log/lynis-report.dat", LYNIS)
        state = {"lynis": ["Install debsums (PKGS-7370)"]}
        out = garp.lynis_lines(state)
        self.assertEqual(out, ["  Indice de durcissement : 65/100, 2 conseils", "  ⚠️ PermitRootLogin is set (SSH-7408)",
                               "  ➕ Configure a firewall (FIRE-4590)", out[-1]])
        old = time.time() - 10 * 86400
        os.utime(path, (old, old))
        self.assertIn("  ⚠️ le rapport date de 10 jours", garp.lynis_lines(state))

    def test_audit_says_everything(self):
        with mock.patch.object(garp, "running_images", return_value={}), mock.patch.object(garp, "say") as say:
            out = garp.audit({})
        self.assertEqual(out[0], "🔎 **Audit de la semaine**")
        say.assert_called_once()


class Loop(unittest.TestCase):
    def test_chunks_split_long_text(self):
        text = "\n".join(["x" * 1000] * 3)
        self.assertEqual([len(c) for c in garp.chunks(text)], [1000, 1000, 1000])
        self.assertEqual(list(garp.chunks("a\nb")), ["a\nb"])

    def test_say_posts_each_chunk_to_the_webhook(self):
        with mock.patch.object(garp, "WEBHOOK", "https://discord/hook/slack"), \
                mock.patch.object(garp.urllib.request, "urlopen", side_effect=[None, OSError("down")]) as urlopen:
            garp.say("\n".join(["x" * 1500] * 2))
        req = urlopen.call_args_list[0][0][0]
        self.assertEqual(req.full_url, "https://discord/hook")
        self.assertEqual(json.loads(req.data)["username"], "Garp")
        self.assertEqual(urlopen.call_count, 2)

    def test_say_without_webhook_only_logs(self):
        with mock.patch.object(garp, "WEBHOOK", ""), mock.patch.object(garp.urllib.request, "urlopen") as urlopen:
            garp.say("hello")
        urlopen.assert_not_called()

    def test_state_round_trip(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(garp, "STATE_FILE", Path(d) / "s" / "state.json"):
            self.assertEqual(garp.load_state(), {})
            garp.save_state({"a": 1})
            self.assertEqual(garp.load_state(), {"a": 1})

    def test_due(self):
        sunday_4 = datetime(2026, 11, 29, 4)
        self.assertTrue(garp.due({}, "deep_day", datetime(2026, 11, 29, 1)))
        self.assertFalse(garp.due({"deep_day": "2026-11-28"}, "deep_day", datetime(2026, 11, 29, 1)))
        self.assertTrue(garp.due({"deep_day": "2026-11-28"}, "deep_day", sunday_4))
        self.assertFalse(garp.due({"deep_day": "2026-11-29"}, "deep_day", sunday_4))
        self.assertTrue(garp.due({}, "audit_day", sunday_4, weekday=6))
        self.assertFalse(garp.due({}, "audit_day", datetime(2026, 11, 30, 4), weekday=6))

    def test_round_runs_what_is_due(self):
        state = {"deep_day": "2026-11-29", "audit_day": "2026-11-22"}
        with mock.patch.object(garp, "watch") as watch, mock.patch.object(garp, "audit") as audit:
            garp.round_(state, datetime(2026, 11, 29, 5))
        watch.assert_called_once_with(state, False)
        audit.assert_called_once_with(state)
        self.assertEqual(state["audit_day"], "2026-11-29")

    def test_main_one_shot_commands(self):
        for argv, job in ((["g", "watch"], "watch"), (["g", "audit"], "audit")):
            with mock.patch.object(garp, "load_state", return_value={}), mock.patch.object(garp, "save_state") as save, \
                    mock.patch.object(garp, job) as run:
                garp.main(argv)
            run.assert_called_once()
            save.assert_called_once_with({})

    def test_main_loops(self):
        with mock.patch.object(garp, "load_state", return_value={}), mock.patch.object(garp, "save_state"), \
                mock.patch.object(garp, "round_") as round_, \
                mock.patch.object(garp.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                garp.main(["g"])
        round_.assert_called_once()


class Docker(unittest.TestCase):
    def test_docker_reads_json_from_the_socket(self):
        response = mock.Mock()
        response.read.return_value = b'[{"Names": ["/x"]}]'
        with mock.patch.object(garp.UnixConnection, "request") as request, \
                mock.patch.object(garp.UnixConnection, "getresponse", return_value=response):
            self.assertEqual(garp.docker("/containers/json"), [{"Names": ["/x"]}])
        request.assert_called_once_with("GET", "/containers/json")

    def test_unix_connection_connects_to_the_path(self):
        with mock.patch.object(garp.socket, "socket") as sock:
            conn = garp.UnixConnection("/run/docker.sock")
            conn.connect()
        sock.return_value.connect.assert_called_once_with("/run/docker.sock")


if __name__ == "__main__":
    unittest.main()
