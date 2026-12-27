#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Sets up UsageWidget on the machine that stays on.

    configure.py            ask everything, write the files and schedule the readings
    configure.py --generate write the phone files again from the saved configuration

It creates the configuration, a folder with an unguessable name to serve over
HTTPS (usage.json, widget.js and index.html) and one line in your crontab.
"""
import getpass, json, os, re, secrets, shlex, shutil, subprocess, sys, urllib.error, urllib.request

import usage

HERE = os.path.dirname(os.path.abspath(__file__))
MARK = "# usage-widget"
HOMES = {"claude": "~/.claude", "codex": "~/.codex"}


def ask(question, default=None, check=None):
    while True:
        answer = input(f"{question}{f' [{default}]' if default else ''}: ").strip() or (default or "")
        problem = "Please write something." if not answer else check(answer) if check else None
        if not problem:
            return answer
        print("  " + problem)


def choose(question, options, default=None):
    return ask(f"{question} ({'/'.join(options)})", default,
               lambda a: None if a in options else f"Write one of: {', '.join(options)}")


def positive(answer):
    return None if re.fullmatch(r"[1-9]\d*", answer) else "Write a whole number above 0."


def https_url(answer):
    return None if re.fullmatch(r"https://[^\s\"'<>\\?#]+", answer) else "It must start with https:// and have no spaces."


def ask_account(number, used, folder):
    name = ask(f"\nAccount {number}. Name shown in the widget", None,
               lambda a: "That name is already used." if a in used else "Use 16 characters at most." if len(a) > 16 else None)
    account = {"name": name, "provider": choose("  Provider", usage.PROVIDERS, "claude")}
    if account["provider"] in HOMES:
        account["home"] = ask("  Folder where this account is signed in", HOMES[account["provider"]],
                              lambda a: None if os.path.isdir(os.path.expanduser(a)) else "That folder does not exist.")
    elif account["provider"] == "copilot":
        account["username"] = ask("  GitHub username", None,
                                  lambda a: None if re.fullmatch(r"[A-Za-z0-9-]+", a) else "That is not a GitHub username.")
        account["quota"] = int(ask("  Premium requests per month in your plan", "300", positive))
        account["token_file"] = os.path.join(folder, f"copilot-{number}.token")
        token = ""
        while not token:
            token = getpass.getpass("  GitHub token (it is not shown): ").strip()
        write_private(account["token_file"], token)
    else:
        print("  Antigravity is imported by hand. The README explains how and why.")
    return account


def write_private(path, text):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o600)


def ask_config():
    config = {"language": choose("Language of the widget", ("en", "es"), "en"), "accounts": []}
    count = int(choose("How many accounts", ("1", "2", "3", "4"), "1"))
    for i in range(count):
        config["accounts"].append(ask_account(i + 1, [a["name"] for a in config["accounts"]], os.path.dirname(usage.CONFIG)))
    print("\nYour web server must already serve a folder over HTTPS.")
    folder = ask("Folder on this machine", None,
                 lambda a: None if os.path.isdir(os.path.expanduser(a)) else "That folder does not exist.")
    url = ask("Public address of that folder", None, https_url)
    secret = secrets.token_urlsafe(24)
    config["output_dir"] = os.path.join(os.path.abspath(os.path.expanduser(folder)), secret)
    config["url"] = f"{url.rstrip('/')}/{secret}/"
    return config


def fill(template, config):
    """Puts the values of this person in a template. JSON strings are valid in JavaScript."""
    values = {"__URL__": config["url"] + "usage.json", "__LANGUAGE__": config["language"]}
    for mark, value in values.items():
        template = template.replace(f'"{mark}"', json.dumps(value))
    return template


def generate(config, templates=os.path.join(HERE, "templates")):
    os.makedirs(config["output_dir"], mode=0o755, exist_ok=True)
    for source, target in (("widget.js", "widget.js"), ("install.html", "index.html")):
        with open(os.path.join(templates, source), encoding="utf-8") as f:
            usage.write_atomic(os.path.join(config["output_dir"], target), fill(f.read(), config))


def cron_line():
    log = os.path.join(os.path.dirname(usage.CONFIG), "last-error.log")
    command = " ".join(shlex.quote(x) for x in (sys.executable, os.path.join(HERE, "usage.py")))
    config = f"USAGE_WIDGET_CONFIG={shlex.quote(usage.CONFIG)} " if "USAGE_WIDGET_CONFIG" in os.environ else ""
    line = f"*/15 * * * * {config}nice -n 15 {command} >/dev/null 2>{shlex.quote(log)} {MARK}"
    return line.replace("%", r"\%")  # cron treats a bare % as a line break


def with_cron_line(current, line):
    """Adds our line, or replaces the one from an earlier configure. The rest stays as it was."""
    kept = [l for l in current.splitlines() if not l.endswith(MARK)]
    return "\n".join(kept + [line]) + "\n"


def schedule():
    p = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if p.returncode and "no crontab" not in p.stderr.lower():
        sys.exit(f"Could not read your crontab, so it was not changed: {p.stderr.strip()}")
    subprocess.run(["crontab", "-"], input=with_cron_line(p.stdout, cron_line()), text=True, check=True)


def first_reading(config):
    path = os.path.join(config["output_dir"], "usage.json")
    accounts, errors = usage.collect(config, usage.load_previous(path))
    usage.save(path, accounts)
    for a in accounts:
        shown = ", ".join(f"{l['kind']} {l['percent']}%" for l in a["limits"]) or "no data yet"
        print(f"  {a['name']}: {shown}")
    for e in errors:
        print("  Problem. " + e)


def check_public(config):
    try:
        request = urllib.request.Request(config["url"] + "usage.json", headers={"User-Agent": "usage-widget"})
        with urllib.request.urlopen(request, timeout=15) as answer:
            return "accounts" in json.load(answer)
    except (urllib.error.URLError, OSError, ValueError):
        return False


def main(args):
    if args not in ([], ["--generate"]):
        sys.exit(__doc__)
    if args:
        try:
            generate(usage.load_config())
        except (OSError, ValueError) as e:
            sys.exit(f"Could not write the files: {e}")
        print("Files written again.")
        return
    if os.name == "nt" or not shutil.which("crontab"):
        sys.exit("configure.py needs Linux or macOS with cron. On Windows, use WSL or a server.")
    if os.path.exists(usage.CONFIG) and choose(f"{usage.CONFIG} exists. Replace it", ("yes", "no"), "no") == "no":
        sys.exit("Nothing changed.")
    config = usage.check_config(ask_config())
    write_private(usage.CONFIG, json.dumps(config, indent=2, ensure_ascii=False) + "\n")
    generate(config)
    print("\nFirst reading:")
    first_reading(config)
    if choose("\nRead every 15 minutes with cron", ("yes", "no"), "yes") == "yes":
        schedule()
    if not check_public(config):
        print(f"\nCareful: {config['url']}usage.json does not answer yet. Check your web server.")
    print(f"\nOpen this on your iPhone. Do not share it, anyone with the link sees your percentages:\n{config['url']}")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")
