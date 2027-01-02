#!/usr/bin/env python3
"""Read-only Wallex public API connectivity diagnostic. No keys, orders, or writes."""
import json
import socket
import time
import urllib.error
import urllib.request

HOST = "api.wallex.ir"
URL = f"https://{HOST}/v1/markets"
TIMEOUT_SECONDS = 15
ATTEMPTS = 3


def main():
    print("WALLEX LOCAL CONNECTION DIAGNOSTIC")
    print("MODE: READ ONLY | API KEY: NOT USED | ORDERS: NEVER")
    print(f"HOST: {HOST}")

    try:
        addresses = sorted({item[4][0] for item in socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)})
        print("DNS: OK")
        print("RESOLVED ADDRESSES:", ", ".join(addresses))
    except OSError as exc:
        print("DNS: FAILED:", repr(exc))
        return 2

    request = urllib.request.Request(
        URL,
        headers={
            "User-Agent": "Wallex-Local-ReadOnly-Diagnostic/1.0",
            "Accept": "application/json",
            "Connection": "close",
        },
        method="GET",
    )

    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                status = response.status
                payload = json.loads(response.read().decode("utf-8"))
            symbols = payload.get("result", {}).get("symbols", {}) if isinstance(payload, dict) else {}
            if status != 200 or payload.get("success") is not True or not isinstance(symbols, dict) or not symbols:
                print(f"API: INVALID RESPONSE (HTTP {status})")
                return 3
            print(f"API: OK (HTTP {status})")
            print("MARKET SYMBOLS:", len(symbols))
            print("SAMPLE:", ", ".join(list(symbols)[:8]))
            print("RESULT: LOCAL NETWORK CAN REACH WALLEX PUBLIC API")
            return 0
        except urllib.error.HTTPError as exc:
            print(f"API: HTTP {exc.code} on attempt {attempt}/{ATTEMPTS}")
            if exc.code not in (408, 425, 429, 500, 502, 503, 504):
                return 4
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            print(f"API: CONNECTION/RESPONSE ERROR on attempt {attempt}/{ATTEMPTS}: {exc!r}")
        if attempt < ATTEMPTS:
            delay = 3 * attempt
            print(f"RETRYING IN {delay}s")
            time.sleep(delay)

    print("RESULT: WALLEX PUBLIC API NOT REACHABLE FROM THIS COMPUTER/NETWORK")
    return 5


if __name__ == "__main__":
    raise SystemExit(main())
