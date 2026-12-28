"""Loopback ingress for dev:test. The test bridge stays isolated, with no route back."""
import asyncio
from functools import partial

from accept import verify_api
from lab import load

TARGETS = {
    15001: ("127.0.0.1", 15001),
    18080: ("keycloak", 18080),
    18025: ("mailpit", 8025),
    18095: ("mcp-web", 80),
    19000: ("storage", 9000),
}
FORWARD = """
const socket=require("node:net").connect(Number(process.argv[2]),process.argv[1]);
// The isolated model can take the full 360s API turn budget before sending a response.
socket.setTimeout(Number(process.argv[2]) === 15001 ? 390000 : 120000,()=>socket.destroy());
socket.on("error",()=>process.exit(1));
socket.on("close",()=>process.exit());
process.stdin.pipe(socket).pipe(process.stdout);
"""


async def copy(reader, writer):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()


async def relay(api_id, host, port, slots, reader, writer):
    proc = None
    tasks = []
    try:
        async with slots:
            proc = await asyncio.create_subprocess_exec(
                "docker", "exec", "-i", "--user", "65534:65534", api_id, "node", "-e",
                FORWARD, host, str(port), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            tasks = [asyncio.create_task(copy(reader, proc.stdin)),
                     asyncio.create_task(copy(proc.stdout, writer))]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()
        if proc:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                proc.terminate()
                await proc.wait()


async def main():
    api_id = verify_api(load())
    slots = asyncio.Semaphore(12)
    servers = []
    try:
        for public, (host, port) in TARGETS.items():
            cb = partial(relay, api_id, host, port, slots)
            servers.append(await asyncio.start_server(cb, "127.0.0.1", public))
        await asyncio.gather(*(server.serve_forever() for server in servers))
    finally:
        for server in servers:
            server.close()


if __name__ == "__main__":
    asyncio.run(main())
