import pytest
from app.config import validate


def test_reject_unsafe_configuration(monkeypatch):
    cfg = dict(
        REMNAWAVE_URL="https://panel.example.org",
        REMNAWAVE_TOKEN="test",
        PUBLIC_URL="https://vpn.example.org",
        TELEGRAM_SECRET="a" * 45,
        YOOKASSA_WEBHOOK_SECRET="b" * 45,
        YOOKASSA_TEST="1",
        YOOKASSA_RECEIPTS="0",
        YOOKASSA_SHOP_ID="",
        YOOKASSA_SECRET_KEY="",
    )
    for key, value in cfg.items():
        monkeypatch.setenv(key, value)
    validate()
    for key, bad in [
        ("REMNAWAVE_URL", "http://example.org"),
        ("TELEGRAM_SECRET", "b" * 45),
        ("YOOKASSA_TEST", "false"),
        ("YOOKASSA_SECRET_KEY", "test"),
    ]:
        monkeypatch.setenv(key, bad)
        with pytest.raises(RuntimeError):
            validate()
        monkeypatch.setenv(key, cfg[key])
