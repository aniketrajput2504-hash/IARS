"""SMTP and AWS SES email delivery adapters with strict production guardrails."""

from __future__ import annotations

import smtplib
import ssl
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Protocol

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.modules.notifications.renderer import sanitize_header_text

logger = get_logger(__name__)


class TransientNotificationError(Exception):
    """Retryable email transport error (network timeout, SMTP 4xx, SES throttle)."""


class PermanentNotificationError(Exception):
    """Non-retryable notification failure (bad address, auth/config failure, 5xx rejection)."""


@dataclass(slots=True)
class EmailSendResult:
    """Provider delivery receipt metadata."""

    provider: str
    message_id: str | None = None


class EmailSenderPort(Protocol):
    """Port implemented by SMTP, AWS SES, and dev-only mock email adapters."""

    def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> EmailSendResult: ...


def _validate_single_line_address(value: str, field_name: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned or "\r" in cleaned or "\n" in cleaned or "\x00" in cleaned:
        raise PermanentNotificationError(f"Invalid {field_name} address.")
    return cleaned


class SmtpEmailSender:
    """Delivers MIME multipart emails over SMTP/STARTTLS, SMTPS, or Mailpit."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> EmailSendResult:
        cfg = self._settings
        from_addr = _validate_single_line_address(cfg.from_email, "from_email")
        to_addr = _validate_single_line_address(to_email, "to_email")
        safe_subject = sanitize_header_text(subject, max_len=200)

        if cfg.environment == "production" and not (cfg.smtp_host or "").strip():
            raise PermanentNotificationError(
                "SMTP_HOST must be configured when EMAIL_PROVIDER=smtp in production."
            )

        msg = EmailMessage()
        msg["Subject"] = safe_subject
        msg["From"] = from_addr
        msg["To"] = to_addr
        msg["Message-ID"] = f"<{uuid.uuid4()}@iars.local>"
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")

        host = (cfg.smtp_host or "").strip()
        if not host:
            raise PermanentNotificationError("SMTP host is not configured.")

        timeout = cfg.smtp_timeout_seconds
        ssl_context = ssl.create_default_context()

        try:
            if cfg.smtp_use_ssl:
                with smtplib.SMTP_SSL(
                    host,
                    cfg.smtp_port,
                    timeout=timeout,
                    context=ssl_context,
                ) as server:
                    if cfg.smtp_user and cfg.smtp_password:
                        server.login(cfg.smtp_user, cfg.smtp_password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(host, cfg.smtp_port, timeout=timeout) as server:
                    server.ehlo()
                    if cfg.smtp_use_tls:
                        server.starttls(context=ssl_context)
                        server.ehlo()
                    if cfg.smtp_user and cfg.smtp_password:
                        server.login(cfg.smtp_user, cfg.smtp_password)
                    server.send_message(msg)
            return EmailSendResult(provider="smtp", message_id=str(msg["Message-ID"]))
        except smtplib.SMTPAuthenticationError as exc:
            raise PermanentNotificationError(f"SMTP authentication failed: {exc}") from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise PermanentNotificationError("SMTP server refused recipient address.") from exc
        except smtplib.SMTPResponseException as exc:
            if 400 <= exc.smtp_code < 500:
                raise TransientNotificationError(
                    f"SMTP transient {exc.smtp_code} response."
                ) from exc
            raise PermanentNotificationError(
                f"SMTP permanent {exc.smtp_code} rejection."
            ) from exc
        except (TimeoutError, smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError) as exc:
            raise TransientNotificationError(f"Transient SMTP transport failure: {exc}") from exc
        except smtplib.SMTPException as exc:
            raise PermanentNotificationError(f"SMTP delivery failed: {exc}") from exc
        except OSError as exc:
            raise TransientNotificationError(f"Transient SMTP socket error: {exc}") from exc


class SesEmailSender:
    """Delivers MIME emails via AWS SES (`boto3.client('ses')`)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        cfg = self._settings
        kwargs: dict[str, Any] = {"region_name": cfg.aws_ses_region}
        if cfg.aws_access_key_id and cfg.aws_secret_access_key:
            kwargs["aws_access_key_id"] = cfg.aws_access_key_id
            kwargs["aws_secret_access_key"] = cfg.aws_secret_access_key
        self._client = boto3.client("ses", **kwargs)
        return self._client

    def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> EmailSendResult:
        cfg = self._settings
        from_addr = _validate_single_line_address(cfg.from_email, "from_email")
        to_addr = _validate_single_line_address(to_email, "to_email")
        safe_subject = sanitize_header_text(subject, max_len=200)

        try:
            response = self._get_client().send_email(
                Source=from_addr,
                Destination={"ToAddresses": [to_addr]},
                Message={
                    "Subject": {"Data": safe_subject, "Charset": "UTF-8"},
                    "Body": {
                        "Text": {"Data": text_body, "Charset": "UTF-8"},
                        "Html": {"Data": html_body, "Charset": "UTF-8"},
                    },
                },
            )
            return EmailSendResult(
                provider="ses",
                message_id=str(response.get("MessageId")) if response else None,
            )
        except ClientError as exc:
            err_code = str(exc.response.get("Error", {}).get("Code", ""))
            http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if err_code in {"Throttling", "ServiceUnavailable", "RequestTimeout"} or (
                isinstance(http_status, int) and http_status >= 500
            ):
                raise TransientNotificationError(
                    f"AWS SES transient failure ({err_code or http_status})."
                ) from exc
            raise PermanentNotificationError(
                f"AWS SES rejected email ({err_code or http_status})."
            ) from exc
        except (BotoCoreError, TimeoutError, OSError) as exc:
            raise TransientNotificationError(f"AWS SES transport error: {exc}") from exc


class DevMockEmailSender:
    """Development/testing mock sender strictly prohibited in production."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> EmailSendResult:
        if self._settings.environment == "production" or not self._settings.email_allow_mock_in_dev:
            raise PermanentNotificationError(
                "Simulated email delivery is disabled; configure a real SMTP or AWS SES provider."
            )
        _ = (subject, html_body, text_body)
        logger.info("dev_mock_email_dispatched", recipient_domain=to_email.rsplit("@", 1)[-1])
        return EmailSendResult(provider="mock", message_id=f"mock-{uuid.uuid4().hex}")


def build_email_sender(settings: Settings | None = None) -> EmailSenderPort:
    """Instantiate configured email transport adapter (`smtp`, `ses`, or dev-only `mock`)."""
    cfg = settings or get_settings()
    provider = (cfg.email_provider or "smtp").strip().lower()
    if provider == "ses":
        return SesEmailSender(cfg)
    if provider == "mock":
        if cfg.environment == "production" or not cfg.email_allow_mock_in_dev:
            raise PermanentNotificationError(
                "EMAIL_PROVIDER=mock is strictly forbidden unless development mock mode is enabled."
            )
        return DevMockEmailSender(cfg)
    if provider == "smtp":
        return SmtpEmailSender(cfg)
    raise PermanentNotificationError(f"Unsupported EMAIL_PROVIDER '{provider}'.")
