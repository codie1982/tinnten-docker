"""Read-only legacy audit. Never use a Mongo URI until the network is verified."""
from urllib.parse import urlsplit
from preview import API, LOCK, NETWORK, PROJECT, docker, Mismatch

MONGO = "tinnten-mongodb-public"
DATABASES = {"api": "tinnten-test", "cron": "tinnten-cron-test", "mcp": "tinnten-mcp-test"}


def network_issues(network, target, *, expected_name=MONGO):
    issues = []
    if not network.get("Internal"):
        issues.append("external routes enabled")
    if not target:
        issues.append("dedicated MongoDB missing")
        return issues
    if target["Name"] != "/" + expected_name or set(target["NetworkSettings"]["Networks"]) != {network["Name"]}:
        issues.append("MongoDB identity/network mismatch")
    if target["HostConfig"].get("PortBindings"):
        issues.append("published MongoDB port")
    if target["State"]["Status"] != "running":
        issues.append("MongoDB offline")
    if target["Id"] not in network["Containers"]:
        issues.append("MongoDB not on test network")
    return issues


def check_uri(value, db):
    url = urlsplit(value)
    return (url.scheme == "mongodb" and url.hostname == MONGO and url.port in (None, 27017)
            and url.path == "/" + db and bool(url.username and url.password)
            and "," not in url.netloc)


def audit():
    net, = docker("network", "inspect", NETWORK)
    try:
        target, = docker("inspect", "--type", "container", MONGO)
    except Mismatch:
        target = None
    issues = network_issues(net, target)
    print("legacy network:", issues or "check identity and privileges separately")
    print("shared MongoDB attached:", any(v["Name"] == "tinnten-mongodb"
                                         for v in net["Containers"].values()))
    names = list(LOCK["services"])
    records = docker("inspect", "--type", "container", *(f"{PROJECT}-{n}-1" for n in names))
    print("legacy running:", sum(bool(c["State"]["Running"]) for c in records))
    for n, c in zip(names, records, strict=True):
        env = dict(item.partition("=")[::2] for item in c["Config"]["Env"])
        if n in (API, "tinnten-cron", "tinnten-mpc-control-api", "tinnten-mpc-runtime"):
            kind = "mcp" if n.startswith("tinnten-mpc") else "api" if n == API else "cron"
            uri = env.get("MONGO_URL" if kind == "mcp" else "MONGO_URI", "")
            db = env.get("MONGO_DB" if kind == "mcp" else "DB_TINNTEN")
            print(n, "dedicated endpoint", check_uri(uri, DATABASES[kind]),
                  "DB name", db == DATABASES[kind], "coding", env.get("CODING_TASKS_ENABLED") == "true")
    print("Legacy stack held. No database connection attempted.")


if __name__ == "__main__":
    audit()
