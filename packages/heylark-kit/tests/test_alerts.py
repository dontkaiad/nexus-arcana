from heylark_kit import alerts


def test_alert_escapes_and_names_the_bot():
    text = alerts.format_alert("arcana", "🔴", "error", "a <b> title", "body & more")
    assert text == "🔴 <b>🌒 arcana</b> · error\na &lt;b&gt; title\n<i>body &amp; more</i>"


def test_an_unknown_bot_is_the_core():
    assert alerts.format_event("x", "ℹ️", "note", "<code>1</code>").startswith("ℹ️ <b>☀️ nexus</b> · note\n")


def test_deploy_message():
    assert alerts.format_deploy_ok("zarya", "feat: тест", "abcdef123456") == "✅ <b>⭐ zarya</b> deployed\nfeat: тест\n<code>abcdef1</code>"


def test_the_summary_of_a_traceback_has_no_message_text():
    tb = 'Traceback (most recent call last):\n  File "/srv/app/x/y.py", line 7, in run\n    boom()\nValueError: секрет'
    assert alerts.tb_summary(tb) == ("ValueError", "y.py:7 in run")
