# Wallex V29 self-hosted runner setup (Windows)

This is required because the GitHub-hosted Ubuntu and Windows runners tested so far resolve `api.wallex.ir` but time out when connecting to the official public endpoints.

## Safety
- The runner workflow is manual-only (`workflow_dispatch`).
- It uses only public market-data endpoints; do not add Wallex API keys to this runner.
- Never paste a runner registration token into chat, an issue, a commit, or a log.
- Keep the runner on a computer and network you control. Do not enable this runner for pull-request workflows from forks.
- The V29 workflow keeps real trading and withdrawals disabled and enforces the risk lock.

## One-time setup
1. On the Windows computer that can open `https://api.wallex.ir/v1/markets`, open this repository on GitHub.
2. Go to **Settings → Actions → Runners → New self-hosted runner**.
3. Choose **Windows** and **x64**.
4. Follow GitHub's displayed download and extraction commands in PowerShell.
5. In the configuration command GitHub displays, add the custom label `wallex-network` (GitHub's standard `self-hosted`, `Windows`, and `X64` labels are added automatically). Do not share the temporary registration token.
6. Start the runner with `.`**\run.cmd** and leave that PowerShell window open while the research runs.

## Run the research
1. In GitHub, open **Actions → Wallex V29 Self-Hosted Extended Research**.
2. Select **Run workflow** on branch `main`.
3. Wait for the run to finish, then inspect the uploaded artifact named `wallex-v29-730-day-self-hosted-research`.

If the official endpoints still time out from this computer, stop there; do not use proxy endpoints or substitute candle data. The runner can be stopped with Ctrl+C after the run is complete.
