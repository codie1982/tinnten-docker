// Run inside the isolated bridge. No external requests or messages.
const fs = require("node:fs");
const net = require("node:net");
const assert = require("node:assert/strict");
const auth = "http://keycloak:18080";
const issuer = "http://auth.tinnten.localhost:18080/realms/tinnten-realm";
const json = async (url, options = {}) => {
  const response = await fetch(url, {...options, redirect: "error", signal: AbortSignal.timeout(5000)});
  assert.ok(response.ok, "unexpected HTTP status " + response.status);
  return response.status === 201 ? null : response.json();
};

async function run() {
  assert.ok(!/^\S+\s+00000000\s/m.test(fs.readFileSync("/proc/net/route", "utf8")));
  const peers = {redis:6379, rabbitmq:5672, postgres:5432, elasticsearch:9200,
    mailpit:1025, storage:9000, keycloak:18080, "tinnten-mongodb-public":27017};
  for (const [host, port] of Object.entries(peers)) {
    console.log("checking", host);
    await new Promise((ok, fail) => {
      const socket = net.connect({host, port, timeout: 3000});
      socket.once("connect", () => {socket.destroy(); ok()});
      socket.once("timeout", () => {socket.destroy(); fail(new Error())});
      socket.once("error", fail);
    });
  }
  assert.equal((await json("http://mailpit:8025/api/v1/messages")).total, 0);
  assert.ok(["green","yellow"].includes((await json("http://elasticsearch:9200/_cluster/health")).status));
  console.log("routes, storage network, mail and search OK");
  const data = JSON.parse(fs.readFileSync(0, "utf8"));
  const grant = (realm, client, username, password, secret) =>
    json(auth + "/realms/" + realm + "/protocol/openid-connect/token", {
      method:"POST", body:new URLSearchParams({grant_type:"password",client_id:client,
        username,password,...(secret ? {client_secret:secret} : {})})});
  const token = await grant("master", "admin-cli", "lab", data.admin);
  const headers = {Authorization:"Bearer " + token.access_token, "Content-Type":"application/json"};
  const realms = await json(auth + "/admin/realms", {headers});
  if (!realms.some(r => r.realm === "tinnten-realm")) {
    await json(auth + "/admin/realms", {method:"POST", headers,
      body:JSON.stringify({realm:"tinnten-realm", enabled:true, sslRequired:"none",
        registrationAllowed:false, resetPasswordAllowed:false, verifyEmail:false,
        clients:[{clientId:"test-api", enabled:true, secret:data.client,
          directAccessGrantsEnabled:true, publicClient:false, standardFlowEnabled:false}],
        users:[{username:"labtest", enabled:true, firstName:"Test", lastName:"Lab",
          email:"labtest@example.invalid", emailVerified:true,
          credentials:[{type:"password", value:data.password, temporary:false}]}]})});
  }
  assert.equal((await json(issuer + "/.well-known/openid-configuration")).issuer, issuer);
  const user = await grant("tinnten-realm","test-api","labtest",data.password,data.client);
  const claims = JSON.parse(Buffer.from(user.access_token.split(".")[1],"base64url"));
  assert.equal(claims.iss,issuer);
  assert.equal(claims.preferred_username,"labtest");
  console.log("issuer and synthetic user login OK");
}
run().catch(e => {console.error("probe failed", e.name, e.code || "", e.message.match(/HTTP status \d+/)?.[0] || "");process.exitCode=1;});
