"""Run the MCP project's own test suites on a disposable loopback-only replica set."""
import subprocess
import time

from lab import MCP_APP, MONGO_IMAGE, call, inspect, require


def run():
    # These tests drop their own fixture databases. Never accept a URL from the host.
    cid = call("run", "-d", "--rm", "--network=none", "--pull=never",
               "--memory=1536m", "--cpus=1", "--tmpfs=/data/db:size=768m",
               "--tmpfs=/data/configdb:size=16m", MONGO_IMAGE, "mongod",
               "--replSet", "isolated", "--bind_ip", "127.0.0.1", "--wiredTigerCacheSizeGB", "0.25")
    try:
        rec = inspect("container", cid)
        require(rec["Id"] == cid and rec["HostConfig"]["NetworkMode"] == "none"
                and not rec["HostConfig"].get("PortBindings")
                and not rec["Mounts"] and rec["Image"] == MONGO_IMAGE,
                "unexpected test fixture configuration")
        time.sleep(4)
        call("exec", cid, "mongosh", "--quiet", "--eval", """
const result=rs.initiate({_id:'isolated',members:[{_id:0,host:'127.0.0.1:27017'}]});
if (!result.ok) quit(2);
for(let i=0;i<60;i++) { if(db.hello().isWritablePrimary) quit(0); sleep(500); }
quit(3);
""")
        proc = subprocess.run(["docker", "run", "--rm", "--pull=never", "--network=container:" + cid,
                               "--memory=1024m", "--cpus=1", "--cap-drop=ALL",
                               "--env=MCP_TEST_MONGO_URL=mongodb://127.0.0.1:27017/?directConnection=true",
                               "--env=MCP_REQUIRE_INTEGRATION=1", MCP_APP, "sh", "-ec",
                               "node --test --test-concurrency=1 apps/control-api/dist/*.test.js "
                               "apps/mcp-runtime/dist/*.test.js packages/config-registry/dist/*.test.js"],
                              text=True, capture_output=True, timeout=240)
        for line in proc.stdout.splitlines():
            if line.startswith(("# tests ", "# pass ", "# fail ", "# skipped ", "not ok ", "# duration_ms ")):
                print(line[:150])
        require(proc.returncode == 0 and "# skipped 0" in proc.stdout, "MCP test suite incomplete")
    finally:
        call("stop", "-t", "10", cid)


if __name__ == "__main__":
    run()
