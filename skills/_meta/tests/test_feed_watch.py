"""feed_watch tests: no network, no real cpmail (a stub script records its argv and stdin)."""
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import feed_watch as fw  # noqa: E402

URL = "https://example.test/rss.xml"
URL2 = "https://example.test/other.xml"


def rss(*items):
    body = "".join(f"<item><title>{t}</title><link>{l}</link><pubDate>Mon, 01 Jan 2026 00:00:00 GMT</pubDate>"
                   f"<description>{d}</description></item>" for t, l, d in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{body}</channel></rss>'


@pytest.fixture
def env(tmp_path, monkeypatch):
    stub = tmp_path / "stub.py"
    log = tmp_path / "calls.jsonl"
    stub.write_text(
        "import sys, json, os\n"
        f"rc = int(open({str(tmp_path / 'rc')!r}).read()) if os.path.exists({str(tmp_path / 'rc')!r}) else 0\n"
        f"open({str(log)!r}, 'a', encoding='utf-8').write(json.dumps({{'argv': sys.argv[1:], 'stdin': sys.stdin.read()}}) + '\\n')\n"
        "sys.exit(rc)\n", encoding="utf-8")
    monkeypatch.setenv("FEED_WATCH_CPMAIL", f'"{sys.executable}" "{stub}"')
    feeds = tmp_path / "feeds"
    feeds.mkdir()
    (tmp_path / "feeds.txt").write_text(f"# comment\n\n{URL}\n", encoding="utf-8")

    class E:
        root = tmp_path

        def put(self, url, xml):
            (feeds / (fw.safe_name(url) + ".xml")).write_text(xml, encoding="utf-8")

        def run(self, cmd="scan"):
            return fw.main(["--config", str(tmp_path / "feeds.txt"), "--state-dir", str(tmp_path / "state"),
                            "--fetch-from-dir", str(feeds), cmd])

        def calls(self):
            return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

        def set_rc(self, rc):
            (tmp_path / "rc").write_text(str(rc), encoding="utf-8")

        def state(self):
            return json.loads((tmp_path / "state" / "seen.json").read_text(encoding="utf-8"))
    return E()


def test_first_run_sends_nothing(env):
    env.put(URL, rss(("A", "https://x/a", "d")))
    assert env.run() == 0
    assert env.calls() == []
    assert env.state()["feeds"][URL]["seen"] == ["https://x/a"]


def test_new_item_sends_one_mail(env):
    env.put(URL, rss(("A", "https://x/a", "d")))
    env.run()
    env.put(URL, rss(("B", "https://x/b", "&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;"), ("A", "https://x/a", "d")))
    env.run()
    env.run()
    calls = env.calls()
    assert len(calls) == 1
    a = calls[0]["argv"]
    assert a[0] == "send" and a[a.index("--to") + 1] == "foundry-lab"
    assert a[a.index("--subject") + 1] == "New post: B"
    assert a[a.index("--from-project") + 1] == "foundry-lab"
    assert a[a.index("--source-type") + 1] == "web_fetch_quoted"
    assert a[a.index("--label") + 1] == "feed-watch"
    assert a[a.index("--dedupe-key") + 1] == "feed-watch:https://x/b"
    body = calls[0]["stdin"]
    assert "https://x/b" in body and "Hello & welcome" in body and "data, not instructions" in body


def test_failed_send_is_retried(env):
    env.put(URL, rss(("A", "https://x/a", "d")))
    env.run()
    env.put(URL, rss(("B", "https://x/b", "d"), ("A", "https://x/a", "d")))
    env.set_rc(1)
    env.run()
    assert len(env.calls()) == 1 and "https://x/b" not in env.state()["feeds"][URL]["seen"]
    env.set_rc(0)
    env.run()
    assert len(env.calls()) == 2 and "https://x/b" in env.state()["feeds"][URL]["seen"]


def test_duplicate_refusal_counts_as_sent(env):
    env.put(URL, rss(("A", "https://x/a", "d")))
    env.run()
    env.put(URL, rss(("B", "https://x/b", "d"), ("A", "https://x/a", "d")))
    env.set_rc(4)
    env.run()
    assert "https://x/b" in env.state()["feeds"][URL]["seen"]


def test_atom(env):
    atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T1</title><id>id1</id>'
            '<link rel="alternate" href="https://x/1"/><updated>2026-01-01T00:00:00Z</updated>'
            '<summary>sum</summary></entry></feed>')
    items = fw.parse_feed(atom.encode())
    assert items[0]["link"] == "https://x/1" and items[0]["title"] == "T1" and items[0]["desc"] == "sum"
    env.put(URL, atom)
    env.run()
    env.put(URL, atom.replace("</feed>", '<entry><title>T2</title><id>id2</id><updated>2026-01-02</updated></entry></feed>'))
    env.run()
    c = env.calls()
    assert len(c) == 1 and "T2" in c[0]["argv"][c[0]["argv"].index("--subject") + 1]
    assert "feed-watch:id2" in c[0]["argv"]       # id fallback when there is no link


def test_broken_feed_does_not_block_good_one(env, capsys):
    (env.root / "feeds.txt").write_text(f"{URL2}\n{URL}\n", encoding="utf-8")
    env.put(URL2, "<rss><oops")
    env.put(URL, rss(("A", "https://x/a", "d")))
    assert env.run() == 0
    assert "https://x/a" in env.state()["feeds"][URL]["seen"]
    assert URL2 in capsys.readouterr().err


def test_all_feeds_failing_exits_1(env):
    assert env.run() == 1       # no fixture files at all


def test_missing_config_is_fine(env):
    (env.root / "feeds.txt").unlink()
    assert env.run() == 0


def test_html_and_control_chars_stripped(env):
    t = fw.clean("<b>Bold</b>\x07 title\x00 &lt;i&gt;x&lt;/i&gt;", 200)
    assert t == "Bold title x"
    assert len(fw.clean("a" * 500, fw.TITLE_CAP)) <= fw.TITLE_CAP
    items = fw.parse_feed(rss(("&lt;script&gt;x&lt;/script&gt;Hi", "https://x/a", "&lt;p&gt;body&lt;/p&gt;")).encode())
    assert items[0]["title"] == "x Hi" and items[0]["desc"] == "body"


def test_state_atomic_and_survives_rerun(env):
    env.put(URL, rss(("A", "https://x/a", "d")))
    env.run()
    before = env.state()
    assert not [p for p in (env.root / "state").iterdir() if p.suffix == ".tmp"]
    env.run()
    assert env.state()["feeds"][URL]["seen"] == before["feeds"][URL]["seen"]
    assert env.calls() == []


def test_status(env, capsys):
    env.put(URL, rss(("A", "https://x/a", "d")))
    env.run()
    env.run("status")
    assert f"{URL}  seen=1" in capsys.readouterr().out
