#!/usr/bin/env python3
"""Single source of truth for platform capabilities exposed through lookup's MCP.

The local Skill and the MCP both execute the same OpenCLI actions. This table is the only place
that says which read-only actions the MCP offers, how tool parameters translate to CLI options,
and why every remaining read action stays local. lookup_mcp.py derives its allowlist, argument
building, validation and capability report from it.

What upstream adds is not exposed until someone adds it here. `python3 scripts/platform_routes.py --check`
compares the table with the *installed* OpenCLI: it fails when something the table uses is gone and
lists new actions and options for a decision. selftest and every OpenCLI upgrade run the same comparison.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Mapping

FILTERS = ("sort", "time_range", "content_type", "author", "community")
SINCE_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}


@dataclass(frozen=True)
class Action:
    """One read-only OpenCLI action and its translation from tool parameters."""
    site: str
    name: str
    max_limit: int = 0                       # 0: the action has no --limit
    browser: bool = True                     # browser actions accept --window
    fixed: tuple[str, ...] = ()              # always passed
    choices: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)
    options: Mapping[str, str] = field(default_factory=dict)   # free-text parameter -> option
    since_operator: bool = False             # time_range becomes a since: query operator
    paged: bool = False                      # accepts --page
    replies: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())  # args without / with nested replies
    record: bool = False                     # field/value rows describing one object
    target: str = r"[^\s-][^\s]{0,299}"      # accepted positional target (user/community actions)
    unused: frozenset[str] = frozenset()     # CLI options deliberately not exposed

    @property
    def key(self) -> tuple[str, str]:
        return self.site, self.name

    def supported(self) -> dict[str, object]:
        out: dict[str, object] = {name: sorted(values) for name, values in self.choices.items()}
        if self.since_operator:
            out["time_range"] = sorted(SINCE_DAYS)
        out.update({name: "text" for name in self.options})
        if self.paged:
            out["page"] = "integer"
        if self.max_limit:
            out["max_limit"] = self.max_limit
        return out


class UnsupportedFilter(ValueError):
    """A requested filter cannot be honoured; never silently dropped."""


def _opt(name: str, **values: str) -> dict[str, tuple[str, ...]]:
    return {key: (name, value) for key, value in values.items()}


SEARCH: dict[str, Action] = {
    "x": Action("twitter", "search", 50, since_operator=True, options={"author": "--from"}, choices={
        "sort": _opt("--product", relevance="top", popular="top", latest="live"),
        "content_type": _opt("--has", image="images", video="videos"),
    }, unused=frozenset({"type", "filter", "exclude", "coverage", "top-by-engagement"})),
    "xiaohongshu": Action("xiaohongshu", "search", 50, choices={
        "sort": _opt("--sort", relevance="comprehensive", popular="most-liked", latest="latest"),
        "time_range": _opt("--publish-time", day="day", week="week"),
        "content_type": _opt("--note-type", image="image", video="video"),
    }, unused=frozenset({"type", "scope", "location"})),
    "weixin": Action("weixin", "search", 10, paged=True),
    "youtube": Action("youtube", "search", 50, choices={
        "sort": _opt("--sort", relevance="relevance", popular="views", latest="date"),
        "time_range": _opt("--upload", day="today", week="week", month="month", year="year"),
        "content_type": _opt("--type", video="video", channel="channel", playlist="playlist"),
    }, unused=frozenset({"partial"})),
    "bilibili": Action("bilibili", "search", 50, paged=True, choices={
        "content_type": _opt("--type", video="video", user="user"),
        "time_range": _opt("--within-days", day="1", week="7", month="30", year="365"),
    }),
    "douyin": Action("douyin", "search", 30),
    "reddit": Action("reddit", "search", 50, options={"community": "--subreddit"}, choices={
        "sort": _opt("--sort", relevance="relevance", popular="top", latest="new"),
        "time_range": _opt("--time", day="day", week="week", month="month", year="year"),
    }),
    "hackernews": Action("hackernews", "search", 50, browser=False, choices={
        "sort": _opt("--sort", relevance="relevance", latest="date"),
    }),
    "xueqiu": Action("xueqiu", "search", 50),
}

COMMENTS: dict[str, Action] = {
    "x": Action("twitter", "thread", 50, unused=frozenset({"sort", "coverage", "top-by-engagement"})),
    "xiaohongshu": Action("xiaohongshu", "comments", 50, replies=((), ("--with-replies", "true"))),
    "youtube": Action("youtube", "comments", 50),
    "bilibili": Action("bilibili", "comments", 50, unused=frozenset({"parent", "top"})),
    "douyin": Action("douyin", "comments", 50, fixed=("--timeout", "25"),
                     unused=frozenset({"replies", "min-replies"})),
    "reddit": Action("reddit", "read", 50, replies=(("--depth", "1"), ("--depth", "3")), unused=frozenset(
        {"sort", "replies", "max-length", "expand-more", "expand-rounds", "allow-partial"})),
    "v2ex": Action("v2ex", "replies", 50, browser=False),
    "hackernews": Action("hackernews", "read", 50, browser=False,
                         replies=(("--depth", "1"), ("--depth", "3")), unused=frozenset({"replies", "max-length"})),
}

USER_POSTS: dict[str, Action] = {
    "x": Action("twitter", "tweets", 50, target=r"[A-Za-z0-9_]{1,15}",
                unused=frozenset({"page-delay", "coverage", "expand-urls", "top-by-engagement"})),
    "douyin": Action("douyin", "user-videos", 20, fixed=("--with_comments", "false"),
                     target=r"[A-Za-z0-9_][A-Za-z0-9_-]{9,127}", unused=frozenset({"comment_limit"})),
    "xiaohongshu": Action("xiaohongshu", "user", 50, fixed=("--timeout", "25"), target=r"[a-fA-F0-9]{24}"),
    "youtube": Action("youtube", "channel", 30, record=True, target=r"@?[\w.][\w.-]{1,99}"),
    "bilibili": Action("bilibili", "user-videos", 50, paged=True, target=r"[0-9]{1,20}", choices={
        "sort": _opt("--order", latest="pubdate", popular="click"),
    }),
    "reddit": Action("reddit", "user-posts", 50, target=r"[A-Za-z0-9_][A-Za-z0-9_-]{1,29}"),
    "v2ex": Action("v2ex", "user", 20, browser=False, target=r"[A-Za-z0-9_]{1,40}"),
}

# Popular lists. "community" is the subreddit or V2EX node; the second action serves it.
TRENDING: dict[str, Action] = {
    "x": Action("twitter", "trending", 50),
    "bilibili": Action("bilibili", "hot", 50),
    "reddit": Action("reddit", "popular", 50),
    "v2ex": Action("v2ex", "hot", 50, browser=False),
    "hackernews": Action("hackernews", "top", 50, browser=False),
    "xueqiu": Action("xueqiu", "hot-stock", 50, unused=frozenset({"type"})),
}
COMMUNITY: dict[str, Action] = {
    "reddit": Action("reddit", "subreddit", 50, target=r"[A-Za-z0-9_]{2,50}", choices={
        "sort": _opt("--sort", popular="top", latest="new", relevance="hot"),
        "time_range": _opt("--time", day="day", week="week", month="month", year="year"),
    }),
    "v2ex": Action("v2ex", "node", 20, browser=False, target=r"[a-z0-9_-]{1,50}"),
}

# Body, transcript and metadata readers; URL parsing stays in lookup_mcp.route().
READ: dict[str, Action] = {
    "x": COMMENTS["x"],
    "x_article": Action("twitter", "article"),
    "xiaohongshu": Action("xiaohongshu", "note"),
    "youtube": Action("youtube", "transcript", unused=frozenset({"mode"}), options={"lang": "--lang"}),
    "bilibili": Action("bilibili", "subtitle", paged=True, options={"lang": "--lang"}),
    "douyin": Action("douyin", "lookup-read"),
    "douyin_video": Action("douyin", "detail"),
    "reddit": COMMENTS["reddit"],
    "v2ex": Action("v2ex", "topic", browser=False),
    "hackernews": COMMENTS["hackernews"],
}
MEDIA: dict[str, Action] = {
    "youtube": Action("youtube", "video", record=True),
    "bilibili": Action("bilibili", "video", record=True, paged=True),
}

GROUPS: dict[str, dict[str, Action]] = {
    "search": SEARCH, "comments": COMMENTS, "user_posts": USER_POSTS, "trending": TRENDING,
    "community": COMMUNITY, "read": READ, "media": MEDIA,
}
ALLOWED: dict[tuple[str, str], Action] = {}
for _group in GROUPS.values():
    for _action in _group.values():
        ALLOWED.setdefault(_action.key, _action)

_PRIVATE = "private account data"
_WRITES = "writes local files"
_CREATOR = "creator backend of the signed-in account"
_NICHE = "low-frequency; use the local Skill"
# Read actions of exposed sites that stay local on purpose. Every entry needs a reason.
LOCAL_ONLY: dict[str, dict[str, str]] = {
    "twitter": {**dict.fromkeys(("bookmark-folder", "bookmark-folders", "bookmarks", "device-follow", "likes",
                                 "lists", "notifications", "timeline", "whoami"), _PRIVATE),
                **dict.fromkeys(("collection", "followers", "following", "list-members", "list-tweets", "profile"),
                                _NICHE), "download": _WRITES},
    "xiaohongshu": {**dict.fromkeys(("feed", "liked", "notifications", "saved", "user-following", "whoami"), _PRIVATE),
                    **dict.fromkeys(("creator-note-detail", "creator-notes", "creator-notes-summary",
                                     "creator-profile", "creator-stats", "draft-open", "drafts"), _CREATOR),
                    **dict.fromkeys(("live-comments", "suggest", "user-info"), _NICHE), "download": _WRITES},
    "youtube": {**dict.fromkeys(("feed", "history", "subscriptions", "watch-later", "whoami"), _PRIVATE),
                "channel-videos": "the exposed channel action already lists recent uploads", "playlist": _NICHE},
    "bilibili": {**dict.fromkeys(("dynamic", "feed", "feed-detail", "following", "history", "me", "watch-later", "whoami"),
                                 _PRIVATE),
                 "creator-stats": _CREATOR, "download": _WRITES,
                 **dict.fromkeys(("danmaku", "ranking", "summary", "user-info"), _NICHE)},
    "douyin": {**dict.fromkeys(("activities", "collections", "drafts", "hashtag", "location", "profile", "stats",
                                "videos"), _CREATOR), "mix": _NICHE, "whoami": _PRIVATE},
    "reddit": {**dict.fromkeys(("frontpage", "home", "saved", "subscribed", "upvoted", "whoami"), _PRIVATE),
               **dict.fromkeys(("hot", "subreddit-info", "user", "user-comments"), _NICHE)},
    "weixin": {"download": _WRITES, "drafts": _CREATOR},
    "v2ex": {**dict.fromkeys(("me", "notifications", "whoami"), _PRIVATE),
             **dict.fromkeys(("latest", "member", "nodes"), _NICHE)},
    "hackernews": dict.fromkeys(("ask", "best", "jobs", "new", "show", "user"), _NICHE),
    "xueqiu": {**dict.fromkeys(("feed", "fund-holdings", "fund-snapshot", "groups", "watchlist", "whoami"),
                               _PRIVATE),
               **dict.fromkeys(("comments", "earnings-date", "hot", "kline", "stock"), _NICHE)},
}


def build_args(action: Action, target: str | None = None, *, limit: int | None = None, page: int = 1,
               include_replies: bool = False, now: datetime | None = None, **filters: str) -> list[str]:
    """Translate validated tool parameters to CLI arguments, or raise UnsupportedFilter."""
    extra: list[str] = []
    for name, value in filters.items():
        if value in ("", "any", None):
            continue
        if name == "time_range" and action.since_operator:
            if value not in SINCE_DAYS:
                raise UnsupportedFilter(name)
            since = (now or datetime.now(timezone.utc)) - timedelta(days=SINCE_DAYS[value])
            target = f"{target} since:{since:%Y-%m-%d}"
        elif name in action.options:
            extra += [action.options[name], value]
        elif value in action.choices.get(name, {}):
            extra += action.choices[name][value]
        else:
            raise UnsupportedFilter(name)
    if page != 1:
        if not action.paged:
            raise UnsupportedFilter("page")
        extra += ["--page", str(page)]
    args = [] if target is None else [target]
    if limit is not None and action.max_limit:
        args += ["--limit", str(min(limit, action.max_limit))]
    return [*args, *action.fixed, *action.replies[1 if include_replies else 0], *extra]


def used_options(action: Action) -> set[str]:
    """CLI option names this table passes for an action."""
    names = {arg[2:] for arg in (*action.fixed, *action.options.values(), *action.replies[0], *action.replies[1])
             if arg.startswith("--")}
    names |= {args[0][2:] for values in action.choices.values() for args in values.values()}
    if action.max_limit:
        names.add("limit")
    if action.paged:
        names.add("page")
    return names


def undecided(commands) -> list[str]:
    """Read actions of our sites that upstream has and this table neither exposes nor explains. Not exposed by default."""
    known = set(ALLOWED) | {(site, name) for site, names in LOCAL_ONLY.items() for name in names}
    sites = {site for site, _ in ALLOWED}
    keys = {tuple(c["command"].split(" ", 1)) for c in commands if c.get("access") == "read" and " " in c["command"]}
    return sorted("/".join(key) for key in keys - known if key[0] in sites)


def check_site(site: str, commands: list[dict]) -> tuple[list[str], list[str]]:
    """Compare one site's installed commands with this table: (what is broken, what upstream added)."""
    problems = []
    added = [f"{name}: new read action" for name in undecided({**c, "command": f"{site} {c['name']}"} for c in commands)]
    by_name = {c["name"]: c for c in commands}
    for name in sorted(name for s, name in ALLOWED if s == site):
        command = by_name.get(name)
        if command is None or command.get("access") != "read":
            problems.append(f"{site}/{name}: exposed action is missing or no longer read-only")
            continue
        options = {o["name"]: o for o in command.get("command_options", command.get("options", []))}
        variants = [a for group in GROUPS.values() for a in group.values() if a.key == (site, name)]
        used = set().union(*(used_options(a) for a in variants))
        known = used.union(*(a.unused for a in variants))
        problems += [f"{site}/{name}: option --{o} no longer exists" for o in sorted(used - set(options))]
        added += [f"{site}/{name}: new option --{o}" for o in sorted(set(options) - known)]
        for action in variants:
            for values in action.choices.values():
                for option, value in values.values():
                    allowed = options.get(option[2:], {}).get("choices")
                    if allowed and value not in allowed:
                        problems.append(f"{site}/{name}: {option} no longer accepts {value}")
    return problems, added


def check_installed() -> tuple[list[str], list[str]]:
    runner = Path(__file__).resolve().with_name("opencli-run.mjs")

    def check(site):
        run = subprocess.run(["node", str(runner), site, "--help", "-f", "json"],
                             capture_output=True, text=True, timeout=30)
        try:
            return check_site(site, json.loads(run.stdout)["commands"])
        except (ValueError, KeyError, TypeError):
            return [f"{site}: command registry unavailable"], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, sorted({site for site, _ in ALLOWED})))
    return [p for problems, _ in results for p in problems], [a for _, added in results for a in added]


def _self_check() -> None:
    for group in GROUPS.values():
        for action in group.values():
            re.compile(action.target)
            if action.name in LOCAL_ONLY.get(action.site, {}):
                raise ValueError(f"{action.key} is both exposed and local-only")
            unknown = (set(action.choices) | set(action.options)) - {*FILTERS, "lang"}
            if unknown:
                raise ValueError(f"{action.key} maps unknown filters {sorted(unknown)}")


_self_check()

if __name__ == "__main__":
    if sys.argv[1:] != ["--check"]:
        sys.exit("usage: platform_routes.py --check")
    broken, new = check_installed()
    print("\n".join([*broken, *(f"not exposed: {item}" for item in new)]) or "platform routes match the installed OpenCLI")
    sys.exit(1 if broken else 0)
