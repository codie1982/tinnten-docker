"""Resolve the pinned test stack on its host. No service lifecycle operations."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = Path("/root/tinnten-test")
PLAN = json.loads((HERE / "plan.json").read_text())
LOCK = json.loads((HERE / "baseline.json").read_text())
PROJECT = PLAN["project"]
NETWORK = PLAN["network"]
GROUPS = PLAN["groups"]
TURN, MEMORY, OUTBOX = GROUPS["v20-chat"]
API = "tinnten-server"


class Mismatch(Exception):
    """Only fixed messages and public service names may be reported."""


def require(ok, reason):
    if not ok:
        raise Mismatch(reason)


def docker(*args, data=None):
    result = subprocess.run(
        ["docker", *args], input=data, capture_output=True, text=True, timeout=45
    )
    # Even Compose warnings and parse errors may contain interpolated credentials.
    require(result.returncode == 0, f"docker {args[0]} failed")
    return json.loads(result.stdout)


def layers(name, container):
    labels = container["Config"]["Labels"]
    require(labels["com.docker.compose.project"] == PROJECT and
            labels["com.docker.compose.service"] == name, "wrong container")
    files = labels["com.docker.compose.project.config_files"].split(",")
    lock = LOCK["layers"][LOCK["services"][name]["layers"]]
    require(len(files) == lock["files"], "layer count changed")
    relative = [str(Path(f).resolve(strict=True).relative_to(ROOT)) for f in files]
    require(relative[0] == "compose.json" and
            sha256("\n".join(relative).encode()).hexdigest() == lock["order"],
            "unexpected source or layer order")
    digest = sha256()
    for path in files:
        digest.update(sha256(Path(path).read_bytes()).digest())
    require(digest.hexdigest() == lock["contents"], "layer contents changed")
    return tuple(files)


def environment(entries):
    # Inspect can contain a bare key for an unset Compose variable.
    values = {}
    for item in entries or []:
        key, sep, value = item.partition("=")
        values[key] = value if sep else None
    return values


def compare(name, model, container, image):
    service = model["services"][name]
    cfg = container["Config"]
    require(container["Image"] == image["Id"] == LOCK["services"][name]["image"]
            and cfg["Image"] == service["image"], "image drift")
    for field, key in [("command", "Cmd"), ("entrypoint", "Entrypoint")]:
        expected = service.get(field)
        if expected is None:
            expected = image["Config"].get(key)
        require((expected or []) == (cfg.get(key) or []), field + " drift")
    require(set(container["NetworkSettings"]["Networks"]) == {NETWORK} and
            set(service["networks"]) == {"test"} and
            model["networks"]["test"]["name"] == NETWORK, "network drift")
    ports = {(str(p["target"]) + "/" + p["protocol"], p["host_ip"], str(p["published"]))
             for p in service.get("ports", [])}
    actual = {(key, p["HostIp"], p["HostPort"])
              for key, bindings in (container["HostConfig"]["PortBindings"] or {}).items()
              for p in bindings or []}
    require(ports == actual and all(ip == "127.0.0.1" for _, ip, _ in ports),
            "port drift or non-loopback binding")
    mounts = set()
    for m in service.get("volumes", []):
        if m["type"] == "bind":
            path = Path(m["source"]).resolve(strict=True)
            require(ROOT in path.parents and not path.is_socket(), "unsafe bind")
            source = str(path)
        else:
            require(m["type"] == "volume", "unexpected mount")
            source = model["volumes"][m["source"]]["name"]
            require(source.startswith(PROJECT + "_"), "non-test volume")
        mounts.add((source, m["target"], bool(m.get("read_only"))))
    require(mounts == {(m.get("Name") or m["Source"], m["Destination"], not m["RW"])
                       for m in container["Mounts"]}, "mount drift")
    deps = set(service.get("depends_on", {}))
    label = cfg["Labels"].get("com.docker.compose.depends_on", "")
    recorded = {item.split(":")[0] for item in label.split(",") if item}
    require(deps == set(PLAN["dependencies"].get(name, [])), "unexpected dependency")
    # The recorded API label is empty. Keep its declared requirements.
    require(recorded == deps or (name == API and not recorded), "dependency drift")
    require(not any(service.get(k) for k in ("secrets", "configs", "privileged",
                "devices", "build", "volumes_from", "use_api_socket")), "unexpected access")
    env = service.get("environment", {})
    actual_env = environment(cfg.get("Env"))
    inherited = environment(image["Config"].get("Env"))
    expected = {**inherited, **env}
    changed = {k for k in actual_env.keys() | expected.keys()
               if actual_env.get(k) != expected.get(k)}
    allowed = set()
    if name in (API, OUTBOX):
        allowed = {"CODING_V20_PERSISTENT_TEST_MAX_TOKENS"}
    if name in GROUPS["mcp"] or name == "tinnten-cron":
        allowed = {"EMBEDDING_URL", "EMBEDDING_BASE_URL"}
    require(changed <= allowed, "unexpected environment drift")
    for key in changed & {"EMBEDDING_URL", "EMBEDDING_BASE_URL"}:
        require(urlsplit(actual_env[key]).hostname in ("embedding", "tinnten-embedding"),
                "unexpected embedding host")
        env[key] = actual_env[key]
    return len(changed), recorded != deps


def candidate(name, source):
    require(name not in PLAN["deferred"], "deferred service")
    service = deepcopy(source)
    service.update(restart="no", pull_policy="never")
    if name == API or name in GROUPS["v20-chat"]:
        env = service["environment"]
        require(env["KEYCLOAK_ISSUER"] == PLAN["issuer"], "issuer mismatch")
        require(urlsplit(env["MONGO_URI"]).path == "/tinnten-test" and
                env["DB_TINNTEN"] == "tinnten-test", "server database mismatch")
        for key in list(env):
            if key.startswith("CODING_"):
                del env[key]
        env.update(PLAN["server_environment"])
        service["volumes"] = [m for m in service.get("volumes", [])
                              if m["target"] != "/coding-private"]
        require(not any("persistent-public-pilot" in m["source"]
                        for m in service["volumes"]), "pilot bind retained")
        if name == MEMORY:
            require(env["V20_RUNTIME_JOB_TYPES"].split(",") == PLAN["memory_jobs"],
                    "unexpected memory jobs")
        if name == TURN:
            service["command"] = ["node", "src/workers/conversationV20TurnWorker.js"]
    if name in ("tinnten-mpc-control-api", "tinnten-mpc-runtime"):
        env = service["environment"]
        require(env["MCP_ENVIRONMENT"] == "staging" and
                env["MCP_AUTH_ISSUER"] == PLAN["issuer"] and
                env["MCP_AUTH_JWKS_URL"].startswith(PLAN["issuer"] + "/") and
                urlsplit(env["MONGO_URL"]).path == "/tinnten-mcp-test" and
                env["MONGO_DB"] == "tinnten-mcp-test", "MCP target mismatch")
    return service


def resolve(names):
    # Fetch only explicitly selected containers and their test dependencies.
    records = docker("inspect", "--type", "container",
                     *(f"{PROJECT}-{n}-1" for n in names))
    by_files = {}
    counts = {}
    for name, record in zip(names, records, strict=True):
        files = layers(name, record)
        counts[name] = len(files)
        by_files.setdefault(files, []).append(name)
    models = {}
    for files, selected in by_files.items():
        flags = [arg for f in files for arg in ("-f", f)]
        model = docker("compose", "-p", PROJECT, *flags, "config", "--format", "json", *selected)
        models.update(dict.fromkeys(selected, model))
    tags = sorted({models[n]["services"][n]["image"] for n in names})
    images = dict(zip(tags, docker("image", "inspect", *tags), strict=True))
    for name, record in zip(names, records, strict=True):
        model = models[name]
        service = model["services"][name]
        image = images[service["image"]]
        try:
            drift, deps = compare(name, model, record, image)
        except Mismatch as error:
            raise Mismatch(f"{name}: {error}") from None
        print(name, record["Image"][7:19], "layers", counts[name],
              "env differences", drift, "dependency difference", deps,
              "state", record["State"]["Status"], flush=True)
    return models


def assemble(groups, models):
    services = {}
    volumes = {}
    pending = [n for group in groups for n in GROUPS[group]]
    while pending:
        name = pending.pop()
        if name in services:
            continue
        if name in PLAN["deferred"]:
            print(name, "HELD", PLAN["deferred"][name])
            continue
        base = OUTBOX if name == TURN else name
        model = models[base]
        service = candidate(name, model["services"][base])
        for mount in service.get("volumes", []):
            if mount["type"] == "volume":
                key = mount["source"]
                volumes[key] = {"external": True, "name": model["volumes"][key]["name"]}
        services[name] = service
        pending.extend(service.get("depends_on", {}))
    return {"name": PROJECT, "services": services, "volumes": volumes,
            "networks": {"test": {"external": True, "name": NETWORK}}}


def selection(groups):
    """Inspect the original cron definition but never schedule its dependencies."""

    names = {name for g in groups for name in GROUPS[g] if name in LOCK["services"]}
    pending = list(names - PLAN["deferred"].keys())
    while pending:
        deps = set(PLAN["dependencies"].get(pending.pop(), [])) - names
        pending.extend(deps)
        names.update(deps)
    return sorted(names)


def preview(groups):
    models = resolve(selection(groups))
    stack = assemble(groups, models)
    if not stack["services"]:
        print("No eligible services")
        return
    # Resolve the actual candidate a second time, without leaking the config to logs.
    data = json.dumps(stack).replace("$", "$$")
    checked = docker("compose", "-p", PROJECT, "-f", "-", "config", "--format", "json", data=data)
    require(set(checked["services"]) == set(stack["services"]), "service list changed")
    for name, service in stack["services"].items():
        for key in ("image", "command", "entrypoint", "environment", "ports", "networks",
                    "volumes", "depends_on", "pull_policy", "restart"):
            require(checked["services"][name].get(key) == service.get(key),
                    f"{name}: rendered {key} mismatch")
    print("Validated:", ", ".join(sorted(stack["services"])))
    if TURN in stack["services"]:
        print(TURN, "derived from Outbox, entry point not executed")
    print("Preview only. MongoDB, outbound access and pending jobs still require isolation.")
    return stack


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", required=True, action="append", choices=GROUPS)
    try:
        preview(parser.parse_args().group)
    except Mismatch as error:
        sys.exit("Blocked: " + str(error))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        sys.exit("Blocked: unavailable or invalid test configuration (" + type(error).__name__ + ")")
