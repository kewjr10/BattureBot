"""
notifier.py — Alerting for the trading bot suite.

Classes
-------
GmailNotifier   instance-based; send_daily(subject, body)
SlackAlerter    class-method-based; send(), macro_event(), black_swan_warning()

Module helpers
--------------
send_alert(message, level)  writes to alerts.log (always), Slack, Gmail, and
                             fires a Windows toast for CRITICAL level.
"""

import smtplib
import logging
import os
import requests
from datetime import datetime
from email.mime.text import MIMEText
from config import (
    GMAIL_SENDER, GMAIL_APP_PASSWORD, GMAIL_RECIPIENT,
    SLACK_WEBHOOK_URL,
)

logger = logging.getLogger(__name__)

ALERTS_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "alerts.log")


def _write_alert_log(level: str, message: str) -> None:
    """Append timestamped alert to file. Works without any credentials."""
    try:
        os.makedirs(os.path.dirname(ALERTS_LOG), exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(ALERTS_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{ts} [{level}] {message}\n")
    except Exception as e:
        logger.error(f"Alert log write failed: {e}")


def _send_toast(title: str, message: str) -> None:
    """Windows toast notification for CRITICAL alerts. Graceful no-op if unavailable."""
    try:
        from plyer import notification as _plyer_notif
        _plyer_notif.notify(
            title=title,
            message=message[:256],
            app_name="BattureBot",
            timeout=10,
        )
        return
    except Exception:
        pass
    try:
        from win10toast import ToastNotifier
        ToastNotifier().show_toast(title, message[:256], duration=10, threaded=True)
    except Exception:
        pass  # Graceful no-op — toast is best-effort


class GmailNotifier:
    def send_daily(self, subject: str, body: str) -> None:
        """Send a plain-text email via Gmail SMTP. No-ops if credentials are empty."""
        if not GMAIL_SENDER or not GMAIL_APP_PASSWORD or not GMAIL_RECIPIENT:
            logger.debug("Gmail credentials not configured — email skipped.")
            return
        try:
            msg = MIMEText(body)
            msg["Subject"] = subject
            msg["From"] = GMAIL_SENDER
            msg["To"] = GMAIL_RECIPIENT
            with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
                server.login(GMAIL_SENDER, GMAIL_APP_PASSWORD)
                server.sendmail(GMAIL_SENDER, GMAIL_RECIPIENT, msg.as_string())
            logger.info(f"Email sent: {subject}")
        except Exception as e:
            logger.error(f"Gmail send failed: {e}")


class SlackAlerter:
    @classmethod
    def send(cls, message: str, alert_type: str = "info") -> None:
        """Post a message to the configured Slack webhook. No-ops if webhook is empty."""
        if not SLACK_WEBHOOK_URL:
            logger.debug("Slack webhook not configured — message skipped.")
            return
        try:
            resp = requests.post(
                SLACK_WEBHOOK_URL,
                json={"text": message},
                timeout=10,
            )
            if resp.status_code != 200:
                logger.warning(f"Slack returned {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            logger.error(f"Slack send failed: {e}")

    @classmethod
    def macro_event(
        cls,
        event: str,
        risk_score: int,
        affected_sectors: list,
        opportunity: str,
    ) -> None:
        """Alert for a single macro event scored >= 6."""
        sectors_str = ", ".join(affected_sectors) if affected_sectors else "—"
        msg = (
            f"*MACRO EVENT* | Risk contribution: {risk_score}/100\n"
            f"*Event:* {event}\n"
            f"*Sectors affected:* {sectors_str}\n"
            f"*Trade opportunity:* {opportunity}"
        )
        cls.send(msg, alert_type="warning")

    @classmethod
    def black_swan_warning(
        cls,
        source: str,
        description: str,
        risk_score: int,
        recommended_action: str,
    ) -> None:
        """Alert when aggregate risk score exceeds the MACRO_RISK_CLOSE threshold."""
        msg = (
            f":rotating_light: *BLACK SWAN WARNING* | Aggregate risk: {risk_score}/100\n"
            f"*Source:* {source}\n"
            f"*Description:* {description}\n"
            f"*Recommended action:* {recommended_action}"
        )
        cls.send(msg, alert_type="critical")


def send_alert(message: str, level: str = "INFO") -> None:
    """
    Broadcast an alert through file log (always), Slack, Gmail, and Windows toast (CRITICAL).

    level: "INFO" | "WARNING" | "CRITICAL"
    """
    _write_alert_log(level, message)

    slack_msg = f"[CRITICAL] {message}" if level == "CRITICAL" else message
    SlackAlerter.send(slack_msg)
    GmailNotifier().send_daily(
        subject=f"[{level}] Trading Alert",
        body=message,
    )

    if level == "CRITICAL":
        _send_toast("BattureBot CRITICAL Alert", message)
