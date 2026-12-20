"""Clean-room test services. No legacy volumes, credentials, or published ports."""
import argparse
import json
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from isolation import MONGO, DATABASES, network_issues
from preview import LOCK, PLAN, Mismatch, require

NET = "tinnten-isolated-test-net"
LABEL = "tinnten.test.owner"
STATE = Path("/run/tinnten-isolated-test")
MONGO_IMAGE = "sha256:c20972d6afe30795beeb37beefeabca3a85f51d828cc2b9c21bc14c8bf480661"
MCP_REVISION = "c0311a3ef93037765bdc16f499e3eaa2f6c3ed2c"
MCP_APP = "sha256:485eec1ef5f205ee9895bc3452f325dda9d9f5500ee45a388b36ca35ec99f91d"
MCP_WEB = "sha256:05a4b37c9e1341e24f9248c1e08ed9be007bc11b63d26e7a8dc3c41b06bd754e"
MODE = "com.docker.network.bridge.gateway_mode_ipv4"
MEMORY = {"mongo": 1536, "redis": 160, "rabbitmq": 640, "postgres": 384, "mailpit": 128,
          "storage": 512, "elasticsearch": 1536, "keycloak": 1152}
CORE = tuple(MEMORY)
MEMORY.update({"tinnten-server": 2048, "api": 2048, "tinnten-mpc-control-api": 512,
               "tinnten-mpc-runtime": 512, "tinnten-mcp-web": 128})
MEMORY.update({name: 768 for name in PLAN["groups"]["v20-chat"]})
ALIASES = {"keycloak": "auth.tinnten.localhost", "tinnten-mpc-control-api": "control-api",
           "tinnten-mpc-runtime": "mcp-runtime", "tinnten-mcp-web": "mcp-web"}
TMP = {"mongo": {"/data/db": 768, "/data/configdb": 16, "/run/key": 1},
       "redis": {"/data": 48}, "postgres": {"/var/lib/postgresql/data": 192},
       "rabbitmq": {"/var/lib/rabbitmq": 128}, "storage": {"/data": 192},
       "elasticsearch": {"/usr/share/elasticsearch/data": 512}}


def call(*args, data=None, env=None, timeout=45):
    result = subprocess.run(["docker", *args], input=data, capture_output=True, text=True,
                            env={**os.environ, **(env or {})}, timeout=timeout)
    require(result.returncode == 0, f"docker {args[0]} failed")
    return result.stdout.strip()


def inspect(kind, name):
    record, = json.loads(call("inspect", "--type", kind, name))
    return record


def fresh_credentials():
    return {key: secrets.token_hex(24) for key in
            ["owner", "root", *DATABASES, "redis", "rabbitmq", "postgres", "storage", "keycloak", "client"]}


class Rehearsal(dict):
    """A disposable identity constructed in memory, never loaded from the active lab."""

    def __init__(self):
        super().__init__(fresh_credentials())
        self.prefix = "tinnten-replay-" + secrets.token_hex(10)
        self.created = {}


def network_for(state):
    return state.prefix + "-net" if isinstance(state, Rehearsal) else NET


def name_for(key, state=None):
    require(key in MEMORY, "service not allowed")
    if isinstance(state, Rehearsal):
        return state.prefix + "-" + key
    return MONGO if key == "mongo" else "tinnten-isolated-test-" + key


def image_for(key):
    if key in PLAN["groups"]["mcp"]:
        return MCP_WEB if key == "tinnten-mcp-web" else MCP_APP
    if key in ("api", "conversation-v20-turn-worker"):
        key = "tinnten-server"
    return MONGO_IMAGE if key == "mongo" else LOCK["services"][key]["image"]


def verify_network(state):
    network = network_for(state)
    net = inspect("network", network)
    require(net["Name"] == network and net["Labels"].get(LABEL) == state["owner"]
            and net["Driver"] == "bridge" and net["Internal"] and not net["EnableIPv6"]
            and net["Options"].get(MODE) == "isolated", "unsafe network")
    allowed = {name_for(k, state) for k in MEMORY}
    require(all(c["Name"] in allowed for c in net["Containers"].values()), "unknown peer")
    ids = list(net["Containers"])
    records = json.loads(call("inspect", "--type", "container", *ids)) if ids else []
    by_name = {"/" + name_for(k, state): k for k in MEMORY}
    for record in records:
        key = by_name.get(record["Name"])
        require(key and record["Image"] == image_for(key) and not record["HostConfig"]["Privileged"]
                and not record["HostConfig"].get("PortBindings") and not record["HostConfig"].get("Binds")
                and all(m["Type"] == "tmpfs" for m in record["Mounts"]), "unexpected peer configuration")
        require(record["Config"]["Labels"].get(LABEL) == state["owner"] and
                set(record["NetworkSettings"]["Networks"]) == {network}, "foreign or bridged peer")
    return net


def verify_container(key, state, running=True):
    network = network_for(state)
    c = inspect("container", name_for(key, state))
    host = c["HostConfig"]
    require(c["Name"] == "/" + name_for(key, state) and c["Config"]["Labels"].get(LABEL) == state["owner"]
            and c["Image"] == image_for(key) and not host["Privileged"]
            and not host.get("PortBindings") and host["NetworkMode"] == network
            and set(c["NetworkSettings"]["Networks"]) == {network}
            and not host.get("Binds") and all(m["Type"] == "tmpfs" for m in c["Mounts"])
            and set(host.get("Tmpfs") or {}) == set(TMP.get(key, {}))
            and host["RestartPolicy"]["Name"] == "no", key + " containment failed")
    require(not running or c["State"]["Running"], key + " stopped")
    return c


def create(key, state, env, cmd=(), entry=None):
    verify_network(state)
    name = name_for(key, state)
    if key in PLAN["groups"]["mcp"]:
        image = inspect("image", image_for(key))
        require(image["Config"]["Labels"].get("org.opencontainers.image.revision") == MCP_REVISION,
                "MCP image revision mismatch")
    args = ["create", "--pull=never", "--name", name, "--hostname", key, "--network", network_for(state),
            "--network-alias", key, "--label", LABEL + "=" + state["owner"],
            "--restart=no", "--memory", str(MEMORY[key]) + "m", "--cpus", "1",
            "--pids-limit", "384", "--security-opt", "no-new-privileges",
            "--log-opt", "max-size=4m", "--log-opt", "max-file=2"]
    if isinstance(state, Rehearsal):
        args.extend(["--memory-swap", str(MEMORY[key]) + "m"])
        if key == "api" or key in PLAN["groups"]["v20-chat"]:
            # Node must not be the PID 1 signal target in the disposable stack.
            args.append("--init")
        if key == "mongo":
            args.extend(["--network-alias", MONGO])
    if key in ALIASES:
        args.extend(["--network-alias", ALIASES[key]])
    for path, size in TMP.get(key, {}).items():
        args.extend(["--tmpfs", f"{path}:rw,nosuid,nodev,size={size}m,mode=1777"])
    for var in env:
        args.extend(["--env", var])
    if entry:
        args.extend(["--entrypoint", entry])
    cid = call(*args, image_for(key), *cmd, env=env)
    if isinstance(state, Rehearsal):
        state.created[key] = cid
    record = verify_container(key, state, running=False)
    require(cid == record["Id"] and record["State"]["Status"] == "created", "creation mismatch")
    call("start", cid)
    print(key, "started", flush=True)


def initialize():
    require(not STATE.exists(), "lab exists, use check")
    require(subprocess.check_output(["stat", "-f", "-c", "%T", "/run"]).strip() == b"tmpfs",
            "private runtime filesystem required")
    require(not call("network", "ls", "--filter", "name=^" + NET + "$", "-q"), "network exists")
    for k in MEMORY:
        require(not call("ps", "-aq", "--filter", "name=^/" + name_for(k) + "$"), k + " already exists")
        require(inspect("image", image_for(k))["Id"] == image_for(k), k + " image unavailable")
    available = int(Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0])
    require(available > 12 * 1024 * 1024, "low memory")
    os.umask(0o077)
    STATE.mkdir(mode=0o700)
    state = fresh_credentials()
    with (STATE / "private.json").open("x") as f:
        json.dump(state, f)
    call("network", "create", "--internal", "--driver", "bridge", "--opt", MODE + "=isolated",
         "--label", LABEL + "=" + state["owner"], NET)
    return start_mongo(state)


def start_mongo(state):
    create("mongo", state, {}, ("-ec", """
umask 077
openssl rand -base64 48 > /run/key/rs
chown mongodb:mongodb /run/key/rs /data/db /data/configdb
exec gosu mongodb mongod --bind_ip_all --auth --keyFile /run/key/rs --replSet testRs --wiredTigerCacheSizeGB 0.25
"""), "bash")
    return state


def mongo(state, js):
    # Input only over stdin. Never print shell output, URIs or credentials.
    net = verify_network(state)
    target = verify_container("mongo", state)
    require(not network_issues(net, target, expected_name=name_for("mongo", state)), "not a dedicated ephemeral instance")
    result = subprocess.run(["docker", "exec", "-i", target["Id"], "mongosh",
                             "--quiet", "--nodb", "--file", "/dev/stdin"],
                            input=js + '\nprint("LAB_OK")\n', capture_output=True, text=True, timeout=60)
    if result.returncode:
        import re
        print("step", re.findall(r"^STEP_[A-Z]+$", result.stdout, re.M)[-1:],
              "error", re.findall(r"^(?:Mongo|Type|Reference|Syntax)[A-Za-z]*Error", result.stderr, re.M)[:1])
        for marker in ("not defined", "Authentication failed", "not authorized",
                       "not a function", "ECONNREFUSED", "not primary", "already exists",
                       "SyntaxError", "AssertionError", "timed out", "ENOTFOUND"):
            if marker in result.stderr + result.stdout:
                raise Mismatch("lab bootstrap failure: " + marker)
        raise Mismatch("lab database command failed")
    output = result.stdout.strip()
    require(output.endswith("LAB_OK"), "MongoDB verification failed")


def bootstrap(state, initiate=False):
    verify_container("mongo", state)
    start = 'const a = new Mongo("mongodb://127.0.0.1:27017/?directConnection=true").getDB("admin");\n'
    setup = start
    if initiate:
        setup += """
const init = a.runCommand({replSetInitiate:{_id:"testRs",members:[{_id:0,host:"tinnten-mongodb-public:27017"}]}});
if (!init.ok && ![23,13].includes(init.code)) throw Error("replSet unavailable");
"""
    setup += """
print("STEP_PRIMARY");
for(let i=0;i<60 && !a.hello().isWritablePrimary;i++) sleep(500);
const pwd=ROOT_PASSWORD;
print("STEP_AUTH");
let ok=false;
try {const auth=a.auth("labAdmin",pwd); ok=auth===1 || auth.ok===1;} catch {}
if (!ok) {
    print("STEP_CREATE");
    a.createUser({user:"labAdmin",pwd,roles:["root"]});
    a.auth("labAdmin",pwd);
}
""".replace("ROOT_PASSWORD", json.dumps(state["root"]))
    setup += 'print("STEP_ROLES");\n'
    for role, db in DATABASES.items():
        setup += f'if(!a.getSiblingDB("{db}").getUser("{role}")) a.getSiblingDB("{db}").createUser({{user:"{role}",pwd:"{state[role]}",roles:["readWrite"]}});\n'
    mongo(state, setup)


def verify_db(state):
    net = verify_network(state)
    target = verify_container("mongo", state)
    require(not network_issues(net, target, expected_name=name_for("mongo", state)), "database network mismatch")
    for role, db in DATABASES.items():
        uri = f"mongodb://{role}:{state[role]}@{MONGO}:27017/{db}?authSource={db}&replicaSet=testRs"
        mongo(state, "const d = new Mongo(" + json.dumps(uri) + ").getDB(" + json.dumps(db) + ");" + """
function equal(a,b){ if(a!==b) throw Error("AssertionError"); }
print("STEP_READ");
const roles = d.runCommand({connectionStatus:1}).authInfo.authenticatedUserRoles;
equal(roles.length, 1);
equal(roles[0].role,"readWrite");
equal(roles[0].db,d.getName());
equal(d.hello().setName,"testRs");
print("STEP_TX");
const session = d.getMongo().startSession();
session.startTransaction();
const probe=session.getDatabase(d.getName()).getCollection("__isolation_probe");
probe.insertOne({check:true});
equal(probe.countDocuments({check:true}),1);
session.abortTransaction();
session.endSession();
equal(d.getCollection("__isolation_probe").countDocuments({}),0);
""")
        print(db, "single readWrite role, transaction rolled back", flush=True)


def core(state):
    verify_db(state)
    create("redis", state, {"REDIS_PASSWORD": state["redis"]},
           ("-ec", 'exec redis-server --requirepass "$REDIS_PASSWORD" --save "" --maxmemory 64mb'), "sh")
    create("rabbitmq", state, {"RABBITMQ_DEFAULT_USER": "lab", "RABBITMQ_DEFAULT_PASS": state["rabbitmq"],
                               "RABBITMQ_DEFAULT_VHOST": "test", "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS": "+S 2:2"})
    create("postgres", state, {"POSTGRES_USER": "lab", "POSTGRES_DB": "keycloak",
                               "POSTGRES_PASSWORD": state["postgres"]})
    create("mailpit", state, {})
    create("storage", state, {"RUSTFS_VOLUMES": "/data", "RUSTFS_ACCESS_KEY": "lab-storage",
                              "RUSTFS_SECRET_KEY": state["storage"], "RUSTFS_ADDRESS": ":9000"})
    create("elasticsearch", state, {"discovery.type": "single-node", "xpack.security.enabled": "false",
                                    "ES_JAVA_OPTS": "-Xms384m -Xmx384m", "ingest.geoip.downloader.enabled": "false"})
    create("keycloak", state, {"KEYCLOAK_ADMIN": "lab", "KEYCLOAK_ADMIN_PASSWORD": state["keycloak"],
                               "KC_DB": "postgres", "KC_DB_URL": "jdbc:postgresql://postgres:5432/keycloak",
                               "KC_DB_USERNAME": "lab", "KC_DB_PASSWORD": state["postgres"],
                               "KC_HOSTNAME_URL": PLAN["issuer"].split("/realms/")[0],
                               "KC_HOSTNAME_STRICT_HTTPS": "false", "KC_HTTP_PORT": "18080",
                               "JAVA_OPTS_APPEND": "-XX:MaxRAMPercentage=55 -XX:ActiveProcessorCount=2"},
           ("start-dev",))


def derive(state, purpose):
    return hashlib.sha256((state["client"] + ":" + purpose).encode()).hexdigest()


def probe(state):
    verify_db(state)
    for key in CORE:
        verify_container(key, state)
    js = Path(__file__).with_name("probe.cjs").read_text()
    proc = subprocess.run(["docker", "run", "--rm", "-i", "--pull=never", "--network", network_for(state),
                           "--cap-drop=ALL", "--read-only", "--memory=256m", "--cpus=0.5",
                           "--entrypoint", "node", image_for("tinnten-server"), "-e", js],
                          input=json.dumps({"admin": state["keycloak"], "client": state["client"],
                                            "reader": derive(state, "reader"), "password": derive(state, "test-login")}),
                          text=True, timeout=60)
    require(proc.returncode == 0, "probe failed")


def load():
    require(STATE.stat().st_uid == 0 and STATE.stat().st_mode & 0o077 == 0 and
            not STATE.is_symlink(), "invalid runtime directory")
    private = STATE / "private.json"
    require(not private.is_symlink() and private.is_file() and private.stat().st_uid == 0 and
            private.stat().st_mode & 0o077 == 0, "unsafe state file")
    return json.loads(private.read_text())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("init", "resume", "core", "check", "probe"))
    action = parser.parse_args().action
    try:
        if action == "init":
            current = initialize()
            time.sleep(3)
            bootstrap(current, initiate=True)
            verify_db(current)
        elif action == "resume":
            current = load()
            bootstrap(current)
            verify_db(current)
        elif action == "probe":
            probe(load())
        elif action == "core":
            core(load())
        else:
            current = load()
            verify_db(current)
            for key in CORE:
                verify_container(key, current)
            print("All core containers running on isolated network")
    except Mismatch as exc:
        sys.exit(str(exc))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit("Lab blocked: " + type(exc).__name__)
