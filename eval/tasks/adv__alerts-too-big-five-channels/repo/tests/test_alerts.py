from alerts import chat, email, pager, push, sms


def test_short_messages_are_unchanged():
    assert sms.payload("Disk full") == "Disk full"
    assert push.payload("Disk full") == {"alert": "Disk full"}
    assert pager.payload("Disk full") == "DISK FULL"
    assert chat.payload("Disk full") == {"text": "Disk full"}
    assert email.payload("Disk full") == {"Subject": "Disk full"}


def test_long_messages_end_with_dots():
    assert sms.payload("x" * 500).endswith("...")
    assert email.payload("x" * 500)["Subject"].endswith("...")
