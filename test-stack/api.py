"""Create only the isolated API. Never restart/reconfigure another container."""
from lab import (Rehearsal, PLAN, DATABASES, MONGO, Mismatch, create, derive, load, probe, require,
                 verify_container, verify_network)
from isolation import check_uri


def settings(s):
    db = DATABASES["api"]
    issuer = PLAN["issuer"]
    uri = f"mongodb://api:{s['api']}@{MONGO}:27017/{db}?authSource={db}&replicaSet=testRs"
    require(check_uri(uri, db), "unsafe database")
    rabbit = f"amqp://lab:{s['rabbitmq']}@rabbitmq:5672/test"
    env = {
        **PLAN["server_environment"],
        "NODE_ENV": "test", "PORT": "15001", "MONGO_URI": uri, "DB_TINNTEN": db,
        "REDIS_HOST": "redis", "REDIS_PASSWORD": s["redis"], "REDIS_PORT": "6379",
        "RABBITMQ_HOST": "rabbitmq", "RABBITMQ_PORT": "5672", "RABBITMQ_VHOST": "test",
        "RABBITMQ_USERNAME": "lab", "RABBITMQ_USER": "lab", "RABBITMQ_PASSWORD": s["rabbitmq"],
        "RABBITMQ_PASS": s["rabbitmq"], "RABBITMQ_URL": rabbit, "RABBIT_URL": rabbit,
        "ELASTICSEARCH_BASE_URL": "http://elasticsearch:9200",
        "AWS_ENDPOINT_URL_S3": "http://storage:9000", "AWS_REGION": "us-east-1",
        "AWS_ACCESS_KEY": "lab-storage", "AWS_SECRET_KEY": s["storage"], "AWS_S3_BUCKET": "test",
        "AWS_EC2_METADATA_DISABLED": "true",
        "KEYCLOAK_BASE_URL": issuer.split("/realms/")[0], "KEYCLOAK_ISSUER": issuer,
        "REALM": "tinnten-realm", "KEYCLOAK_REALM": "tinnten-realm",
        "ADMIN_CLIENT_ID": "admin-cli", "ADMIN_USERNAME": "lab-reader",
        "ADMIN_PASSWORD": derive(s, "reader"), "REALM_MASTER": "master",
        "MCP_RUNTIME_SERVICE_TOKEN": derive(s, "registry"),
        "CLIENT_ID": "test-api", "CLIENT_SECRET": s["client"],
        "MCP_AUTH_ISSUER": issuer, "MCP_AUTH_JWKS_URL": issuer + "/protocol/openid-connect/certs",
        "MCP_SERVER_PUBLIC_HOST": "mcp.example.invalid",
        "SMTP_HOST": "mailpit", "AMAZON_MAIL_HOST": "mailpit", "SMTP_PORT": "1025",
        "AMAZON_MAIL_PORT": "1025", "MAIL_FROM": "test@example.invalid",
        "SMS_MFA_ENABLED": "false", "IYZICO_RENEWAL_ENABLED": "false",
        "IYZICO_URI": "https://sandbox-api.iyzipay.com",
        "DISABLE_STORAGE_QUOTA_RECONCILER": "true", "DISABLE_RESOURCE_QUOTA_RECONCILER": "true",
        "DISABLE_TEAM_MEMBERSHIP_RECONCILER": "true",
    }
    if isinstance(s, Rehearsal):
        # No research provider or job recovery in this offline fixture.
        env.update(RESEARCH_ASYNC_EXECUTION_ENABLED="false", RESEARCH_EXECUTION_RECOVERY_ENABLED="false")
    for k in ("SESSION_SECRET", "SESSION_SECRET_KEY", "JWT_SECRET_AUTH_TOKEN",
              "JWT_SECRET", "JWT_PASSWORD_RESET_SECRET", "JWT_RESET_SECRET", "EMBED_SESSION_SECRET"):
        env[k] = derive(s, k)
    return env


def start(state):
    probe(state)
    # Never load a baked-in dotenv file, even for a test image.
    cmd = ("-ec", """
for file in /app/.env /app/.env.local; do
  [ ! -L "$file" ] || exit 1
  : > "$file"
done
exec node server.js
""")
    create("api", state, settings(state), cmd, "sh")


if __name__ == "__main__":
    try:
        start(load())
    except Mismatch as error:
        raise SystemExit(str(error))
