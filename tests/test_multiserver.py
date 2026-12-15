"""Tests for a project that runs on two Dokploy servers, and for the draft's merge of their exports.

The fixtures shop-main (Dokploy's own host) and shop-db (a remote server with the
Postgres service) come from tests/make_fixtures.py.
"""

import collections
import importlib.machinery
import importlib.util
import json
import os
import shutil
import tempfile
import unittest

from test_draft import DRAFT, run_draft, validate, yaml
from test_export import ExportCase, fixture_secrets, run_export

METRICS_TOKEN = "fakeMetricsToken0123456789abc"  # in the remote server's row; must never leave the API


def load_draft_module():
    loader = importlib.machinery.SourceFileLoader("dokploy_draft", DRAFT)
    spec = importlib.util.spec_from_loader("dokploy_draft", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class ShopMainExport(ExportCase):
    fixture = "shop-main"
    project = "Shop"

    def test_the_remote_database_is_a_gap_with_its_server(self):
        db = self.inv["databases"][0]
        self.assertEqual(db["server"]["name"], "DB box")
        self.assertEqual(db["server"]["ip_address"], "203.0.113.21")
        self.assertNotIn("metricsConfig", json.dumps(db))
        self.assertTrue(any("DB box" in g and "run the export there too" in g for g in self.inv["gaps"]))
        self.assertIsNone(self.inv["applications"][0]["server"])


class ShopDbExport(ExportCase):
    fixture = "shop-db"
    project = "Shop"

    def test_no_gap_for_the_database_it_runs(self):
        self.assertIsNotNone(self.inv["databases"][0]["docker"])
        self.assertFalse([g for g in self.inv["gaps"] if "run the export there too" in g])


class SplitDraft(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exports = []
        for f in ("shop-main", "shop-db"):
            exp = os.path.join(cls.tmp.name, f)
            res = run_export(f, "Shop", exp, "--include-secrets")
            if res.returncode != 0:
                raise AssertionError(res.stderr)
            cls.exports.append(exp)
        cls.out = os.path.join(cls.tmp.name, "draft")
        cls.res = run_draft(cls.exports[0], cls.out, *cls.exports[1:])
        if cls.res.returncode != 0:
            raise AssertionError(cls.res.stderr)
        with open(os.path.join(cls.out, ".kedgr", "kedgr.yml"), encoding="utf-8") as f:
            cls.text = f.read()
        with open(os.path.join(cls.out, "MIGRATION.md"), encoding="utf-8") as f:
            cls.notes = f.read()
        cls.manifest = yaml.safe_load(cls.text) if yaml else None

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_servers_form_one_cluster_with_the_agent_on_dokploys_host(self):
        if self.manifest is None:
            self.skipTest("PyYAML is not installed")
        servers = self.manifest["servers"]
        self.assertEqual(list(servers), ["dokploy", "db-box"])
        self.assertIs(servers["dokploy"]["agent"], True)
        self.assertNotIn("agent", servers["db-box"])
        self.assertEqual(servers["db-box"]["ssh"], "root@203.0.113.21")
        self.assertEqual(servers["db-box"]["address"], "203.0.113.21")
        self.assertEqual(self.manifest["min_version"], "3.0.0")

    def test_every_app_is_pinned_to_the_server_it_ran_on(self):
        if self.manifest is None:
            self.skipTest("PyYAML is not installed")
        self.assertEqual(self.manifest["apps"]["db"]["placement"], {"server": "db-box"})
        self.assertEqual(self.manifest["apps"]["web"]["placement"], {"server": "dokploy"})

    def test_migration_notes_cover_the_cluster(self):
        self.assertIn("docker swarm leave --force", self.notes)
        self.assertIn("Docker cleanup is on for this server", self.notes)
        self.assertIn("ESP (IP protocol 50)", self.notes)
        self.assertIn("not created by Kedgr", self.notes)
        self.assertIn("on server `db-box`", self.notes)
        self.assertNotIn("run the export there too", self.notes)
        self.assertNotIn("has no Swarm service", self.notes)

    def test_the_database_password_is_in_the_secrets_file(self):
        with open(os.path.join(self.out, "kedgr-secrets.env"), encoding="utf-8") as f:
            names = [l.split("=", 1)[0] for l in f.read().splitlines() if l and not l.startswith("#")]
        self.assertIn("DB_DATABASE_PASSWORD", names)
        self.assertEqual(len(names), len(set(names)))

    def test_no_secret_value_outside_the_secrets_files(self):
        fake = set(fixture_secrets("shop-main")) | set(fixture_secrets("shop-db"))
        self.assertIn(METRICS_TOKEN, fake)
        for root in self.exports + [self.out]:
            for dirpath, _, files in os.walk(root):
                for f in files:
                    path = os.path.join(dirpath, f)
                    with open(path, encoding="utf-8") as fh:
                        text = fh.read()
                    self.assertNotIn(METRICS_TOKEN, text, path)
                    if f == "kedgr-secrets.env" or os.sep + "secrets" + os.sep in path:
                        continue
                    for v in fake:
                        self.assertNotIn(v, text, "%s leaks %s..." % (path, v[:10]))

    def test_mixed_secret_flags_are_refused(self):
        plain = os.path.join(self.tmp.name, "shop-db-plain")
        res = run_export("shop-db", "Shop", plain)
        self.assertEqual(res.returncode, 0, res.stderr)
        res = run_draft(self.exports[0], os.path.join(self.tmp.name, "mixed"), plain)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("--include-secrets", res.stderr)

    @unittest.skipIf(shutil.which("kedgr") is None, "no kedgr CLI on PATH")
    def test_kedgr_validates_the_cluster_draft(self):
        res = validate(os.path.join(self.out, ".kedgr"), self.tmp.name)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("manifest valid", res.stdout + res.stderr)


def tiny_export(root, name, app, secret_name, value):
    """A minimal export whose one application runs on its host and reads one secret."""
    d = os.path.join(root, name)
    os.makedirs(os.path.join(d, "secrets"))
    apps = []
    for a in ("a1", "b1"):
        apps.append({"app_name": a, "name": a, "server": None if a == "a1" else {"id": "s2", "name": "two", "ip_address": "10.0.0.2"},
                     "docker": {"image": "x"} if a == app else None,
                     "env": [{"name": "TOKEN", "secret_name": secret_name if a == app else "TOKEN", "looks_secret": True}]})
    inv = {"format": "dokploy-export/1", "project": {"id": "p", "name": "P"}, "environment": {"id": "e", "name": "production"},
           "applications": apps, "compose": [], "databases": [], "warnings": ["%s: something about %s" % (name, "b1" if app == "a1" else "a1")],
           "gaps": [], "host": {"docker_version": "28.5.1"}}
    with open(os.path.join(d, "inventory.json"), "w", encoding="utf-8") as f:
        json.dump(inv, f)
    with open(os.path.join(d, "secrets", "secrets.env"), "w", encoding="utf-8", newline="\n") as f:
        f.write("%s=%s\n" % (secret_name, value))
    return d


class MergeUnit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_draft_module()

    def test_a_name_with_another_value_is_renamed(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = tiny_export(tmp, "one", "a1", "TOKEN", "value-one")
            b = tiny_export(tmp, "two", "b1", "TOKEN", "value-two")
            _, inv, values = self.mod.merge_exports([a, b])
        b1 = [x for x in inv["applications"] if x["app_name"] == "b1"][0]
        self.assertEqual(b1["env"][0]["secret_name"], "TOKEN_2")
        self.assertEqual(values["TOKEN"], "value-one")
        self.assertEqual(values["TOKEN_2"], "value-two")
        self.assertEqual(inv["warnings"], [], "warnings about a service the other host runs are dropped")

    def test_a_value_both_exports_hold_keeps_one_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = tiny_export(tmp, "one", "a1", "TOKEN", "same-value")
            b = tiny_export(tmp, "two", "b1", "OTHER", "same-value")
            _, inv, values = self.mod.merge_exports([a, b])
        b1 = [x for x in inv["applications"] if x["app_name"] == "b1"][0]
        self.assertEqual(b1["env"][0]["secret_name"], "TOKEN")
        self.assertEqual(list(values), ["TOKEN"])

    def test_markers_and_database_passwords_are_renamed(self):
        item = {"schedules": [{"command": "curl -H 'x: <<secret:A>>' <<secret:B>>"}], "password_secrets": {"databasePassword": "A"},
                "env": [{"secret_name": "A", "name": "A"}]}
        out = self.mod.rename_secrets(item, {"A": "A_2"})
        self.assertEqual(out["schedules"][0]["command"], "curl -H 'x: <<secret:A_2>>' <<secret:B>>")
        self.assertEqual(out["password_secrets"], {"databasePassword": "A_2"})
        self.assertEqual(out["env"][0], {"secret_name": "A_2", "name": "A"})


class ManifestRules(unittest.TestCase):
    """Rules of Kedgr releases after v1.0.0 that the draft follows."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_draft_module()

    def draft(self):
        inv = {"project": {"name": "P"}, "environment": {"name": "production"}, "applications": [], "compose": [], "databases": []}
        return self.mod.Draft(".", inv, {"V": "x"}, "p", "prod")

    def test_image_apps_take_dash_and_dot_in_env_names(self):
        d = self.draft()
        d.kind_of.update(api="image", worker="compose")
        entry = {"name": "discovery.type", "secret_name": "V", "flags": []}
        self.assertEqual(dict(d.env_block("api", [entry], "app api"))["plain"], {"discovery.type": "x"})
        self.assertEqual(d.env_block("worker", [entry], "app worker"), {})
        self.assertEqual([t[0] for t in d.todos], ["blocker"])

    def test_a_volume_bound_inside_the_compose_directory_is_a_blocker(self):
        d = self.draft()
        doc = {"services": {"s": {"image": "x", "volumes": ["data:/data"]}},
               "volumes": {"data": {"driver": "local", "driver_opts": {"type": "none", "o": "bind", "device": "./data"}}}}
        d.transform_compose(doc, "app", "app app", collections.defaultdict(list), {"project_name": "p1"})
        self.assertTrue(any(sev == "blocker" and "inside the Compose directory" in text for sev, _, text in d.todos))

    def test_the_isolated_deployment_network_becomes_kedgrs(self):
        d = self.draft()
        doc = {"services": {"s": {"image": "x", "networks": ["app-abc123"]}},
               "networks": {"app-abc123": {"name": "app-abc123", "external": True}}}
        text, _ = d.transform_compose(doc, "app", "app app", collections.defaultdict(list), {"app_name": "app-abc123", "project_name": "app-abc123"})
        self.assertNotIn("app-abc123", text)
        self.assertIn("kedgr: {}", text)


if __name__ == "__main__":
    unittest.main()
