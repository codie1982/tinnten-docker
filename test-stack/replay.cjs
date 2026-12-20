// Executed only via docker exec. Credentials stay on stdin and in the parent process.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const WebSocket = require("ws");
const { MongoClient } = require("mongoose").mongo;
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const issuer = "http://auth.tinnten.localhost:18080/realms/tinnten-realm";
const api = "http://127.0.0.1:15001/api/v10";
const request = (url, options = {}) => fetch(url, { redirect:"error", signal:AbortSignal.timeout(8000), ...options });
let stage = "network";

async function ready() {
  assert.ok(!/^\S+\s+00000000\s/m.test(fs.readFileSync("/proc/net/route", "utf8")));
  assert.equal(process.env.KEYCLOAK_ISSUER, issuer);
  assert.equal((await (await request(issuer + "/.well-known/openid-configuration")).json()).issuer, issuer);
  assert.equal((await request("http://127.0.0.1:15001/")).status, 200);
  assert.equal((await request(api + "/asistans")).status, 401);
  assert.equal((await (await request("http://mailpit:8025/api/v1/messages")).json()).total, 0);
  if (input.apiOnly) return;
  for (const url of ["http://control-api:3910", "http://mcp-runtime:3900"]) {
    for (const path of ["/readyz", "/healthz"]) {
      stage = url + path;
      assert.equal((await request(url + path)).status, 200);
    }
  }
  stage = "web";
  assert.equal((await request("http://mcp-web:80/")).status, 200);
  await new Promise((resolve, reject) => {
    const ws = new WebSocket("ws://127.0.0.1:15001/stream", {handshakeTimeout:5000});
    ws.once("open", () => { ws.close(); resolve(); });
    ws.once("error", reject);
  });
}

async function record(role, uri, collection) {
  const url = new URL(uri);
  const database = role === "api" ? "tinnten-test" : "tinnten-cron-test";
  assert.equal(url.host, "tinnten-mongodb-public:27017");
  assert.equal(url.username, role);
  assert.equal(url.pathname, "/" + database);
  const client = await MongoClient.connect(uri);
  try {
    const db = client.db();
    const entries = db.collection(collection);
    const expected = role === "api"
      ? { _id: "replay-only", taskId:"replay-only", status:"paused", revision:7, scheduleSync:{state:"pending"} }
      : { _id: "replay-only", name:"replay-only", isActive:false, lastResult:"idle" };
    if (!input.token) {
      assert.equal(await entries.countDocuments({}), 0);
      await entries.insertOne(expected);
    }
    assert.deepEqual(await entries.find({}).limit(2).toArray(), [expected]);
    const logs = role === "api" ? "assistant_task_runs" : "cron_job_logs";
    assert.equal(await db.collection(logs).countDocuments({}), 0);
  } finally { await client.close(); }
}

async function main() {
  await ready();
  if (!input.checkSession) return;
  stage = "login";
  let token = input.token;
  if (!token) {
    const login = await request(api + "/auth/login", {method:"POST",
      headers:{"content-type":"application/json",origin:"http://localhost:3000"},
      body: JSON.stringify({email:"lab-app@example.com",password:input.password,device:"web",deviceid:"lab-replay"})});
    assert.equal(login.status, 200);
    const {data} = await login.json();
    assert.ok(login.headers.get("set-cookie"));
    token = data.accessToken || data.token;
  }
  stage = "token";
  const result = await request(issuer + "/protocol/openid-connect/token/introspect", {method:"POST",
    body:new URLSearchParams({token,client_id:"test-api",client_secret:process.env.CLIENT_SECRET})});
  const claims = await result.json();
  assert.ok(claims.active && claims.iss === issuer && claims.azp === "test-api" && claims.preferred_username === "testapp");
  const headers = {authorization:"Bearer " + token};
  stage = "sessions";
  assert.equal((await request(api + "/auth/sessions", {headers})).status, 200);
  stage = "cms";
  assert.equal((await request(api + "/asistans/cms", {headers})).status, 403);
  stage = "records";
  await record("api", process.env.MONGO_URI, "assistant_tasks");
  await record("cron", input.cronUri, "cron_jobs");
  return token;
}

main().then(token => console.log(JSON.stringify({ok:true, token}))).catch(error => {
  console.log(JSON.stringify({ok:false, stage, status:typeof error.actual === "number" ? error.actual : null}));
});
