#!/usr/bin/env python3
"""Supervise Quick Tunnels and reconcile their URLs plus exact-origin CORS.

A custom ``CUSTOMER_DOMAIN`` (for example ``ads.toolnet.tech``) is served by the
deployment reverse proxy instead of a Quick Tunnel, so only the email-protected
admin tunnel is started and the custom customer origin is preserved in CORS.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import signal
import time
from pathlib import Path

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[2]
URL_PATTERN = re.compile(r"https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com")
DOMAIN_PATTERN = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
    re.IGNORECASE,
)


def _custom_customer_domain() -> str | None:
    """Return the configured customer domain when it is not a Quick Tunnel URL."""
    value = (dotenv_values(ROOT / ".env").get("CUSTOMER_DOMAIN") or "").strip()
    if not DOMAIN_PATTERN.fullmatch(value):
        return None
    if value.casefold().endswith(".trycloudflare.com"):
        return None
    return value.casefold()


async def supervise() -> None:
    admin_email = dotenv_values(ROOT / ".env").get("ADMIN_ALLOWED_EMAIL") or ""
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", admin_email):
        raise RuntimeError("ADMIN_ALLOWED_EMAIL must contain a valid administrator email")
    custom_customer_domain = _custom_customer_domain()
    targets = [("admin", 8081, 20242)]
    if custom_customer_domain is None:
        targets.insert(0, ("customer", 8080, 20241))
    expected_tunnels = len(targets)
    stop = asyncio.Event()
    signal_received = False

    def request_shutdown() -> None:
        nonlocal signal_received
        signal_received = True
        stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, request_shutdown)
    processes: list[asyncio.subprocess.Process] = []
    urls: dict[str, str] = {}
    registered: set[str] = set()
    ready = asyncio.Event()

    async def read_output(kind: str, process: asyncio.subprocess.Process) -> None:
        assert process.stdout is not None
        async for raw in process.stdout:
            line = raw.decode(errors="replace")
            match = URL_PATTERN.search(line)
            if match:
                urls[kind] = match.group()
            if "Registered tunnel connection" in line:
                registered.add(kind)
            if len(urls) == expected_tunnels and len(registered) == expected_tunnels:
                ready.set()
        stop.set()

    readers: list[asyncio.Task[None]] = []
    try:
        for kind, port, metrics in targets:
            command = [
                "/usr/local/bin/cloudflared",
                "tunnel",
                "--no-autoupdate",
                "--protocol",
                "http2",
                "--metrics",
                f"127.0.0.1:{metrics}",
                "--url",
                f"http://127.0.0.1:{port}",
            ]
            if kind == "admin":
                command.extend(["--allowed-mail", admin_email])
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            processes.append(process)
            readers.append(asyncio.create_task(read_output(kind, process)))
        await asyncio.wait_for(ready.wait(), timeout=120)
        if stop.is_set():
            raise RuntimeError("A Quick Tunnel exited before becoming ready")
        customer_origin = (
            f"https://{custom_customer_domain}"
            if custom_customer_domain is not None
            else urls["customer"]
        )
        updates: list[tuple[str, str]] = [
            ("ADMIN_DOMAIN", urls["admin"].removeprefix("https://")),
            ("CORS_ALLOWED_ORIGINS", f"{customer_origin},{urls['admin']}"),
        ]
        if custom_customer_domain is None:
            updates.insert(
                0,
                ("CUSTOMER_DOMAIN", urls["customer"].removeprefix("https://")),
            )
        for key, value in updates:
            set_key(ROOT / ".env", key, value, quote_mode="always")
        os.chmod(ROOT / ".env", 0o600)
        output = Path("/var/lib/ads-search/tunnel-urls.json")
        output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        output.write_text(json.dumps(urls, indent=2) + "\n")
        output.chmod(0o600)
        # This changes only CORS; the persistent JWT and database credentials stay fixed.
        reload_process = await asyncio.create_subprocess_exec(
            "docker",
            "compose",
            "--env-file",
            str(ROOT / ".env"),
            "-f",
            str(ROOT / "infra/docker/docker-compose.yml"),
            "up",
            "-d",
            "--no-deps",
            "backend",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        if await reload_process.wait() != 0:
            raise RuntimeError("Unable to reconcile backend CORS")
        print(json.dumps({"event": "quick_tunnels_ready", **urls}), flush=True)
        await stop.wait()
        if not signal_received and any(
            process.returncode is not None for process in processes
        ):
            raise RuntimeError("A Quick Tunnel exited; restarting the tunnel set")
    finally:
        for process in processes:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
        for process in processes:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), timeout=10)
            if process.returncode is None:
                process.kill()
                await process.wait()
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)


if __name__ == "__main__":
    while True:
        try:
            asyncio.run(supervise())
            break
        except (RuntimeError, TimeoutError, OSError):
            print("Quick Tunnel supervisor restarting in 15 seconds", flush=True)
            time.sleep(15)
