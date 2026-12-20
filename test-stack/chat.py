"""Isolated V20 chat consumers. No task scheduler, provider, or coding jobs."""
import argparse
import json
import time

from accept import verify_api
from api import settings
from lab import PLAN, Mismatch, call, create, load, require, verify_container, verify_db

WORKERS = {
    "conversation-v20-turn-worker": "conversationV20TurnWorker",
    "conversation-v20-outbox-worker": "conversationV20OutboxWorker",
    "conversation-v20-memory-worker": "conversationV20RuntimeJobsWorker",
}


def worker_settings(s, key):
    require(key in WORKERS, "not a chat worker")
    env = settings(s)
    for name in ("ADMIN_CLIENT_ID", "ADMIN_USERNAME", "ADMIN_PASSWORD", "MCP_RUNTIME_SERVICE_TOKEN",
                 "CLIENT_SECRET", "SESSION_SECRET", "SESSION_SECRET_KEY", "JWT_SECRET_AUTH_TOKEN",
                 "JWT_SECRET", "JWT_PASSWORD_RESET_SECRET", "JWT_RESET_SECRET", "EMBED_SESSION_SECRET"):
        env.pop(name)
    if key == "conversation-v20-memory-worker":
        env["V20_RUNTIME_JOB_TYPES"] = ",".join(PLAN["memory_jobs"])
        env["V20_RUNTIME_JOB_IDLE_MS"] = "3000"
    env.update(V20_OUTBOX_IDLE_MS="3000", V20_TURN_WORKER_IDLE_MS="3000")
    return env


def empty_queues(api):
    # The API has already been verified against the new test realm and database.
    output = call("exec", "-i", api, "node", "-", data="""
const {MongoClient} = require("mongoose").mongo;
(async()=>{
  const client = await MongoClient.connect(process.env.MONGO_URI);
  try {
    const db = client.db();
    if (db.databaseName !== "tinnten-test") throw Error();
    const counts = [];
    for(const name of ["conversation_turns","conversation_event_outbox","conversation_runtime_jobs_v20"]){
      counts.push(await db.collection(name).countDocuments({}, {limit:1}));
    }
    console.log(JSON.stringify(counts));
  } finally {await client.close();}
})().catch(()=>{process.exitCode=1});
""")
    require(json.loads(output) == [0, 0, 0], "nonempty conversation queues")
    print("fresh lab has no turns, outbox entries or memory jobs", flush=True)


def run(start):
    run_with_state(load(), start)


def run_with_state(s, start):
    verify_db(s)
    api = verify_api(s)
    if start:
        empty_queues(api)
        for key, module in WORKERS.items():
            create(key, s, worker_settings(s, key),
                   ("-ec", 'for f in /app/.env /app/.env.local; do [ ! -L "$f" ]; : > "$f"; done; '
                    + "exec node src/workers/" + module + ".js"), "sh")
        time.sleep(10)
    for key, module in WORKERS.items():
        record = verify_container(key, s)
        expected = worker_settings(s, key)
        env = dict(v.split("=", 1) for v in record["Config"]["Env"] if "=" in v)
        require(all(env.get(k) == v for k, v in expected.items()), "worker settings mismatch")
        require(module + ".js" in record["Config"]["Cmd"][-1], "command mismatch")
        print(key, record["Image"][7:19], "running, no message submitted")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", action="store_true")
    try:
        run(parser.parse_args().start)
    except Mismatch as error:
        raise SystemExit(str(error))
