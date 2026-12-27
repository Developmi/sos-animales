"""The sender shows a name, replies go to the general address, and neither breaks delivery."""

from unittest.mock import MagicMock, patch

from app.config import settings
from app.shared.email import ResendEmailProvider, SmtpEmailProvider, sender_header


def test_the_sender_header_has_a_display_name() -> None:
    with (
        patch.object(settings, "FROM_EMAIL", "noreply@sosanimales.app"),
        patch.object(settings, "FROM_NAME", "SOS Animales"),
    ):
        assert sender_header() == "SOS Animales <noreply@sosanimales.app>"


def test_a_display_name_cannot_inject_headers() -> None:
    with (
        patch.object(settings, "FROM_EMAIL", "noreply@sosanimales.app"),
        patch.object(settings, "FROM_NAME", "SOS\r\nBcc: x@y.z"),
    ):
        header = sender_header()
    assert "\n" not in header and "\r" not in header


def test_reply_to_defaults_to_the_general_address_not_a_personal_one() -> None:
    assert settings.REPLY_TO_EMAIL == "info@sosanimales.app"


def test_resend_gets_the_named_sender_and_reply_to() -> None:
    response = MagicMock(status_code=200)
    with (
        patch.object(settings, "FROM_EMAIL", "noreply@sosanimales.app"),
        patch.object(settings, "RESEND_API_KEY", "re_test"),
        patch("app.shared.email.httpx.Client") as client,
    ):
        client.return_value.__enter__.return_value.post.return_value = response
        assert ResendEmailProvider().send("a@sos-e2e.com", "Asunto", "t", "<p>h</p>")
        payload = client.return_value.__enter__.return_value.post.call_args.kwargs[
            "json"
        ]
    assert payload["from"] == "SOS Animales <noreply@sosanimales.app>"
    assert payload["reply_to"] == "info@sosanimales.app"


def test_smtp_gets_the_named_sender_and_reply_to() -> None:
    server = MagicMock()
    with (
        patch.object(settings, "FROM_EMAIL", "noreply@sosanimales.app"),
        patch.object(settings, "SMTP_USER", "u"),
        patch.object(settings, "SMTP_PASSWORD", "p"),
        patch("app.shared.email._get_smtp_client") as get_client,
        patch("app.shared.email._prepare_and_login"),
    ):
        get_client.return_value.__enter__.return_value = server
        assert SmtpEmailProvider().send("a@sos-e2e.com", "Asunto", "t", "<p>h</p>")
    message = server.send_message.call_args.args[0]
    assert message["From"] == "SOS Animales <noreply@sosanimales.app>"
    assert message["Reply-To"] == "info@sosanimales.app"
