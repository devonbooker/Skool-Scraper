# Installation guide

## Requirements

- **Python 3.12+**
- A Chromium browser for Playwright (installed via `playwright install chromium`,
  or an existing system Chrome referenced through configuration).
- Your own Skool account credentials.

## Steps

### 1. Create and activate a virtual environment

```bash
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

### 2. Install the package

```bash
pip install -e ".[dev]"          # editable install with test/lint extras
```

For a runtime-only install, drop the `[dev]` extras: `pip install -e .`.

### 3. Install the browser

```bash
playwright install chromium
```

If you already have a Chromium/Chrome binary you want to reuse (for example a
system Chrome, or a pre-provisioned browser in a container), skip this step and
instead point the archiver at it:

```yaml
# config.yaml
browser_executable_path: "/usr/bin/chromium"
```

or via environment variable:

```bash
export SKOOL_ARCHIVER_BROWSER_EXECUTABLE_PATH=/usr/bin/chromium
```

### 4. Provide credentials

Credentials are read from the environment / a local `.env` file and are **never**
written to `config.yaml`.

```bash
cp .env.example .env
# edit .env:
#   SKOOL_EMAIL=you@example.com
#   SKOOL_PASSWORD=your-password
```

### 5. Verify the install

```bash
archive --help
pytest -q
```

## First login

```bash
archive login
```

This opens a browser (headless by default), logs in and saves the session to
`data/state/storage_state.json`. If your account uses 2FA or an email/login
challenge, run once with a visible browser so you can complete it interactively:

```yaml
# config.yaml
headless: false
```

Once the session is saved, subsequent `archive sync` runs reuse it until it
expires, at which point the archiver re-authenticates automatically.

## Troubleshooting

- **"Executable doesn't exist …"** — run `playwright install chromium`, or set
  `browser_executable_path` to a Chromium binary you have.
- **"Missing credentials"** — ensure `SKOOL_EMAIL` / `SKOOL_PASSWORD` are set in
  `.env` or the environment.
- **Login never completes / headless challenge** — set `headless: false` and log
  in interactively once to satisfy any 2FA/challenge, then return to headless.
