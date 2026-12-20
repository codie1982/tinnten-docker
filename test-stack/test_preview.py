from pathlib import Path
from unittest import TestCase, mock
import tempfile

import preview as p


def source():
    return {"image": "test",
            "environment": {
                "MONGO_URI": "mongodb://mongodb/tinnten-test?authSource=admin",
                "DB_TINNTEN": "tinnten-test", "KEYCLOAK_ISSUER": p.PLAN["issuer"],
                "V20_RUNTIME_JOB_TYPES": ",".join(p.PLAN["memory_jobs"]),
                "CODING_PERSISTENT_CONFIG_FILE": "/coding-private/config",
                "CODING_WORKER_SECRET": "fake", "CODING_TASKS_ENABLED": "true",
                "DISABLE_AUTO_CAMPAIGN_WORKER": "false", "MFA_MODE": "test"},
            "volumes": [{"type": "bind", "source": "persistent-public-pilot", "target": "/coding-private"},
                        {"type": "bind", "source": "empty.env", "target": "/app/.env"}]}


class PreviewTests(TestCase):
    def test_inventory(self):
        names = sum(p.GROUPS.values(), [])
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names) - {p.TURN, "assistant-task-worker"}, set(p.LOCK["services"]))
        self.assertEqual(set(p.PLAN["deferred"]), set(p.GROUPS["v20-tasks"]))
        for name, item in p.LOCK["services"].items():
            self.assertRegex(item["image"], r"^sha256:[0-9a-f]{64}$")
            self.assertIn(item["layers"], p.LOCK["layers"])

    def test_safe_overrides_preserve_inputs(self):
        for name in [p.API, p.MEMORY, p.TURN, p.OUTBOX]:
            svc = source()
            out = p.candidate(name, svc)
            self.assertEqual(svc, source())
            env = out["environment"]
            self.assertEqual(env["MFA_MODE"], "test")
            self.assertEqual(env["CODING_TASKS_ENABLED"], "false")
            self.assertNotIn("CODING_WORKER_SECRET", env)
            self.assertNotIn("CODING_PERSISTENT_CONFIG_FILE", env)
            self.assertEqual(env["DISABLE_AUTO_CAMPAIGN_WORKER"], "true")
            self.assertEqual(env["DISABLE_AUTO_CAMPAIGN_DISPATCHER"], "true")
            self.assertEqual(env["ASSISTANT_TASKS_WORKER_ENABLED"], "false")
            self.assertEqual(out["volumes"], svc["volumes"][1:])

    def test_drift(self):
        for key in ["KEYCLOAK_ISSUER", "MONGO_URI", "DB_TINNTEN", "V20_RUNTIME_JOB_TYPES"]:
            svc = source()
            svc["environment"][key] = "unexpected"
            with self.assertRaises(p.Mismatch):
                p.candidate(p.MEMORY, svc)

    def test_mcp_targets(self):
        env = {"MONGO_URL": "mongodb://db/tinnten-mcp-test", "MONGO_DB": "tinnten-mcp-test",
               "MCP_ENVIRONMENT": "staging", "MCP_AUTH_ISSUER": p.PLAN["issuer"],
               "MCP_AUTH_JWKS_URL": p.PLAN["issuer"] + "/protocol/openid-connect/certs"}
        p.candidate("tinnten-mpc-runtime", {"environment": env})
        for key in env:
            with self.assertRaises(p.Mismatch):
                p.candidate("tinnten-mpc-runtime", {"environment": {**env, key: "bad"}})

    def test_tasks_held(self):
        self.assertFalse(p.assemble(["v20-tasks"], {})["services"])
        for name in p.GROUPS["v20-tasks"]:
            with self.assertRaises(p.Mismatch):
                p.candidate(name, source())

    def test_chat_only(self):
        model = {"services": {p.OUTBOX: source(), p.MEMORY: source()}}
        out = p.assemble(["v20-chat"], {p.OUTBOX: model, p.MEMORY: model})
        self.assertEqual(set(out["services"]), set(p.GROUPS["v20-chat"]))
        self.assertEqual(out["services"][p.TURN]["command"][-1], "src/workers/conversationV20TurnWorker.js")
        self.assertNotIn("command", out["services"][p.OUTBOX])

    def test_api_dependency_closure(self):
        services = {p.API: {**source(), "depends_on": {"keycloak": {}}},
                    "keycloak": {"depends_on": {"postgres": {}}}, "postgres": {}}
        out = p.assemble(["api"], {n: {"services": services} for n in services})
        self.assertEqual(set(out["services"]), set(services))

    def test_wrong_project_and_content(self):
        labels = {"com.docker.compose.project": "other", "com.docker.compose.service": "postgres"}
        container = {"Config": {"Labels": labels}}
        with self.assertRaises(p.Mismatch):
            p.layers("postgres", container)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(p, "ROOT", Path(folder).resolve()):
            path = p.ROOT / "compose.json"
            path.write_text("{}")
            labels.update({"com.docker.compose.project": p.PROJECT,
                           "com.docker.compose.project.config_files": str(path)})
            with self.assertRaisesRegex(p.Mismatch, "contents"):
                p.layers("postgres", container)

    @mock.patch("preview.subprocess.run")
    def test_docker_errors_redacted(self, run):
        run.return_value.returncode = 1
        run.return_value.stderr = "private"
        with self.assertRaisesRegex(p.Mismatch, "^docker compose failed$"):
            p.docker("compose", "config")

    def test_unset_inspect_env(self):
        self.assertEqual(p.environment(["UNSET", "EMPTY=", "URL=a=b"]),
                         {"UNSET": None, "EMPTY": "", "URL": "a=b"})

    def test_scoped_selection(self):
        self.assertEqual(set(p.selection(["api"])), {p.API, "keycloak", "postgres", "redis", "rabbitmq"})
        self.assertEqual(p.selection(["v20-tasks"]), ["tinnten-cron"])
        self.assertEqual(set(p.selection(["v20-chat"])), {p.MEMORY, p.OUTBOX})
        self.assertEqual(set(p.selection(p.GROUPS)), set(p.LOCK["services"]))

    def test_image_port_and_secret_drift(self):
        name = "redis"
        image_id = p.LOCK["services"][name]["image"]
        model = {"networks": {"test": {"name": p.NETWORK}},
                 "services": {name: {"image": "test", "networks": {"test": {}},
                                     "environment": {"PASSWORD": "fake"}}}}
        image = {"Id": image_id, "Config": {}}
        record = {"Config": {"Image": "test", "Labels": {}, "Env": ["PASSWORD=fake"]},
                  "NetworkSettings": {"Networks": {p.NETWORK: {}}},
                  "HostConfig": {"PortBindings": {}}, "Mounts": [], "Image": image_id}
        self.assertEqual(p.compare(name, model, record, image), (0, False))
        with self.assertRaisesRegex(p.Mismatch, "image drift"):
            p.compare(name, model, record, {**image, "Id": "other"})
        with self.assertRaisesRegex(p.Mismatch, "port drift"):
            p.compare(name, model, {**record, "HostConfig": {"PortBindings": {
                "123/tcp": [{"HostIp": "0.0.0.0", "HostPort": "123"}]}}}, image)
        record["Config"]["Env"] = ["PASSWORD=other"]
        with self.assertRaisesRegex(p.Mismatch, "environment drift"):
            p.compare(name, model, record, image)
