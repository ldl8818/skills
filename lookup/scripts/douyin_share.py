"""Pure Douyin input parsing. No web requests, browser state or public logging."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

HOSTS = frozenset(("douyin.com", "www.douyin.com", "m.douyin.com",
                   "iesdouyin.com", "www.iesdouyin.com", "m.iesdouyin.com",
                   "v.douyin.com"))
ITEM = re.compile(r"[0-9]{16,20}")
PATH = re.compile(r"/(?:share/)?(video|note|article|slides)/([0-9]{16,20})/?")
SHARE_URL = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.I)
TITLE = re.compile(r"【([^【】\r\n]{1,120})】")
# Delimiters on either side can differ (including modifier/accented letters like ˇ, ǚ, Š, ︽).
# Exclude CJK ideographs/punctuation and ordinary ASCII punctuation so normal prose isn't misread as a code.
_DELIM = r"(?:[^\w\s\-/.,:;!?()\[\]{}\"'\\<>]|[^\x00-\x7F\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF\u3000-\u303F\uFF00-\uFFEF])"
TOKEN = re.compile(rf"({_DELIM})\1([A-Za-z0-9_-]{{8,64}})({_DELIM})\3")
CODE_TEXT = re.compile(r"(?:复.{0,4}制|长按).{0,16}打开(?:抖音|Dou音).{0,16}(?:阅读文章|查看文章|看视频|查看作品|搜索)", re.I)
_DOUYIN_BRAND = re.compile(r"(?:抖音|Dou音)", re.I)
_COPY_WORD = re.compile(r"复.{0,4}制")


@dataclass(frozen=True)
class Share:
    kind: str
    target: str = field(repr=False, default="")
    title: str = ""
    code: str = field(repr=False, default="")
    article: bool = False
    canonical: str = field(repr=False, default="")


def norm(title: str) -> str:
    return "".join(unicodedata.normalize("NFKC", title).casefold().split())


def link(value: str) -> Share:
    if (not value or len(value) > 2048 or "\\" in value
            or any(ord(c) < 33 or ord(c) == 127 for c in value)):
        raise ValueError("INVALID_DOUYIN_URL")
    try:
        p = urlsplit(value)
        port = p.port
    except ValueError:
        raise ValueError("INVALID_DOUYIN_URL") from None
    host = (p.hostname or "").lower()
    if (p.scheme != "https" or p.username is not None or p.password is not None
            or port not in (None, 443) or host not in HOSTS):
        raise ValueError("INVALID_DOUYIN_URL")
    if host == "v.douyin.com":
        if not re.fullmatch(r"/[A-Za-z0-9_-]{3,100}/?", p.path):
            raise ValueError("INVALID_DOUYIN_URL")
        # No tracking/query values are needed to resolve the short slug.
        return Share("short", "https://v.douyin.com" + p.path)
    params = parse_qs(p.query, max_num_fields=64, keep_blank_values=True)
    modal = params.get("modal_id", [])
    path = PATH.fullmatch(p.path)
    if modal and (len(modal) != 1 or not ITEM.fullmatch(modal[0])
                  or (path and modal[0] != path[2])):
        raise ValueError("INVALID_DOUYIN_URL")
    if path:
        return Share("link", path[2], article=path[1] == "article",
                     canonical="https://" + host + p.path)
    if modal and (p.path in ("", "/", "/jingxuan", "/discover") or p.path.startswith(("/user/", "/search/"))):
        return Share("link", modal[0], canonical="https://www.douyin.com/?modal_id=" + modal[0])
    raise ValueError("INVALID_DOUYIN_URL")


def parse(value: str) -> Share | None:
    """None leaves all unrelated URLs with the existing router."""
    if not isinstance(value, str) or len(value) > 4096:
        return None
    text = value.strip()
    if text.lower().startswith(("https://", "http://")) and not any(c.isspace() for c in text):
        try:
            host = (urlsplit(text).hostname or "").lower()
        except ValueError:
            return None
        if host not in HOSTS:
            return None
        return link(text)
    tokens = list(TOKEN.finditer(SHARE_URL.sub("", TITLE.sub("", text))))
    if not (CODE_TEXT.search(text) or (_DOUYIN_BRAND.search(text) and _COPY_WORD.search(text))
            or TOKEN.fullmatch(text)):
        return None
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
        raise ValueError("INVALID_DOUYIN_SHARE")
    urls = SHARE_URL.findall(text)
    titles = TITLE.findall(text)
    if len(tokens) > 1 or len(urls) > 1 or len(titles) > 1:
        raise ValueError("AMBIGUOUS_DOUYIN_SHARE")
    article = "阅读文章" in text or "查看文章" in text
    title = " ".join(titles[0].split()) if titles else ""
    code = tokens[0][2] if tokens else ""
    if urls:
        dest = link(urls[0].rstrip(".,;!?)）"))
        is_article = article or dest.article
        return Share(dest.kind, dest.target, title if is_article else "", code, is_article, dest.canonical)
    if not code:
        raise ValueError("INVALID_DOUYIN_SHARE")
    return Share("code", title=title, code=code, article=article)


def matches(title: str, rows: list) -> list[dict]:
    """Keyword matches are suggestions, not proof that a share code resolves to an ID."""
    found = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        ident, desc = row.get("aweme_id"), row.get("desc")
        if not isinstance(ident, str) or not ITEM.fullmatch(ident) or not isinstance(desc, str):
            continue
        if norm(title) and norm(title) in norm(desc):
            found[ident] = {"aweme_id": ident, "desc": desc[:420],
                            "url": "https://www.douyin.com/video/" + ident}
    return list(found.values())[:10]


def provider_item(data: dict) -> str:
    """Project only the work identifier. Never confuse user/article IDs with work IDs."""
    if not isinstance(data, dict) or data.get("code") != 200 or not isinstance(data.get("data"), dict):
        raise ValueError("SHARE_PROVIDER_ERROR")
    ids = set()
    pending = [data["data"]]
    for _ in range(5):
        more = []
        for obj in pending:
            for key, value in obj.items():
                if key in ("aweme_id", "item_id", "share_item_id"):
                    if ITEM.fullmatch(str(value)):
                        ids.add(str(value))
                elif key in ("share_info", "share_data", "command_info", "extra", "data", "object_info"):
                    if isinstance(value, dict):
                        more.append(value)
                elif key in ("url", "share_url", "schema", "schema_url") and isinstance(value, str):
                    scheme = re.fullmatch(r"snssdk1128://(?:aweme/detail|detail)/([0-9]{16,20})/?(?:\?.*)?", value)
                    if scheme:
                        ids.add(scheme[1])
                    else:
                        try:
                            dest = link(value)
                        except ValueError:
                            continue
                        if dest.kind == "link":
                            ids.add(dest.target)
        pending = more
    if len(ids) != 1:
        raise ValueError("SHARE_ID_CONFLICT" if ids else "SHARE_ID_UNAVAILABLE")
    return ids.pop()
