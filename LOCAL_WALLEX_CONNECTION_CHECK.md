# Local Wallex connectivity check (read-only)

This check is intended for a computer on a network that can reach Wallex. It uses only Python's standard library and the public market endpoint.

## Windows 10/11

1. Install Python 3.10+ from https://www.python.org/downloads/ if it is not already installed. During installation, enable **Add Python to PATH**.
2. Download this repository ZIP from GitHub and extract it, or open the repository folder in PowerShell.
3. Run:

```powershell
py -3 wallex_local_connection_check.py
```

If `py` is unavailable, try `python wallex_local_connection_check.py`.

## macOS / Linux

From the repository folder, run:

```bash
python3 wallex_local_connection_check.py
```

## How to interpret the result

- `DNS: FAILED`: the computer/network cannot resolve the Wallex hostname.
- `API: CONNECTION/RESPONSE ERROR` or final `NOT REACHABLE`: network, routing, firewall, or endpoint connectivity issue.
- `API: OK` and `RESULT: LOCAL NETWORK CAN REACH WALLEX PUBLIC API`: the public read-only endpoint is reachable from this computer.

The script does **not** read API keys, log in, inspect balances, create orders, or modify account/repository state. Share only the printed diagnostic result if you need help.

## Security note

The GitHub repository is public. Do not register a personal self-hosted GitHub Actions runner to this public repository: workflows from untrusted contributions can put the runner and files on its host at risk. Keep local diagnostics manual unless the repository is made private and runner access is carefully restricted.
