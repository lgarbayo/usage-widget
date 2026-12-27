#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Reads the usage limits of your AI accounts and writes them to one small JSON file.

    usage.py                     read every account (this is what cron runs)
    usage.py import NAME [FILE]  save an Antigravity reading (from FILE or stdin)

Only names, percentages and reset times are written. Never tokens or emails.
"""
import calendar, json, os, re, shutil, subprocess, sys, tempfile, threading, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

CONFIG = os.path.expanduser(os.environ.get("USAGE_WIDGET_CONFIG", "~/.config/usage-widget/config.json"))
PROVIDERS = ("claude", "codex", "copilot", "antigravity")
MAX_ACCOUNTS = 4
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


class ReadError(Exception):
    """The provider did not give usable data. The message is safe to log."""


def iso(date):
    return date.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def limit(kind, percent, resets_at):
    return {"kind": kind, "percent": max(0, min(100, round(percent))), "resets_at": resets_at}


def find_program(name):
    # cron runs with a very short PATH, so look in the usual install folders too
    folders = [os.environ.get("PATH", ""), os.path.expanduser("~/.local/bin"),
               os.path.expanduser("~/.npm-global/bin"), "/usr/local/bin", "/opt/homebrew/bin"]
    path = shutil.which(name, path=os.pathsep.join(folders))
    if not path:
        raise ReadError(f"{name} is not installed or not in PATH")
    return path


# --- Claude: `claude -p /usage` prints text and does not call the model ---

CLAUDE_LINE = re.compile(r"^Current (session|week \(all models\)): (\d+)% used(.*)$", re.M)
CLAUDE_RESET = re.compile(
    r"resets (?:([A-Z][a-z]{2}) (\d+)(?:, (\d{4}))?(?:,| at) )?(\d+)(?::(\d+))?(am|pm) \(UTC\)")


def claude_reset(text, now):
    m = CLAUDE_RESET.search(text)
    if not m:
        return None
    month, day, year, hour, minute, half = m.groups()
    date = {"hour": int(hour) % 12 + (12 if half == "pm" else 0), "minute": int(minute or 0),
            "second": 0, "microsecond": 0}
    if month:
        date.update(month=MONTHS.index(month) + 1, day=int(day), year=int(year or now.year))
    result = now.replace(**date)
    if not month and result < now:
        result += timedelta(days=1)
    elif month and not year and result < now - timedelta(days=180):  # read in December, resets in January
        result = result.replace(year=result.year + 1)
    return iso(result)


def parse_claude(text, now):
    limits = [limit("session" if what == "session" else "week", int(percent), claude_reset(rest, now))
              for what, percent, rest in CLAUDE_LINE.findall(text)]
    if not limits:
        raise ReadError("claude printed no limits: is this account signed in?")
    return limits


def read_claude(account, now):
    home = os.path.expanduser(account.get("home") or "~/.claude")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
    env["TZ"] = "UTC"
    if home != os.path.expanduser("~/.claude"):  # the default account also uses ~/.claude.json
        if not os.path.isdir(home):
            raise ReadError(f"{home} does not exist")
        env["CLAUDE_CONFIG_DIR"] = home
    p = subprocess.run([find_program("claude"), "-p", "--no-session-persistence", "/usage"],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=env,
                       cwd=os.path.dirname(os.path.abspath(__file__)))
    return parse_claude(p.stdout, now)


# --- Codex: `codex app-server` answers JSON-RPC, one message per line ---

def parse_codex(result):
    snapshot = (result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {}
    limits = []
    for window in (snapshot.get("primary"), snapshot.get("secondary")):
        if not window:
            continue
        minutes = window.get("windowDurationMins") or 0
        kind = "session" if minutes <= 1440 else "week" if minutes <= 10080 else "month"
        resets = window.get("resetsAt")
        limits.append(limit(kind, window["usedPercent"],
                            iso(datetime.fromtimestamp(resets, timezone.utc)) if resets else None))
    if not limits:
        raise ReadError("codex returned no limits")
    return limits


def read_codex(account, now):
    env = dict(os.environ, CODEX_HOME=os.path.expanduser(account.get("home") or "~/.codex"))
    if not os.path.isdir(env["CODEX_HOME"]):
        raise ReadError(f"{env['CODEX_HOME']} does not exist")
    p = subprocess.Popen([find_program("codex"), "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env)
    timer = threading.Timer(45, p.kill)
    timer.start()
    try:
        for message in (
            {"id": 0, "method": "initialize", "params": {"clientInfo": {
                "name": "usage-widget", "title": "Usage Widget", "version": "0.1.0"}}},
            {"method": "initialized"},
            {"id": 1, "method": "account/rateLimits/read"}):
            p.stdin.write(json.dumps(message) + "\n")
        p.stdin.flush()
        for line in p.stdout:
            answer = json.loads(line)
            if answer.get("id") == 1:
                if "error" in answer:
                    raise ReadError("codex: " + answer["error"].get("message", "unknown error"))
                return parse_codex(answer["result"])
        raise ReadError("codex closed without answering")
    except (OSError, ValueError) as e:
        raise ReadError(f"codex: {e}")
    finally:
        timer.cancel()
        p.kill()
        p.communicate()


# --- Copilot: GitHub's billing API gives requests used this month, not a percentage ---

def parse_copilot(data, quota, now):
    if not isinstance(data.get("usageItems"), list):
        raise ReadError("GitHub returned no usage")
    used = sum(item["grossQuantity"] for item in data["usageItems"]
               if item.get("product", "").lower() == "copilot")
    last_day = calendar.monthrange(now.year, now.month)[1]
    first = now.replace(day=last_day, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return [limit("month", 100 * used / quota, iso(first))]


def read_copilot(account, now):
    with open(os.path.expanduser(account["token_file"])) as f:
        token = f.read().strip()
    request = urllib.request.Request(
        f"https://api.github.com/users/{account['username']}/settings/billing/premium_request/usage",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "usage-widget"})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            data = json.load(answer)
    except urllib.error.HTTPError as e:
        raise ReadError(f"GitHub answered {e.code}: check the token and the username")
    return parse_copilot(data, account["quota"], now)


# --- Antigravity: imported by hand only (see the README for the reason) ---

def parse_antigravity(data):
    try:
        buckets = [b for g in data["command"]["data"]["groups"] for b in g["buckets"]]
    except (KeyError, TypeError):
        raise ReadError("this is not the output of: agy -p /usage --output-format json")
    worst = {}
    for b in buckets:  # several model groups can share a window: keep the fullest one
        kind = {"weekly": "week", "monthly": "month"}.get(b.get("window"), "session")
        if b.get("remaining_fraction") is None:
            continue
        new = limit(kind, 100 * (1 - b["remaining_fraction"]), b.get("reset_time"))
        if kind not in worst or new["percent"] > worst[kind]["percent"]:
            worst[kind] = new
    if not worst:
        raise ReadError("Antigravity returned no limits")
    return [worst[k] for k in ("session", "week", "month") if k in worst]


READERS = {"claude": read_claude, "codex": read_codex, "copilot": read_copilot}


# --- Configuration and output ---

def check_config(config):
    """Returns the config, or raises ValueError with a message for people."""
    accounts = config.get("accounts")
    if not isinstance(accounts, list) or not 1 <= len(accounts) <= MAX_ACCOUNTS:
        raise ValueError(f"accounts: put between 1 and {MAX_ACCOUNTS}")
    names = [a.get("name") for a in accounts]
    if not all(isinstance(n, str) and n.strip() for n in names) or len(set(names)) != len(names):
        raise ValueError("accounts: every account needs its own name")
    for a in accounts:
        if a.get("provider") not in PROVIDERS:
            raise ValueError(f"{a['name']}: provider must be one of {', '.join(PROVIDERS)}")
        if a["provider"] == "copilot":
            if not re.fullmatch(r"[A-Za-z0-9-]+", a.get("username") or ""):
                raise ValueError(f"{a['name']}: username is missing or not valid")
            if not isinstance(a.get("quota"), (int, float)) or a["quota"] <= 0:
                raise ValueError(f"{a['name']}: quota must be the monthly requests of your plan")
            if not a.get("token_file"):
                raise ValueError(f"{a['name']}: token_file is missing")
    if not config.get("output_dir"):
        raise ValueError("output_dir is missing")
    return config


def load_config():
    with open(CONFIG, encoding="utf-8") as f:
        return check_config(json.load(f))


def write_atomic(path, text):
    """The iPhone never sees a half-written file."""
    fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)


def load_previous(path):
    try:
        with open(path, encoding="utf-8") as f:
            return {a["name"]: a for a in json.load(f)["accounts"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def collect(config, previous, only=None, readers=READERS):
    """Reads each account. One that fails keeps its last reading, with its old time."""
    accounts, errors = [], []
    for a in config["accounts"]:
        empty = {"name": a["name"], "provider": a["provider"], "read_at": None, "limits": []}
        old = previous.get(a["name"])
        kept = old if old and old.get("provider") == a["provider"] else empty
        if a["provider"] not in readers or (only and a["name"] != only):
            accounts.append(kept)
            continue
        now = datetime.now(timezone.utc)
        try:
            accounts.append({**empty, "read_at": iso(now), "limits": readers[a["provider"]](a, now)})
        except (ReadError, OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as e:
            errors.append(f"{a['name']}: {e if isinstance(e, ReadError) else type(e).__name__}")
            accounts.append(kept)
    return accounts, errors


def save(path, accounts):
    write_atomic(path, json.dumps({"version": 1, "accounts": accounts}, separators=(",", ":"), ensure_ascii=False))


def import_reading(config, path, name, text):
    account = next((a for a in config["accounts"] if a["name"] == name), None)
    if not account or account["provider"] != "antigravity":
        raise ReadError(f"there is no Antigravity account named {name}")
    try:
        limits = parse_antigravity(json.loads(text))
    except ValueError:
        raise ReadError("the file is not JSON")
    accounts, _ = collect(config, load_previous(path), readers={})
    for a in accounts:
        if a["name"] == name:
            a.update(read_at=iso(datetime.now(timezone.utc)), limits=limits)
    save(path, accounts)


def main(args):
    try:
        config = load_config()
    except (OSError, ValueError) as e:
        sys.exit(f"Cannot use {CONFIG}: {e}. Run configure.py first.")
    path = os.path.join(os.path.expanduser(config["output_dir"]), "usage.json")
    if args[:1] == ["import"] and len(args) in (2, 3):
        try:
            if len(args) == 3:
                with open(args[2], encoding="utf-8-sig") as f:
                    text = f.read()
            else:
                text = sys.stdin.read()
            import_reading(config, path, args[1], text)
        except (ReadError, OSError) as e:
            sys.exit(f"Not imported: {e}")
        return
    if args:
        sys.exit(__doc__)
    accounts, errors = collect(config, load_previous(path))
    save(path, accounts)
    for e in errors:
        print(datetime.now().isoformat(timespec="seconds"), e, file=sys.stderr)
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
