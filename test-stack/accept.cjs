// Executed via stdin in the new API container. Do not log responses or tokens.
const assert = require("node:assert/strict");
const WebSocket = require("ws");
const fs = require("node:fs");
const api = "http://127.0.0.1:15001";
const request = (url, args={}) => fetch(url, {redirect:"error", signal:AbortSignal.timeout(8000), ...args});
async function main() {
  assert.ok(!/^\S+\s+00000000\s/m.test(fs.readFileSync("/proc/net/route","utf8")));
  assert.equal((await request(api + "/")).status,200);
  assert.equal((await request(api + "/api/v10/asistans")).status,401);
  const opt = await request(api + "/api/v10/auth/login", {method:"OPTIONS",headers:{
    origin:"http://localhost:3000","Access-Control-Request-Method":"POST"}});
  assert.ok(opt.ok);
  await new Promise((ok, fail)=>{
    const socket=new WebSocket("ws://127.0.0.1:15001/stream",{handshakeTimeout:4000});
    socket.once("open",()=>{socket.close();ok()});
    socket.once("error",fail);
  });
  console.log("API 200, anonymous 401, preflight and WebSocket upgrade OK");
  const login = await request(api + "/api/v10/auth/login",{method:"POST",headers:{
    "content-type":"application/json",origin:"http://localhost:3000"},
    body:JSON.stringify({email:"lab-app@example.com",password:fs.readFileSync(0,"utf8"),
      device:"web",deviceid:"lab-acceptance"})});
  assert.equal(login.status,200);
  const {data}=await login.json();
  assert.ok((data?.accessToken || data?.token) && login.headers.get("set-cookie"));
  console.log("synthetic API session OK");
  const messages = await (await request("http://mailpit:8025/api/v1/messages")).json();
  assert.equal(messages.total,0);
  console.log("Mailpit empty");
  for (const [name, port] of [["control-api",3910],["mcp-runtime",3900],["mcp-web",80]]) {
    for (const path of port===80 ? ["/"] : ["/healthz","/readyz"]) {
      const res=await request("http://"+name+":"+port+path);
      console.log(name,path,res.status);
      if (!res.ok) process.exitCode=1;
    }
  }
}
main().catch(e=>{console.error("acceptance failed",e.name,e.code||"");process.exitCode=1});
