"""Web access: search the web and read pages as plain text (read-only requests; content is untrusted data).

Search uses Tavily (a search service built for AI agents) when the user has saved a Tavily key; otherwise a basic
built-in search whose results are checked for relevance, so unrelated pages are never passed on as answers."""
from __future__ import annotations

import html
import re
import urllib.parse
from html.parser import HTMLParser

import httpx
from pydantic import Field

from ..policy import PolicyError, Risk
from .base import Args, Registry, Tool

TAVILY = "https://api.tavily.com"
STOP = {"the", "and", "for", "with", "from", "that", "this", "what", "which", "when", "where", "how", "who", "are", "was", "were", "is",
        "of", "in", "on", "to", "a", "an", "today", "latest", "current", "now", "please", "find", "show", "tell", "me", "my", "about", "price"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
PRIVATE_HOST = re.compile(r"^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|\[?::1\]?|0\.0\.0\.0)", re.I)


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table"}

    def __init__(self):
        super().__init__()
        self.out, self.skip, self.title, self._in_title = [], 0, "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)


def html_to_text(src: str) -> tuple[str, str]:
    p = _Text()
    p.feed(src)
    t = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.out))
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    return p.title.strip(), t


def _check_url(url: str):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise PolicyError("Only http(s) URLs")
    if PRIVATE_HOST.match(u.hostname):
        raise PolicyError("Local/private network addresses are blocked for web tools")


class SearchArgs(Args):
    query: str = Field(min_length=2, max_length=300)
    max_results: int = Field(8, ge=1, le=20)
    deep: bool = Field(False, description="True for hard research questions: a deeper Tavily search (uses more of the monthly allowance)")


class FetchArgs(Args):
    url: str = Field(max_length=2000)
    max_chars: int = Field(12000, ge=500, le=40000)


def _enabled(ctx):
    if not ctx.app.settings.get("web_access", True):
        raise PolicyError("Web access is switched off in Settings")


def _bing_url(href: str) -> str:
    """Bing wraps results as /ck/a?...&u=a1<base64url>; unwrap to the real address."""
    import base64

    if "bing.com/ck/a" in href:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(html.unescape(href)).query)
        u = (q.get("u") or [""])[0]
        if u.startswith("a1"):
            try:
                return base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode()
            except Exception:
                pass
    return html.unescape(href)


def _strip(x: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", x or "")).strip()


async def _bing(c, q, n):
    r = await c.get("https://www.bing.com/search", params={"q": q, "setlang": "en", "count": max(10, n)})
    out = []
    for blk in re.findall(r'<li class="b_algo"(.*?)</li>', r.text, re.S):
        a = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S)
        if not a:
            continue
        sn = re.search(r'<p[^>]*>(.*?)</p>', blk, re.S)
        out.append({"title": _strip(a.group(2)), "url": _bing_url(a.group(1)), "snippet": _strip(sn.group(1))[:300] if sn else ""})
        if len(out) >= n:
            break
    return out


async def _ddg(c, q, n):
    r = await c.post("https://html.duckduckgo.com/html/", data={"q": q})
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', r.text, re.S):
        href = m.group(1)
        if "uddg=" in href:
            href = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg", [href])[0])
        out.append({"title": _strip(m.group(2)), "url": href, "snippet": ""})
        if len(out) >= n:
            break
    return out


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.+-]*", (text or "").lower()) if (len(w) >= 3 or w.isdigit()) and w not in STOP}


def relevant(query: str, results: list[dict]) -> list[dict]:
    """Keep only results that are about the question. Search engines sometimes answer automated searches with unrelated
    pages (a PDF converter for 'LME copper price'); passing those on would mislead the model."""
    want = words(query)
    if not want:
        return results
    need = max(1, -(-len(want) // 3))     # at least a third of the meaningful words, and never zero
    return [r for r in results if len(want & words(f"{r.get('title')} {r.get('snippet')} {r.get('url')}")) >= need]


async def _tavily_post(path: str, body: dict, key: str, timeout: float = 30) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(TAVILY + path, json=body, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    except httpx.HTTPError as e:
        raise PolicyError(f"Cannot reach Tavily ({type(e).__name__}).") from None
    if r.status_code in (401, 403):
        raise PolicyError("Tavily rejected the API key. Check it in Settings, Web search.")
    if r.status_code == 429:
        raise PolicyError("Tavily: too many searches at once (rate limit). Try again in a minute.")
    if r.status_code in (402, 432, 433):
        raise PolicyError("Tavily: this month's allowance is used up (see app.tavily.com).")
    if r.status_code >= 400:
        raise PolicyError(f"Tavily answered HTTP {r.status_code}.")
    try:
        return r.json()
    except ValueError:
        raise PolicyError("Tavily sent an unreadable reply.") from None


async def tavily_search(key: str, query: str, n: int = 8, deep: bool = False) -> tuple[list[dict], str]:
    d = await _tavily_post("/search", {"query": query, "max_results": n, "search_depth": "advanced" if deep else "basic",
                                       "include_answer": True}, key)
    res = [{"title": str(x.get("title") or "")[:200], "url": str(x.get("url") or ""), "snippet": str(x.get("content") or "")[:700]}
           for x in d.get("results") or [] if x.get("url")]
    return res, str(d.get("answer") or "")


async def tavily_extract(key: str, url: str) -> str:
    d = await _tavily_post("/extract", {"urls": [url]}, key, 45)
    for x in d.get("results") or []:
        if x.get("raw_content"):
            return str(x["raw_content"])
    return ""


async def builtin_search(query: str, n: int) -> list[dict]:
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, follow_redirects=True) as c:
        for engine in (_bing, _ddg):
            try:
                res = relevant(query, await engine(c, query, max(n, 10)))[:n]
            except httpx.HTTPError:
                res = []
            if res:
                return res
    return []


async def t_search(a: SearchArgs, ctx):
    _enabled(ctx)
    key = ctx.app.secrets.get("tavily")
    problem = ""
    if key:
        try:
            res, answer = await tavily_search(key, a.query, a.max_results, a.deep)
            if res:
                out = {"query": a.query, "source": "Tavily", "results": res,
                       "note": "Live results with page extracts; cite the URLs. Use web_fetch for the full page."}
                if answer:
                    out["answer"] = answer
                return out
            problem = "Tavily found nothing for this. "
        except PolicyError as e:
            problem = f"{e} "
    res = await builtin_search(a.query, a.max_results)
    if res:
        return {"query": a.query, "source": "built-in search" + (f" (Tavily unavailable: {problem.strip()})" if problem else ""),
                "results": res, "note": "Use web_fetch on a result URL to read the page."}
    raise PolicyError(problem + "Web search found no relevant results. Read a known website with web_fetch, or use ask_chatgpt "
                      "(it has live web search)." + ("" if key else " Tip: a free Tavily key in Settings, Web search, makes search reliable."))


async def t_fetch(a: FetchArgs, ctx):
    _enabled(ctx)
    _check_url(a.url)
    try:
        out = await _plain_fetch(a)
    except (PolicyError, httpx.HTTPError) as e:
        out, why = None, str(e) or type(e).__name__
    else:
        why = "the page had almost no readable text (it is probably built by scripts)"
        if len(out["text"].strip()) >= 300:
            return out
    key = ctx.app.secrets.get("tavily")
    if key:                     # blocked, empty or script-built page: let Tavily read it
        text = await tavily_extract(key, a.url)
        if text.strip():
            return {"url": a.url, "title": (out or {}).get("title") or a.url, "chars": len(text), "text": text[: a.max_chars], "source": "Tavily extract"}
    if out:
        return out
    raise PolicyError(f"Could not read the page: {why}")


async def _plain_fetch(a: FetchArgs) -> dict:
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": UA}, follow_redirects=True) as c:
        r = await c.get(a.url)
    _check_url(str(r.url))
    ct = r.headers.get("content-type", "")
    if r.status_code >= 400:
        raise PolicyError(f"HTTP {r.status_code}")
    if "pdf" in ct:
        import io

        from pypdf import PdfReader

        text = "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(r.content)).pages[:40])
        title = a.url
    elif "html" in ct or "<html" in r.text[:500].lower():
        title, text = html_to_text(r.text)
    else:
        title, text = a.url, r.text
    return {"url": str(r.url), "title": title[:200], "chars": len(text), "text": text[: a.max_chars]}


def register(reg: Registry) -> None:
    reg.register(Tool("web_search", "Search the live web (Tavily when a key is saved, else a basic search). Returns titles, URLs, page extracts and sometimes a short answer. Use for prices, news, company info, how-tos; cite the URLs.", SearchArgs, t_search, Risk.READ, 45, untrusted=True))
    reg.register(Tool("web_fetch", "Read a web page or online PDF as plain text (pages built by scripts are read through Tavily when a key is saved).", FetchArgs, t_fetch, Risk.READ, 60, untrusted=True))
