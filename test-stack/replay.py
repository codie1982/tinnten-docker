"""Remote acceptance with a cold, private replica of the pinned application stack."""
from contextlib import contextmanager, ExitStack
import argparse
import json
from pathlib import Path
import re
import time

import api
import chat
import lab
import mcp
import mcp_smoke
import tasks
from accept import verify_api
from capacity import event, measure
from lab import call, inspect, require, verify_container, verify_network, image_for, Mismatch

HERE = Path(__file__).resolve().parent
RUNTIME = "tinnten-mpc-runtime"
APPS = ("api", *lab.PLAN["groups"]["mcp"], *chat.WORKERS)
SOURCES = {"server": "a92bec924712ae5a6f646db742601225b4cb9985",
           "cron": "af13981208b50c0eb0e3982fe2478af9979aef58"}


def versions():
    revisions = Path("actual").read_text().splitlines()
    require(len(revisions) == 3 and all(re.fullmatch("[0-9a-f]{40}", v) for v in revisions),
            "three verified Git archive commits required")
    server, cron, docker = revisions
    require(dict(server=server, cron=cron) == SOURCES, "task source pin mismatch")
    images = {k: image_for(k) for k in (*lab.CORE, *APPS, "tinnten-cron")}
    for image in set(images.values()):
        require(inspect("image", image)["Id"] == image, "missing pinned image")
    event("release", docker=docker, server=server, cron=cron, builder=lab.MCP_REVISION, images=images)


def owned(s, key):
    require(isinstance(s, lab.Rehearsal) and key in APPS and key in s.created, "not a rehearsal application")
    verify_network(s)
    record = verify_container(key, s)
    require(record["Id"] == s.created[key], "application identity changed")
    return record


def remove(s, key, cid):
    require(isinstance(s, lab.Rehearsal) and s.created.get(key) == cid, "unknown fixture")
    record = inspect("container", cid)
    require(record["Id"] == cid and record["Config"]["Labels"].get(lab.LABEL) == s["owner"] and
            record["HostConfig"]["NetworkMode"] == lab.network_for(s) and
            all(m["Type"] == "tmpfs" for m in record["Mounts"]), "cleanup ownership mismatch")
    call("rm", "-f", cid)


@contextmanager
def fixture():
    s = lab.Rehearsal()
    net = call("network", "create", "--internal", "--driver", "bridge", "--opt", lab.MODE + "=isolated",
               "--label", lab.LABEL + "=" + s["owner"], lab.network_for(s))
    try:
        require(verify_network(s)["Id"] == net, "network mismatch")
        yield s
    finally:
        with ExitStack() as cleanup:
            cleanup.callback(call, "network", "rm", net)
            for key, cid in s.created.items():
                cleanup.callback(remove, s, key, cid)
        require(not call("ps", "-aq", "--filter", "label=" + lab.LABEL + "=" + s["owner"]),
                "residual containers")
        event("cleanup", result="removed", containers=len(s.created))


def health(cid, **data):
    output = call("exec", "-i", cid, "node", "-e", (HERE / "replay.cjs").read_text(),
                  data=json.dumps(data), timeout=50)
    result = json.loads(output)
    require(result.get("ok"), "probe failed at " + str(result.get("stage")) + " HTTP " + str(result.get("status")))
    return result.get("token")


def wait_ready(cid, **args):
    deadline = time.monotonic() + 80
    while True:
        try:
            health(cid, **args)
            return
        except Mismatch:
            if time.monotonic() > deadline:
                raise
            time.sleep(2)


def check_session(s, token=None):
    require(isinstance(s, lab.Rehearsal), "session checks require disposable state")
    cid = owned(s, "api")["Id"]
    uri = f"mongodb://cron:{s['cron']}@{lab.MONGO}:27017/tinnten-cron-test?authSource=tinnten-cron-test&replicaSet=testRs"
    value = health(cid, checkSession=True, token=token, password=lab.derive(s, "test-login"), cronUri=uri)
    require(value and (not token or token == value), "session changed")
    chat.empty_queues(cid)
    return value


def ready_core(s):
    lab.start_mongo(s)
    time.sleep(4)
    lab.bootstrap(s, initiate=True)
    lab.core(s)
    # Wait for cold JVMs without replaying provisioning or submitting authentication requests.
    verify_network(s)
    call("run", "--rm", "--pull=never", "--network", lab.network_for(s), "--cap-drop=ALL",
         "--read-only", "--memory=256m", "--cpus=0.5", "--entrypoint", "node", image_for("api"), "-e", """
(async()=>{
  for(let i=0;i<100;i++){
    try {
      const get = url => fetch(url,{redirect:"error",signal:AbortSignal.timeout(3000)});
      const auth=await get("http://keycloak:18080/realms/master/.well-known/openid-configuration");
      const es=await get("http://elasticsearch:9200/_cluster/health");
      if(auth.ok && ["yellow","green"].includes((await es.json()).status)) return;
    } catch {}
    await new Promise(resolve=>setTimeout(resolve,2000));
  }
  process.exit(1);
})();
""", timeout=240)
    time.sleep(5)


def confirm_stop(state):
    require(state["Status"] == "exited" and not state["OOMKilled"] and state["ExitCode"] in (0, 143),
            "abnormal application exit " + str(state["ExitCode"]))


def stop_application(s, key):
    prior = owned(s, key)
    cid = prior["Id"]
    call("stop", "-t", "20", cid)
    stopped = inspect("container", cid)
    require(stopped["Config"] == prior["Config"] and stopped["Image"] == prior["Image"],
            "application changed during stop")
    confirm_stop(stopped["State"])
    event("stop", service=key, code=stopped["State"]["ExitCode"], oom=False)
    return prior


def restart(s, key):
    previous = stop_application(s, key)
    call("start", previous["Id"])
    current = owned(s, key)
    require(current["State"]["StartedAt"] != previous["State"]["StartedAt"]
            and current["Config"] == previous["Config"], "restart did not preserve configuration")


def rollback(s):
    # Deliberate port regression, same pinned image. Keep the old container intact.
    old = stop_application(s, RUNTIME)
    old_id = old["Id"]
    env = {**mcp.config(s, True), "PORT": "3901"}
    try:
        candidate = call("create", "--pull=never", "--network", lab.network_for(s),
                         "--label", lab.LABEL + "=" + s["owner"], "--network-alias", "mcp-runtime",
                         "--memory=512m", "--memory-swap=512m", "--cpus=1", "--cap-drop=ALL",
                         *(arg for k in env for arg in ("--env", k)),
                         old["Image"], "node", "apps/mcp-runtime/dist/main.js", env=env)
        s.created["candidate"] = candidate
        try:
            call("start", candidate)
            call("exec", candidate, "node", "-e", """
const ready = async port => {
  try {return (await fetch("http://127.0.0.1:"+port+"/readyz",{redirect:"error",signal:AbortSignal.timeout(1000)})).status===200;}
  catch {return false;}
};
(async()=>{
  for(let i=0;i<40;i++){
    if(await ready(3901)) process.exit(await ready(3900) ? 1 : 0);
    await new Promise(resolve=>setTimeout(resolve,500));
  }
  process.exit(2);
})();
""", timeout=65)
            event("candidate", result="rejected", ready_port=3901, required_port=3900)
        finally:
            remove(s, "candidate", candidate)
            del s.created["candidate"]
    finally:
        call("start", old_id)
    restored = owned(s, RUNTIME)
    require(old["Image"] == restored["Image"] and old["Config"] == restored["Config"],
            "rollback did not restore baseline")
    wait_ready(owned(s, "api")["Id"])


def active_inventory():
    s = lab.load()
    cid = verify_api(s)
    current = {key: verify_container(key, s) for key in (*lab.CORE, *APPS)}
    require(set(verify_network(s)["Containers"]) == {c["Id"] for c in current.values()}, "unexpected live services")
    health(cid)
    return {key: (c["Id"], c["State"]["StartedAt"], c["Image"]) for key, c in current.items()}


def application():
    with fixture() as s:
        with measure("core", "new private replica and eight core services", minimum=12):
            ready_core(s)
        with measure("api", "test issuer, anonymous denial, empty Mailpit"):
            api.start(s)
            wait_ready(owned(s, "api")["Id"], apiOnly=True)
        with measure("mcp", "three hosted endpoints, session and permissions"):
            mcp.start(s)
            wait_ready(verify_api(s))
            token = check_session(s)
        with measure("chat", "three scoped consumers, no previous queue"):
            chat.run_with_state(s, True)
        core_start = {k: verify_container(k, s)["State"]["StartedAt"] for k in lab.CORE}
        with measure("restart", "same session, grants, job records, versions and empty queues"):
            for key in APPS:
                restart(s, key)
                if key == "api":
                    wait_ready(owned(s, key)["Id"], apiOnly=True)
            wait_ready(verify_api(s))
            chat.run_with_state(s, False)
            check_session(s, token)
        with measure("rollback", "unready candidate rejected, original runtime and session restored"):
            others = {k: owned(s, k)["State"]["StartedAt"] for k in APPS if k != RUNTIME}
            rollback(s)
            check_session(s, token)
            for key, started in {**others, **core_start}.items():
                require(verify_container(key, s)["State"]["StartedAt"] == started, "unrelated restart")


def main(group):
    versions()
    with measure("baseline", "existing lab is isolated and ready"):
        before = active_inventory()
    try:
        if group in ("application", "all"):
            application()
        if group in ("flows", "all"):
            with measure("mcp-suite", "offline publication and rollback"):
                mcp_smoke.run()
            with measure("v20-tasks", "isolated task chain and recovery"):
                tasks.run()
    finally:
        with measure("final", "original lab healthy, no identity, image or start time changes"):
            require(before == active_inventory(), "live lab changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=["application", "flows", "all"])
    try:
        main(parser.parse_args().group)
    except Mismatch as exc:
        raise SystemExit(str(exc))
