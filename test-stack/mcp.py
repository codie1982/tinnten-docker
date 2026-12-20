"""Hosted MCP on the sealed network. No publishing or tool execution."""
import base64
from lab import (PLAN, MONGO, DATABASES, Mismatch, load, derive, create, verify_db,
                 verify_container, require)


def config(s, runtime):
    db = DATABASES["mcp"]
    issuer = PLAN["issuer"]
    api = "http://api:15001/api/v10"
    env = {
        "MCP_ENVIRONMENT": "staging", "MCP_DEPLOYMENT_MODE": "hosted",
        "HOST": "0.0.0.0", "PORT": "3900" if runtime else "3910",
        "MONGO_DB": db, "MONGO_URL": f"mongodb://mcp:{s['mcp']}@{MONGO}:27017/{db}?authSource={db}&replicaSet=testRs",
        "MCP_SECRET_MASTER_KEY": base64.b64encode(bytes.fromhex(derive(s, "mcp-key"))).decode(),
    }
    if runtime:
        env.update(MCP_AUTH_MODE="jwt", MCP_AUTH_ISSUER=issuer,
                   MCP_AUTH_JWKS_URL=issuer + "/protocol/openid-connect/certs",
                   MCP_AUTH_RESOURCE_URL="https://mcp.example.invalid/mcp",
                   TINNTEN_MCP_REGISTRY_URL=api + "/internal/mcp-servers/resolve",
                   TINNTEN_MCP_REGISTRY_TOKEN=derive(s, "registry"))
    else:
        env.update(KEYCLOAK_BASE_URL=issuer.split("/realms/")[0], KEYCLOAK_REALM="tinnten-realm",
                   KEYCLOAK_CLIENT_ID="test-api", KEYCLOAK_CLIENT_SECRET=s["client"],
                   KEYCLOAK_ISSUER=issuer, TINNTEN_MCP_SERVERS_URL=api + "/mcp-servers",
                   TINNTEN_AUTHORIZATION_URL=api + "/mcp-servers/runtime/{serverId}/access",
                   AUTH_COOKIE_SECURE="false")
    return env


def start(s):
    verify_db(s)
    api = verify_container("api", s)
    require("MCP_RUNTIME_SERVICE_TOKEN=" + derive(s, "registry") in api["Config"]["Env"],
            "registry mismatch")
    for key, path in [("tinnten-mpc-control-api", "control-api"), ("tinnten-mpc-runtime", "mcp-runtime")]:
        create(key, s, config(s, path == "mcp-runtime"), ("node", "apps/" + path + "/dist/main.js"))
    create("tinnten-mcp-web", s, {})


if __name__ == "__main__":
    try:
        start(load())
    except Mismatch as exc:
        raise SystemExit(str(exc))
