from unittest import TestCase
import isolation as i


class IsolationTests(TestCase):
    def test_uri(self):
        db = i.DATABASES["api"]
        valid = f"mongodb://user:pass@{i.MONGO}:27017/{db}"
        self.assertTrue(i.check_uri(valid, db))
        for url in [valid.replace(i.MONGO, "mongodb"), valid + "-prod",
                    valid.replace(i.MONGO, "prod," + i.MONGO), valid.replace("user:pass@", "")]:
            self.assertFalse(i.check_uri(url, db))

    def test_shared_network(self):
        net = {"Internal": True, "Name": "test", "Containers": {"id": {}}}
        target = {"Name": "/" + i.MONGO, "Id": "id", "HostConfig": {},
                  "NetworkSettings": {"Networks": {"test": {}}}, "State": {"Status": "running"}}
        self.assertEqual(i.network_issues(net, target), [])
        self.assertTrue(i.network_issues(net, None))
        target["NetworkSettings"]["Networks"]["shared"] = {}
        self.assertTrue(i.network_issues(net, target))


class LabTests(TestCase):
    def test_closed_inventory(self):
        import lab
        for key in ("tinnten-cron", "assistant-task-worker", "campaign-email-worker", "subscription-worker"):
            with self.assertRaises(lab.Mismatch):
                lab.name_for(key)
        self.assertTrue(all(lab.image_for(k).startswith("sha256:") for k in lab.MEMORY))
        self.assertEqual(lab.name_for("mongo"), i.MONGO)

    def test_reject_untrusted_network(self):
        import lab
        from unittest.mock import patch
        net = {"Name": lab.NET, "Labels": {lab.LABEL: "mine"}, "Internal": True,
               "EnableIPv6": False, "Driver": "bridge", "Options": {lab.MODE: "isolated"}, "Containers": {}}
        with patch.object(lab, "inspect", return_value=net):
            lab.verify_network({"owner": "mine"})
            with self.assertRaises(lab.Mismatch):
                lab.verify_network({"owner": "foreign"})
            net["Containers"]["peer"] = {"Name": "prod"}
            with self.assertRaises(lab.Mismatch):
                lab.verify_network({"owner": "mine"})

    def test_no_old_storage(self):
        import lab
        from unittest.mock import patch
        c = {"Name": "/" + i.MONGO, "Config": {"Labels": {lab.LABEL: "mine"}},
             "Image": lab.MONGO_IMAGE, "HostConfig": {"Privileged": False, "NetworkMode": lab.NET,
             "Tmpfs": lab.TMP["mongo"], "RestartPolicy": {"Name": "no"}}, "Mounts": [],
             "NetworkSettings": {"Networks": {lab.NET: {}}}, "State": {"Running": True}}
        with patch.object(lab, "inspect", return_value=c):
            lab.verify_container("mongo", {"owner": "mine"})
            for kind in ("bind", "volume"):
                c["Mounts"] = [{"Type": kind}]
                with self.assertRaises(lab.Mismatch):
                    lab.verify_container("mongo", {"owner": "mine"})

    def test_api_without_legacy_env(self):
        from api import settings
        state = {k: "fake" for k in ["api","redis","rabbitmq","storage","client"]}
        env = settings(state)
        self.assertTrue(i.check_uri(env["MONGO_URI"], "tinnten-test"))
        self.assertEqual(env["KEYCLOAK_ISSUER"], "http://auth.tinnten.localhost:18080/realms/tinnten-realm")
        for key in ("CODING_PERSISTENT_CONFIG_FILE", "CODING_WORKER_SECRET", "STRIPE_SECRET_KEY"):
            self.assertNotIn(key, env)
        for key in ("DISABLE_AUTO_CAMPAIGN_WORKER", "DISABLE_AUTO_CAMPAIGN_DISPATCHER"):
            self.assertEqual(env[key], "true")
        self.assertEqual(env["SMTP_HOST"], "mailpit")
        self.assertEqual(env["AMAZON_MAIL_HOST"], "mailpit")

    def test_hosted_mcp(self):
        from mcp import config
        state = {"client": "fake", "mcp": "fake"}
        for runtime in (True, False):
            env = config(state, runtime)
            self.assertEqual(env["MCP_ENVIRONMENT"], "staging")
            self.assertTrue(i.check_uri(env["MONGO_URL"], "tinnten-mcp-test"))
            if runtime:
                self.assertEqual(env["MCP_AUTH_MODE"], "jwt")
                self.assertNotIn("KEYCLOAK_CLIENT_SECRET", env)
            else:
                self.assertNotIn("TINNTEN_MCP_REGISTRY_TOKEN", env)

    def test_loopback_allowlist(self):
        import access
        self.assertEqual(set(access.TARGETS), {15001, 18080, 18025, 18095, 19000})
        self.assertEqual({host for host, _ in access.TARGETS.values()},
                         {"127.0.0.1", "keycloak", "mailpit", "mcp-web", "storage"})

    def test_chat_cannot_inherit_scheduler_or_directory_access(self):
        import chat
        s = {k: "fake" for k in ["api","redis","rabbitmq","storage","client"]}
        self.assertEqual(set(chat.WORKERS), set(chat.PLAN["groups"]["v20-chat"]))
        with self.assertRaises(chat.Mismatch):
            chat.worker_settings(s, "assistant-task-worker")
        for worker in chat.WORKERS:
            env = chat.worker_settings(s, worker)
            self.assertNotIn("ADMIN_PASSWORD", env)
            self.assertNotIn("MCP_RUNTIME_SERVICE_TOKEN", env)
            self.assertEqual(env["ASSISTANT_TASKS_WORKER_ENABLED"], "false")
            self.assertEqual(env["CODING_TASKS_ENABLED"], "false")
            if worker == "conversation-v20-memory-worker":
                self.assertEqual(env["V20_RUNTIME_JOB_TYPES"].split(","), chat.PLAN["memory_jobs"])
