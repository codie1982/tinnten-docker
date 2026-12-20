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
