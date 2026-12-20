"""Remote-only V20 acceptance. All writes are confined to disposable containers."""
from contextlib import ExitStack
from pathlib import Path
import json
import secrets
import subprocess
import tempfile
import time

from accept import verify_api
from lab import (MODE, MONGO, MONGO_IMAGE, PLAN, call, image_for, inspect, load, require,
                 verify_container, verify_network)


def run():
    state = load()
    verify_api(state)
    for worker in PLAN["groups"]["v20-chat"]:
        verify_container(worker, state)
    before = set(verify_network(state)["Containers"])
    require(Path("server/tests/integration/assistant-tasks/scheduledChain.remote.mjs").is_file()
            and Path("server/workflow-engine/src/engine/WorkflowEngine.js").is_file()
            and Path("cron/tests/managedTaskProfile.mjs").is_file(), "expected exported server and cron sources")
    available = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                         if line.startswith("MemAvailable:")))
    require(available > 6 * 1024 * 1024, "insufficient memory")
    name = "tinnten-task-fixture-" + secrets.token_hex(8)
    with ExitStack() as cleanup:
        net = call("network", "create", "--internal", "--driver", "bridge", "--opt", MODE + "=isolated", name)
        cleanup.callback(call, "network", "rm", net)
        network = inspect("network", net)
        require(network["Internal"] and network["Options"][MODE] == "isolated"
                and not network["EnableIPv6"] and not network["Containers"], "unsafe task network")

        def create(image, alias, memory, *args, env=None):
            cid = call("create", "--pull=never", "--network", name, "--network-alias", alias,
                       "--label", "tinnten.task.fixture=" + name, "--memory", str(memory) + "m",
                       "--memory-swap", str(memory) + "m", "--cpus=2" if alias == "auth.tinnten.localhost" else "--cpus=1", "--pids-limit=256",
                       *(arg for key in (env or {}) for arg in ("--env", key)),
                       *args[:args.index("--")], image, *args[args.index("--")+1:], env=env)
            cleanup.callback(call, "rm", "-fv", cid)
            c = inspect("container", cid)
            require(c["Image"] == image and c["Id"] == cid and not c["HostConfig"]["Privileged"]
                    and set(c["NetworkSettings"]["Networks"]) == {name} and not c["HostConfig"].get("PortBindings")
                    and not c["HostConfig"].get("Binds") and not c["Mounts"], "unexpected task container")
            return cid

        client, api_pwd, cron_pwd = (secrets.token_hex(32) for _ in range(3))
        host = PLAN["issuer"].split("/realms/")[0]
        admin = secrets.token_hex(32)
        auth = create(image_for("keycloak"), "auth.tinnten.localhost", 1152, "--", "start-dev",
                      env={"KEYCLOAK_ADMIN": "fixture", "KEYCLOAK_ADMIN_PASSWORD": admin, "KC_DB": "dev-mem",
                           "KC_HOSTNAME_URL": host, "KC_HOSTNAME_STRICT_HTTPS": "false", "KC_HTTP_PORT": "18080",
                           "JAVA_OPTS_APPEND": "-XX:MaxRAMPercentage=55 -XX:ActiveProcessorCount=2"})
        tmp = Path(cleanup.enter_context(tempfile.TemporaryDirectory()))
        call("start", auth)
        mongo = create(MONGO_IMAGE, MONGO, 1200, "--tmpfs=/data/db:size=512m", "--tmpfs=/data/configdb:size=16m",
                       "--tmpfs=/run/key:size=1m", "--entrypoint", "bash", "--", "-ec", """
umask 077
openssl rand -base64 48 > /run/key/rs
chown mongodb:mongodb /run/key/rs /data/db /data/configdb
exec gosu mongodb mongod --bind_ip_all --auth --keyFile /run/key/rs --replSet taskFixture --wiredTigerCacheSizeGB 0.25
""")
        call("start", mongo)
        redis = create(image_for("redis"), "redis", 128, "--tmpfs=/data:size=32m", "--",
                       "redis-server", "--save", "", "--appendonly", "no", "--requirepass", api_pwd)
        call("start", redis)
        donor = create(image_for("tinnten-cron"), "deps", 128, "--")
        call("cp", donor + ":/app/node_modules/node-cron", str(tmp / "node-cron"))
        env = {**PLAN["server_environment"], "NODE_ENV": "test", "ASSISTANT_TASK_REMOTE_TEST": "1",
               "ASSISTANT_TASKS_V20_ENABLED": "true", "ASSISTANT_TASK_CALLBACK_BASE_URL": "http://127.0.0.1:15001/api/v10",
               "CRON_SERVICE_URL": "http://127.0.0.1:5005", "KEYCLOAK_BASE_URL": host, "REALM": "tinnten-realm",
               "SERVICES_CLIENT_ID": "task-fixture", "SERVICES_CLIENT_SECRET": client,
               "CLIENT_ID": "task-fixture", "CLIENT_SECRET": client, "LOG_LEVEL": "error",
               "REDIS_HOST": "redis", "REDIS_PASSWORD": api_pwd, "REDIS_PORT": "6379",
               "DB_TINNTEN": "tinnten-test", "AWS_EC2_METADATA_DISABLED": "true",
               "MONGO_URI": f"mongodb://api:{api_pwd}@{MONGO}:27017/tinnten-test?replicaSet=taskFixture",
               "TASK_CRON_URI": f"mongodb://cron:{cron_pwd}@{MONGO}:27017/tinnten-cron-test?replicaSet=taskFixture"}
        app = create(image_for("api"), "task-test", 2048, "--cap-drop=ALL", "--entrypoint", "sh",
                     "--", "-ec", "mkdir /work; ln -s /app/node_modules /work/node_modules; exec sleep 480", env=env)
        call("start", app)
        time.sleep(3)
        call("exec", app, "mkdir", "-p", "/work/cron/node_modules")
        call("cp", str(tmp / "node-cron"), app + ":/work/cron/node_modules/")
        for folder in ["server", "cron"]:
            call("cp", folder, app + ":/work/", timeout=75)
        setup = """
const a=db.getSiblingDB("admin");
if(!rs.initiate({_id:"taskFixture",members:[{_id:0,host:"tinnten-mongodb-public:27017"}]}).ok) quit(2);
for(let i=0;i<60 && !a.hello().isWritablePrimary;i++) sleep(500);
if(!a.hello().isWritablePrimary) quit(3);
const pwd=ROOT;
a.createUser({user:"bootstrap",pwd,roles:["root"]});
a.auth("bootstrap",pwd);
a.getSiblingDB("tinnten-test").createUser({user:"api",pwd:API,roles:["readWrite"]});
a.getSiblingDB("tinnten-cron-test").createUser({user:"cron",pwd:CRON,roles:["readWrite"]});
print("USERS_READY");
""".replace("ROOT", json.dumps(secrets.token_hex(32))).replace("API", json.dumps(api_pwd)).replace("CRON", json.dumps(cron_pwd))
        out = call("exec", "-i", mongo, "mongosh", "--quiet", "--file", "/dev/stdin", data=setup)
        require("USERS_READY" in out, "fixture roles missing")
        require(set(inspect("network", net)["Containers"]) == {app, mongo, auth, redis}, "foreign fixture peer")
        print("PASS private network, separate replica and database users", flush=True)
        for attempt in range(180):
            ready = call("exec", app, "node", "-e",
                         'fetch("' + host + '/realms/master/.well-known/openid-configuration").then(r=>console.log(r.status)).catch(e=>console.log(e.cause?.code || "offline"))')
            if ready == "200":
                break
            if attempt % 20 == 0:
                print("Waiting for temporary Keycloak", attempt, ready, flush=True)
            if not inspect("container", auth)["State"]["Running"]:
                for line in call("logs", "--tail", "50", auth).splitlines():
                    if "ERROR" in line and admin not in line:
                        print(line[:200])
                raise SystemExit("temporary auth exited")
            time.sleep(1)
        require(ready == "200", "temporary issuer offline")
        time.sleep(5)  # Admin creation can lag discovery on a cold start.
        outcome = call("exec", "--env", "FIXTURE_PASSWORD", app, "node", "-e", """
const base = process.env.KEYCLOAK_BASE_URL;
(async () => {
  const login = await fetch(base + "/realms/master/protocol/openid-connect/token", {
    method: "POST", body: new URLSearchParams({grant_type:"password",client_id:"admin-cli",
      username:"fixture",password:process.env.FIXTURE_PASSWORD})});
  if(!login.ok) return console.log("login", login.status, (await login.json()).error);
  const token = (await login.json()).access_token;
  const created = await fetch(base + "/admin/realms", {method:"POST",
    headers:{Authorization:"Bearer " + token, "Content-Type":"application/json"},
    body:JSON.stringify({realm:"tinnten-realm",enabled:true,sslRequired:"none",
      clients:[{clientId:"task-fixture",secret:process.env.SERVICES_CLIENT_SECRET,enabled:true,
        publicClient:false,standardFlowEnabled:false,serviceAccountsEnabled:true}]})});
  console.log("realm", created.status);
})().catch(err => console.log("bootstrap", err.name, err.cause?.code));
""", env={"FIXTURE_PASSWORD": admin})
        require(outcome == "realm 201", "temporary auth bootstrap " + outcome[:70])
        print("PASS temporary Keycloak realm created", flush=True)
        for directory, args in [("cron", ["--test", "tests/managedAssistantTasks.test.js"]),
                                ("server", ["tests/integration/assistant-tasks/scheduledChain.remote.mjs"])]:
            result = subprocess.run(["docker", "exec", "-w", "/work/" + directory, app, "node", *args],
                                    text=True, capture_output=True, timeout=135)
            for line in result.stdout.splitlines():
                if line.startswith(("PASS ", "# tests ", "# pass ", "# fail ", "# skipped ", "not ok ")):
                    print(line[:180], flush=True)
            if result.returncode:
                for line in result.stderr.splitlines()[-40:]:
                    if not any(s in line for s in (client, api_pwd, cron_pwd, "Bearer ", "access_token", "eyJ")):
                        print(line[:200])
                raise SystemExit("task suite failed")
    require(set(verify_network(state)["Containers"]) == before, "lab peers changed")
    verify_api(state)
    print("PASS disposable stack removed, isolated API and peer identities preserved")


if __name__ == "__main__":
    run()
