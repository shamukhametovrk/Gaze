"""Exercise the five-second idle boundary on a dedicated local Uvicorn socket."""
import asyncio
import json
import socket
from collections import Counter

import httpx
import uvicorn
from fastapi import FastAPI, Request


async def run():
    app = FastAPI()
    observed = set()

    @app.post("/batch")
    async def accept(request: Request):
        observed.add((await request.json())["id"])
        return {"port": request.client.port}

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/batch"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if task.done():
                await task
            await asyncio.sleep(.01)

        async def sample(expiry, i, pause):
            key = f"{expiry}-{i}-{pause}"
            limits = httpx.Limits(keepalive_expiry=expiry)
            async with httpx.AsyncClient(limits=limits, trust_env=False) as client:
                warm = await client.post(url, json={"id": key + "-warm"})
                # Idle duration begins slightly earlier on the server.
                await asyncio.sleep(4.95 if pause else 4.985 + (i % 16) / 1000)
                async def trace(event, info):
                    # Model a scheduling stall after checking out a connection.
                    if pause and event == "http11.send_request_headers.started":
                        await asyncio.sleep(.10)
                try:
                    result = await client.post(url, json={"id": key}, extensions={"trace": trace})
                    result.raise_for_status()
                    status = "reused" if result.json() == warm.json() else "new"
                except httpx.TransportError as exc:
                    status = repr(exc)
                return (expiry, pause), (status, key in observed)

        try:
            counters = {}
            for pause in (False, True):
                results = await asyncio.gather(*(sample(expiry, i, pause)
                    for i in range(10 if pause else 32) for expiry in (5, 2)))
                for group, value in results:
                    counters.setdefault(str(group), Counter())[str(value)] += 1
            print(json.dumps(counters, indent=2))
            for pause in (False, True):
                expected = 10 if pause else 32
                if counters[str((2, pause))][str(("new", True))] != expected:
                    raise RuntimeError("Not all requests on fresh connections were received")
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    asyncio.run(run())
