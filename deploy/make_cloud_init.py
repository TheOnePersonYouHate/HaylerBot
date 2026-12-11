"""Generate a self-contained Oracle Cloud cloud-init script for the bot.

The project isn't a git repo, so instead of cloning we embed the runtime files
as a base64 gzip tarball plus an xAI-only .env, then have cloud-init unpack it,
build a venv, and start it under systemd. Run from anywhere:

    python deploy/make_cloud_init.py
        # default: token and key are placeholders. Nothing is read from .env.
        # After boot, fill /opt/naval-rp-bot/.env over SSH and start the service.

    python deploy/make_cloud_init.py --secrets-file deploy/secrets.env
        # opt in: embed DISCORD_TOKEN and XAI_API_KEY from a file you fill in.
        # That file is gitignored. The generated script then contains secrets;
        # it is gitignored too. Do not commit either one.

    python deploy/make_cloud_init.py --no-secrets
        # same as the default. Wins over --secrets-file if both are passed.

Output: deploy/oracle-cloud-init.sh  -- paste its full contents into OCI's
"cloud-init script" / "Paste cloud-init script" box when creating the instance.
"""
import base64
import io
import pathlib
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "deploy" / "oracle-cloud-init.sh"

# The minimal set the bot needs to run on the server (no Windows launchers,
# no setup wizard, no docs).
RUNTIME_FILES = ["bot.py", "brain.py", "npcs.py", "ship.py", "plot.py", "memory.py",
                 "limits.py", "config.py", "characters.yaml", "requirements.txt"]

UNIT = """[Unit]
Description=Naval RP NPC Crew Bot (Discord, xAI brain)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
User=botuser
WorkingDirectory=/opt/naval-rp-bot
ExecStart=/opt/naval-rp-bot/.venv/bin/python bot.py
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""


def make_tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in RUNTIME_FILES:
            p = ROOT / name
            if not p.exists():
                sys.exit(f"ERROR: missing runtime file {p}")
            tar.add(p, arcname=name)  # flat names -> extract straight into the app dir
    return buf.getvalue()


PLACEHOLDER_TOKEN = "PASTE_DISCORD_TOKEN_HERE"
PLACEHOLDER_KEY = "PASTE_XAI_API_KEY_HERE"
PLACEHOLDER_CHANNELS = "PASTE_RP_CHANNEL_ID_HERE"


def parse_env_text(text: str) -> dict:
    env = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip()
    return env


def secrets_from_args(argv, read_text=None) -> dict | None:
    """Secrets to embed, or None when the script must keep placeholders.

    The default is None. This does not read the project `.env`. Pass
    `--secrets-file PATH` to opt in. `--no-secrets` forces placeholders and
    wins if both flags are present, so a secrets file is not opened.
    `read_text(path)` lets tests supply the file body without touching disk.
    """
    args = list(argv[1:])
    if "--no-secrets" in args:
        return None
    if "--secrets-file" not in args:
        return None
    idx = args.index("--secrets-file")
    if idx + 1 >= len(args) or str(args[idx + 1]).startswith("-"):
        raise SystemExit(
            "ERROR: --secrets-file needs a path. "
            "The generator does not read .env unless you point it at a file."
        )
    path = pathlib.Path(args[idx + 1])
    if path.name == ".env":
        print(
            "WARNING: embedding secrets from a file named .env. "
            "Prefer deploy/secrets.env. The generated script is gitignored; do not commit it.",
            file=sys.stderr,
        )
    if read_text is None:
        if not path.is_file():
            raise SystemExit(f"ERROR: secrets file not found ({path.name}).")
        text = path.read_text(encoding="utf-8")
    else:
        text = read_text(path)
    return parse_env_text(text)


def _safe_env_value(value: str) -> str:
    if not isinstance(value, str):
        raise SystemExit("ERROR: refusing to embed a non-text setting.")
    if "\n" in value or "\r" in value or "ENVEOF" in value:
        raise SystemExit(
            "ERROR: refusing to embed a value that contains a newline "
            "or the cloud-init terminator."
        )
    return value


def _pick(secrets: dict | None, name: str, default: str) -> str:
    if not secrets:
        return default
    value = secrets.get(name)
    if value is None or value == "":
        return default
    return _safe_env_value(value)


def resolve_runtime_env(secrets: dict | None) -> tuple:
    """Return (env file body, whether real token and key were embedded)."""
    token = _pick(secrets, "DISCORD_TOKEN", PLACEHOLDER_TOKEN)
    key = _pick(secrets, "XAI_API_KEY", PLACEHOLDER_KEY)
    channels = _pick(secrets, "RP_CHANNEL_ID", PLACEHOLDER_CHANNELS)
    model = _pick(secrets, "XAI_MODEL", "grok-4.3")
    base = _pick(secrets, "XAI_BASE_URL", "https://api.x.ai/v1")
    continuity = _pick(secrets, "CONTINUITY_SECONDS", "60")
    user_cd = _pick(secrets, "LLM_USER_COOLDOWN", "8")
    chan_cd = _pick(secrets, "LLM_CHANNEL_COOLDOWN", "2")
    notes_max = _pick(secrets, "SHIP_NOTES_MAX", "240")
    max_speed = _pick(secrets, "SHIP_MAX_SPEED", "40")
    officers = _pick(secrets, "OFFICER_ROLE_IDS", "")
    admins = _pick(secrets, "ADMIN_ROLE_IDS", "")
    embedded = bool(
        secrets is not None
        and token != PLACEHOLDER_TOKEN
        and key != PLACEHOLDER_KEY
        and not token.startswith("PASTE_")
        and not key.startswith("PASTE_")
    )
    env_content = (
        f"DISCORD_TOKEN={token}\n"
        f"RP_CHANNEL_ID={channels}\n"
        "LLM_BASE_URL=\n"
        f"XAI_API_KEY={key}\n"
        f"XAI_BASE_URL={base}\n"
        f"XAI_MODEL={model}\n"
        f"CONTINUITY_SECONDS={continuity}\n"
        f"LLM_USER_COOLDOWN={user_cd}\n"
        f"LLM_CHANNEL_COOLDOWN={chan_cd}\n"
        f"OFFICER_ROLE_IDS={officers}\n"
        f"ADMIN_ROLE_IDS={admins}\n"
        f"SHIP_NOTES_MAX={notes_max}\n"
        f"SHIP_MAX_SPEED={max_speed}\n"
        "STATE_FILE=ship_state.json\n"
        "LOG_FILE=chronicle.json\n"
        "CHARACTERS_FILE=characters.yaml\n"
    )
    return env_content, embedded


def render_script(env_content: str, embedded: bool, code_wrapped: str) -> str:
    secret_note = (
        "Secrets were embedded at generate time. This file is gitignored; do not commit it."
        if embedded else
        "Secrets are placeholders. Edit /opt/naval-rp-bot/.env (mode 600) before starting."
    )
    start = ("systemctl enable --now naval-rp-bot"
             if embedded else
             "systemctl enable naval-rp-bot\n"
             'echo "Fill /opt/naval-rp-bot/.env (DISCORD_TOKEN, XAI_API_KEY), then: '
             'sudo systemctl start naval-rp-bot"')
    return f"""#!/bin/bash
# Cloud-init for the Naval RP bot -- Oracle Cloud, Ubuntu 24.04, xAI brain.
# Generated by deploy/make_cloud_init.py. Paste the whole file into OCI's
# "cloud-init script" box (Advanced options -> Management) when creating the VM.
# {secret_note}
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y python3 python3-venv

id botuser >/dev/null 2>&1 || useradd --system --shell /usr/sbin/nologin --home-dir /opt/naval-rp-bot botuser
mkdir -p /opt/naval-rp-bot

# --- embedded bot code (base64 gzip tarball) ---
base64 -d > /tmp/naval-app.tgz <<'B64'
{code_wrapped}
B64
tar -xzf /tmp/naval-app.tgz -C /opt/naval-rp-bot
rm -f /tmp/naval-app.tgz

# --- xAI-only .env (LLM_BASE_URL empty disables the local model) ---
cat > /opt/naval-rp-bot/.env <<'ENVEOF'
{env_content}ENVEOF
chmod 600 /opt/naval-rp-bot/.env

# --- python venv + deps ---
python3 -m venv /opt/naval-rp-bot/.venv
/opt/naval-rp-bot/.venv/bin/pip install --no-cache-dir -r /opt/naval-rp-bot/requirements.txt
chown -R botuser:botuser /opt/naval-rp-bot

# --- systemd service ---
cat > /etc/systemd/system/naval-rp-bot.service <<'UNITEOF'
{UNIT}UNITEOF
systemctl daemon-reload
{start}
echo "naval-rp-bot cloud-init complete"
"""


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    secrets = secrets_from_args(argv)
    env_content, embedded = resolve_runtime_env(secrets)

    code_b64 = base64.b64encode(make_tarball()).decode()
    code_wrapped = "\n".join(code_b64[i:i + 76] for i in range(0, len(code_b64), 76))
    script = render_script(env_content, embedded, code_wrapped)

    OUT.write_text(script, encoding="utf-8", newline="\n")
    size = len(script.encode("utf-8"))
    print(f"Wrote {OUT}")
    print(f"Size: {size} bytes ({size/1024:.1f} KB)")
    if embedded:
        print("Secrets embedded: YES (from --secrets-file). Do not commit the generated script.")
    else:
        print("Secrets embedded: NO (placeholders only; fill .env via SSH after boot).")
    if size > 30000:
        print("WARNING: larger than ~30 KB -- OCI may reject it. Tell me and I'll trim or switch approach.")


if __name__ == "__main__":
    main()
