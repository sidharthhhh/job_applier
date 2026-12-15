"""
engine/radar/prefilter.py
Cheap rules before any AI is paid for: drop spam, giveaways, hashtag / mention stuffing, near-empty posts, the same
text posted again (copy-paste bots, one job cross-posted by many accounts) and posts outside your fields.

Nothing is deleted: every post is saved with prefilter = {"keep": bool, "reason": "..."} and the fields it belongs to
(`topics`), so a rule that was too strict can be checked and loosened later. Later phases analyse only kept posts.
"""

from __future__ import annotations

import hashlib
import re

from engine.radar.domains import keyword_index, topics_of

_SPAM = re.compile(
    r"\bgive\s?away\b|\bairdrop\b|follow\s*(?:and|&|\+)\s*(?:rt|retweet|repost)|like\s*(?:and|&|\+)\s*(?:rt|retweet|repost)|"
    r"\bdm\s+(?:me\s+)?for\s+(?:promo|promotion|paid|collab)|crypto\s+signals?|\bpump\b|\b\d{2,4}x\s+(?:gem|coin)|"
    r"free\s+followers|\bonlyfans\b|earn\s+\$?\d+[k]?\s*(?:daily|per\s+day|a\s+day|weekly)|"
    r"work\s+from\s+home\s+and\s+earn|join\s+my\s+telegram|whatsapp\s+me\s+for|assignment\s+help|"
    r"essay\s+(?:writing|help)|homework\s+help|\bcasino\b|\bbetting\b",
    re.IGNORECASE,
)
MIN_WORDS_CHARS = 30          # text left after links, mentions and hashtags
MAX_HASHTAGS = 8
MAX_MENTIONS = 8


def _bare(text: str) -> str:
    """The text without links, @mentions and #hashtags, spaces squeezed."""
    text = re.sub(r"https?://\S+|\S+\.\S+/\S*", " ", text or "")
    text = re.sub(r"[@#][\w]+", " ", text)
    return " ".join(text.split())


def text_hash(text: str) -> str:
    """Same words = same hash, whatever the links, mentions, hashtags, case, punctuation or emoji around them."""
    words = re.sub(r"[^a-z0-9]+", " ", _bare(text).lower()).split()
    return hashlib.sha1(" ".join(words).encode()).hexdigest() if words else ""


def check(post: dict, seen_hashes: set[str], need_topic: bool = True) -> tuple[bool, str]:
    """(keep, reason) for one post. `seen_hashes` = text hashes already saved or kept earlier in this batch."""
    text = post.get("text") or ""
    if _SPAM.search(text):
        return False, f"spam / giveaway words (\"{_SPAM.search(text).group(0)}\")"     # type: ignore[union-attr]
    hashtags = len(re.findall(r"(?:^|\s)#\w+", text)) or len(post.get("hashtags") or [])
    if hashtags >= MAX_HASHTAGS:
        return False, f"hashtag stuffing ({hashtags} hashtags)"
    mentions = len(re.findall(r"(?:^|\s)@\w+", text))
    if mentions >= MAX_MENTIONS:
        return False, f"mass mentions ({mentions})"
    if len(_bare(text)) < MIN_WORDS_CHARS:
        return False, "too little text"
    h = post.get("text_hash") or text_hash(text)
    if h and h in seen_hashes:
        return False, "same text as another post"
    if need_topic and not post.get("topics"):
        return False, "none of your fields' words"
    return True, ""


def mark(posts: list[dict], seen_hashes: set[str], domains: list[str] | None = None,
         custom_intents: tuple[str, ...] = ("custom",), intent: str = "") -> list[dict]:
    """
    Add text_hash, topics and prefilter to each post (in place, also returned). Posts from your own searches
    (intent 'custom') don't need a field word: you chose those searches.
    """
    index = keyword_index()
    if domains:
        index = {d: w for d, w in index.items() if d in domains} or index
    for post in posts:
        post["text_hash"] = text_hash(post.get("text") or "")
        post["topics"] = topics_of(post.get("text") or "", index)
        keep, reason = check(post, seen_hashes, need_topic=intent not in custom_intents)
        post["prefilter"] = {"keep": keep, "reason": reason}
        if keep and post["text_hash"]:
            seen_hashes.add(post["text_hash"])
    return posts
