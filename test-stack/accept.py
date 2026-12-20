"""Test the isolated API without reading legacy test records."""
from pathlib import Path
import subprocess
from lab import load, verify_network, verify_container, derive, verify_db, CORE, PLAN, require
from api import settings


def verify_api(state):
    verify_network(state)
    for key in (*CORE, *PLAN["groups"]["mcp"]):
        verify_container(key, state)
    api = verify_container("api", state)
    env = dict(item.split("=", 1) for item in api["Config"]["Env"] if "=" in item)
    require(all(env.get(k) == v for k, v in settings(state).items()), "API environment mismatch")
    require(not any(k in env for k in ("CODING_PERSISTENT_CONFIG_FILE", "CODING_WORKER_SECRET",
                                        "STRIPE_SECRET_KEY", "IYZICO_API_KEY")), "unsafe API configuration")
    return api["Id"]


if __name__ == "__main__":
    state = load()
    verify_db(state)
    api = verify_api(state)
    result = subprocess.run(["docker", "exec", "-i", api, "node", "-e",
                             Path(__file__).with_suffix(".cjs").read_text()],
                            text=True, input=derive(state, "test-login"), timeout=70)
    raise SystemExit(result.returncode)
