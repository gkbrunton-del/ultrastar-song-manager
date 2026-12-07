"""Matching a song to its YouTube video (sources/ytmatch.py).  No network:
the yt-dlp search is stood in for."""
from ultrastar.sources import ytmatch


def cand(title, channel="Someone", duration=258, views=0, vid="x"):
    return {"url": f"https://www.youtube.com/watch?v={vid}", "id": vid, "title": title,
            "channel": channel, "duration": duration, "views": views}


def best(cands, artist="Oasis", title="Wonderwall", length=258):
    return ytmatch.rank(cands, artist, title, length)[0]["title"]


def test_official_video_beats_live_cover_karaoke_and_lyrics():
    cands = [cand("Oasis - Wonderwall (Live at Knebworth)", "Oasis"),
             cand("Wonderwall - Oasis (Acoustic Cover)", "Guitar Guy"),
             cand("Oasis - Wonderwall (Karaoke Version)", "Sing King"),
             cand("Oasis - Wonderwall (Lyrics)", "Lyric Vibes"),
             cand("Oasis - Wonderwall (Official Video)", "OasisVEVO")]
    assert best(cands) == "Oasis - Wonderwall (Official Video)"
    ranked = ytmatch.rank(cands, "Oasis", "Wonderwall", 258)
    assert ranked[0]["confidence"] == "High"
    assert [c["title"] for c in ranked][-1] in (
        "Wonderwall - Oasis (Acoustic Cover)", "Oasis - Wonderwall (Karaoke Version)")


def test_official_in_the_title_is_preferred_over_an_unlabelled_upload():
    # the official release is what the synced lyrics are timed to
    cands = [cand("I Know Ur Girlfriend Hates Me", "Annie - Topic", 187, vid="topic"),
             cand("Annie - I Know Ur Girlfriend Hates Me", "Annie", 187, vid="plain"),
             cand("Annie - I Know Ur Girlfriend Hates Me (Official)", "Some Label", 195,
                  vid="official")]
    ranked = ytmatch.rank(cands, "Annie", "I Know Ur Girlfriend Hates Me", 187)
    assert ranked[0]["id"] == "official"


def test_words_in_the_song_title_are_not_penalised():
    cands = [cand("Oasis - Live Forever (Official Video)", "Oasis", 276),
             cand("Oasis - Some Might Say (Official Video)", "Oasis", 276)]
    assert best(cands, title="Live Forever", length=276) == \
        "Oasis - Live Forever (Official Video)"
    pts, why = ytmatch.score(cands[0], "Oasis", "Live Forever", 276)
    assert "-live" not in why


def test_length_decides_between_versions():
    cands = [cand("Oasis - Champagne Supernova", "Oasis - Topic", 451, vid="a"),
             cand("Oasis - Champagne Supernova", "Oasis - Topic", 300, vid="b")]
    assert ytmatch.rank(cands, "Oasis", "Champagne Supernova", 451)[0]["id"] == "a"
    long_one = cand("Oasis - Wonderwall 1 hour", "x", 3600)
    pts, why = ytmatch.score(long_one, "Oasis", "Wonderwall", 0)
    assert "odd length" in why and pts < 30


def test_find_searches_once_caches_and_remembers_a_hand_picked_video(monkeypatch):
    searched = []
    results = [cand("Oasis - Wonderwall (Official Video)", "OasisVEVO", vid="good"),
               cand("Oasis - Wonderwall (Live)", "Oasis", vid="live")]
    monkeypatch.setattr(ytmatch, "search", lambda q, n=6: searched.append(q) or results)
    m = ytmatch.find("Oasis", "Wonderwall", 258)
    assert m["best"]["id"] == "good" and not m["chosen"]
    assert searched == ["Oasis Wonderwall official"]
    ytmatch.choose("Oasis", "Wonderwall", m["candidates"][1])
    again = ytmatch.find("oasis", "WONDERWALL", 258)
    assert searched == ["Oasis Wonderwall official"]          # from the cache
    assert again["best"]["id"] == "live" and again["chosen"]


def test_search_reads_yt_dlp_flat_results(monkeypatch):
    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, q, download):
            assert q == "ytsearch3:Oasis Wonderwall" and not download
            assert self.opts["extract_flat"]
            return {"entries": [{"id": "abc", "title": "T", "channel": "C", "duration": 258.0,
                                 "view_count": 10}, None, {"title": "no id"}]}
    monkeypatch.setattr(ytmatch, "_ydl", FakeYDL)
    assert ytmatch.search("Oasis Wonderwall", 3) == [
        {"url": "https://www.youtube.com/watch?v=abc", "id": "abc", "title": "T",
         "channel": "C", "duration": 258, "views": 10}]


def test_nothing_sensible_found_gives_no_best(monkeypatch):
    monkeypatch.setattr(ytmatch, "search", lambda q, n=6: [
        cand("Totally different song reaction", "x", 600)])
    assert ytmatch.find("Oasis", "Wonderwall", 258)["best"] is None


def test_age_restricted_videos_are_ranked_out(monkeypatch):
    cands = [{"url": "https://www.youtube.com/watch?v=aaaaaaaaaaa", "title": "Nirvana - On A "
              "Plain (Audio)", "channel": "Nirvana", "duration": 196},
             {"url": "https://www.youtube.com/watch?v=bbbbbbbbbbb", "title": "Nirvana - On A "
              "Plain (Official Audio)", "channel": "NirvanaVEVO", "duration": 196},
             {"url": "https://www.youtube.com/watch?v=ccccccccccc", "title": "Nirvana - On A "
              "Plain", "channel": "x", "duration": 196, "age_limit": 18}]
    monkeypatch.setattr(ytmatch, "search", lambda q, n=6: [dict(c) for c in cands])
    m = ytmatch.find("Nirvana", "On a plain", 196)
    best = m["best"]["url"]
    assert {c["url"]: c["age_restricted"] for c in m["candidates"]}[cands[2]["url"]]
    ytmatch.mark_restricted(best)                       # a download found out
    m2 = ytmatch.find("Nirvana", "On a plain", 196)
    assert m2["best"]["url"] not in (best, cands[2]["url"])
    assert ytmatch.next_match("Nirvana", "On a plain", [m2["best"]["url"]]) is None
    assert ytmatch.video_id("https://youtu.be/ccccccccccc?t=3") == "ccccccccccc"
