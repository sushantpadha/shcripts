#!/usr/bin/env python3
"""Send a plain-text mail over SMTP. Helper for scripts: pass --to, --subject and a body.

Settings come from the ### mail ### section of .env (read here if not already in the environment):
  MAIL_SMTP_HOST, MAIL_SMTP_PORT (465 = SSL, anything else = STARTTLS), MAIL_USER,
  MAIL_PASSWORD (app password, no spaces), MAIL_FROM (default MAIL_USER).

Usage:
  send-mail.py --to ADDR [--to ADDR ...] --subject TEXT [--body-file PATH] [--dry-run]
  Body comes from --body-file, or stdin when that is omitted.
  --dry-run prints the message headers and body, sends nothing, needs no password.

Exit 0 on success, 1 on error. Stdlib only. Never prints the password.
"""
import argparse
import email.utils
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(os.environ.get("SHCRIPTS_DIR") or Path(__file__).resolve().parents[2])


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"'))


def setting(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is not set in .env (see the ### mail ### section)")
    return value


def build(recipients: list[str], subject: str, body: str, sender: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=sender.rsplit("@", 1)[-1])
    msg.set_content(body)
    return msg


def send(msg: EmailMessage, host: str, port: int, user: str, password: str) -> None:
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=20) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls(context=context)
            smtp.login(user, password)
            smtp.send_message(msg)


def main() -> int:
    parser = argparse.ArgumentParser(description="Send a plain-text mail via SMTP settings in .env.")
    parser.add_argument("--to", action="append", required=True, help="recipient; repeat for more")
    parser.add_argument("--subject", required=True)
    parser.add_argument("--body-file", type=Path, help="file with the body; default: stdin")
    parser.add_argument("--dry-run", action="store_true", help="print the message, send nothing")
    args = parser.parse_args()

    load_env(ROOT / ".env")
    body = args.body_file.read_text(encoding="utf-8") if args.body_file else sys.stdin.read()
    sender = os.environ.get("MAIL_FROM", "").strip() or setting("MAIL_USER")
    msg = build(args.to, args.subject, body, sender)

    if args.dry_run:
        print(msg.as_string())
        return 0

    try:
        send(
            msg,
            setting("MAIL_SMTP_HOST"),
            int(os.environ.get("MAIL_SMTP_PORT", "465")),
            setting("MAIL_USER"),
            "".join(setting("MAIL_PASSWORD").split()),
        )
    except (smtplib.SMTPException, OSError) as exc:
        print(f"send-mail: failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Sent '{args.subject}' to {', '.join(args.to)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
