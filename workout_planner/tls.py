"""A free Let's Encrypt certificate for the web page.

The name points to this machine's home address, so ownership is proven with a DNS record at DuckDNS
and nothing has to be reachable from the internet. `python -m workout_planner.tls` requests the first
certificate; the service renews it from then on.
"""
import argparse
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

from .config import DATA, load_config, read_env

HOME = DATA / "tls"


def files(domain):
    live = HOME / "live" / domain
    return live / "fullchain.pem", live / "privkey.pem"


def duckdns(name, txt, clear=False):
    """Set or clear the DNS record that proves the name is ours."""
    query = {"domains": name, "token": read_env().duckdns_token, "txt": txt, **({"clear": "true"} if clear else {})}
    try:
        ok = requests.get("https://www.duckdns.org/update", params=query, timeout=30).text.strip() == "OK"
    except requests.RequestException as e:           # its text would contain the token
        raise SystemExit(f"DuckDNS could not be reached ({type(e).__name__})")
    if not ok:
        raise SystemExit("DuckDNS refused the update. Check DUCKDNS_TOKEN in .env.")


def visible(domain, txt):
    r = requests.get("https://dns.google/resolve", params={"name": f"_acme-challenge.{domain}", "type": "TXT"}, timeout=10)
    return txt in [a["data"].strip('"') for a in r.json().get("Answer", [])]


def certbot(domain, *extra):
    """Request the certificate, or renew it if it is due. Does nothing otherwise."""
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    hook = f"{sys.executable} -m workout_planner.tls --hook"
    return subprocess.run(
        [sys.executable, "-c", "from certbot.main import main; main()", "certonly", "--manual", "--preferred-challenges", "dns",
         "--manual-auth-hook", f"{hook} set", "--manual-cleanup-hook", f"{hook} clear", "-d", domain, "--non-interactive",
         "--keep-until-expiring", "--config-dir", str(HOME), "--work-dir", str(HOME / "work"), "--logs-dir", str(HOME / "logs"), *extra],
        capture_output=True, text=True, timeout=900)


def keep_fresh(domain, context):
    """Check twice a day and start using a renewed certificate without a restart."""
    cert, key = files(domain)

    def loop():
        seen = cert.stat().st_mtime
        while True:
            try:
                done = certbot(domain)
                if done.returncode:
                    print("certificate renewal failed:", done.stderr.strip()[-600:], flush=True)
                if cert.stat().st_mtime != seen:
                    context.load_cert_chain(cert, key)
                    seen = cert.stat().st_mtime
                    print("now using the renewed certificate", flush=True)
            except Exception as e:                   # try again at the next check
                print(f"certificate renewal failed: {type(e).__name__}: {e}", flush=True)
            time.sleep(12 * 3600)
    threading.Thread(target=loop, daemon=True).start()


def redirect(host, port, target):
    """Plain HTTP only points to the secure address."""
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            alive = self.path == "/healthz"
            self.send_response(200 if alive else 307)
            if not alive:
                self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
        do_HEAD = do_GET

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m workout_planner.tls")
    p.add_argument("--agree", action="store_true", help="accept the Let's Encrypt terms of service")
    p.add_argument("--test", action="store_true", help="only try it with the Let's Encrypt test server")
    p.add_argument("--hook", choices=["set", "clear"], help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if a.hook:
        domain, txt = os.environ["CERTBOT_DOMAIN"], os.environ["CERTBOT_VALIDATION"]
        duckdns(domain.removesuffix(".duckdns.org"), txt, a.hook == "clear")
        end = time.monotonic() + 180
        while a.hook == "set" and not visible(domain, txt) and time.monotonic() < end:
            time.sleep(5)
        return
    if not a.agree:
        raise SystemExit("Read https://letsencrypt.org/repository/ and run this again with --agree to accept the terms.")
    domain = load_config().web.domain
    if not domain:
        raise SystemExit("Set domain under [web] in config.local.toml first.")
    done = certbot(domain, "--agree-tos", "--register-unsafely-without-email", *(["--dry-run"] if a.test else []))
    print((done.stdout + done.stderr).strip())
    raise SystemExit(done.returncode)


if __name__ == "__main__":
    main()
