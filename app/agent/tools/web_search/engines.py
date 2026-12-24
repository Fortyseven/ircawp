"""
Search engines, tried in order until one gives results.

DuckDuckGo, Bing and Mojeek need no key; their result pages are parsed as HTML.
They rate-limit and change their markup now and then, hence the fallbacks. In
December 2026 DuckDuckGo refused every request from Python, leaving mostly Bing.
Ported from the pi-n47-search extension.
"""

import base64
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
import urllib3
from bs4 import BeautifulSoup

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_2) AppleWebKit/537.36"
TIMEOUT = (5, 10)

_CHALLENGE = re.compile(
    r"anomaly|captcha|challenge|robot|unusual traffic|blocked|rate limit", re.IGNORECASE
)


class SearchError(Exception):
    """An engine couldn't be searched."""


@dataclass
class Result:
    title: str
    url: str
    snippet: str = ""
    date: str = ""


def _text(node) -> str:
    return " ".join(node.get_text().split()) if node else ""


def _query_param(url: str, name: str) -> str:
    return parse_qs(urlsplit(url).query).get(name, [""])[0]


def _parse(html: str, block: str, link: str, snippet: str) -> list[Result]:
    results = []
    for item in BeautifulSoup(html, "html.parser").select(block):
        anchor = item.select_one(link)
        if anchor and anchor.get("href"):
            results.append(
                Result(_text(anchor), anchor["href"], _text(item.select_one(snippet)))
            )
    return results


def parse_duckduckgo(html: str) -> list[Result]:
    results = _parse(
        html, "div.result:not(.result--ad)", "a.result__a", ".result__snippet"
    )
    for result in results:
        # Links are redirects: //duckduckgo.com/l/?uddg=<real URL>
        url = urljoin("https://duckduckgo.com", result.url)
        result.url = _query_param(url, "uddg") or url
    return results


def _decode_bing_url(url: str) -> str:
    """Links are redirects: bing.com/ck/a?u=a1<real URL in base64url>"""
    encoded = _query_param(url, "u")
    if "bing.com/ck/a" not in url or not encoded.startswith("a1"):
        return url
    encoded = encoded[2:]
    try:
        real = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
    except ValueError:
        return url
    return real if real.startswith("http") else url


def parse_bing(html: str) -> list[Result]:
    results = _parse(html, "li.b_algo", "h2 a", ".b_caption p")
    for result in results:
        result.url = _decode_bing_url(result.url)
    return results


def parse_mojeek(html: str) -> list[Result]:
    return _parse(html, 'li[class^="r"]', "h2 a", "p.s")


def _looks_related(query: str, results: list[Result]) -> bool:
    """
    Whether results mention more than half of the query's words.

    Bing answers some automated searches with a normal page of unrelated results,
    which the model would otherwise take at face value.
    """
    # Word beginnings, so "buildings" matches "building"
    words = {word[:5] for word in re.findall(r"\w{4,}", query.lower())}
    text = " ".join(f"{r.title} {r.url} {r.snippet}" for r in results).lower()
    return 2 * sum(word in text for word in words) > len(words) or not words


def _scraper(url: str, parse: Callable[[str], list[Result]]):
    def search(query: str) -> list[Result]:
        response = requests.get(
            url,
            params={"q": query},
            headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
            timeout=TIMEOUT,
        )
        if response.status_code == 202:  # DuckDuckGo's challenge page
            raise SearchError("rate limited")
        response.raise_for_status()
        results = parse(response.text)
        if not results and _CHALLENGE.search(response.text):
            raise SearchError("possibly rate limited")
        if results and not _looks_related(query, results):
            raise SearchError("unrelated results")
        return results

    return search


KEYLESS_ENGINES = {
    "duckduckgo": _scraper("https://html.duckduckgo.com/html/", parse_duckduckgo),
    "bing": _scraper("https://www.bing.com/search", parse_bing),
    "mojeek": _scraper("https://www.mojeek.com/search", parse_mojeek),
}


def search_searxng(base_url: str, query: str) -> list[Result]:
    """Search a SearXNG server, which must have the json format enabled."""
    # The server is the operator's own, so self-signed certificates are expected
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    response = requests.get(
        f"{base_url.rstrip('/')}/search",
        params={"q": query, "format": "json"},
        timeout=(5, 20),
        verify=False,
    )
    if response.status_code == 403:
        raise SearchError("JSON results aren't enabled in the server's settings")
    response.raise_for_status()
    return [
        Result(
            title=item.get("title") or "",
            url=item.get("url") or "",
            snippet=" ".join((item.get("content") or "").split()),
            date=(item.get("publishedDate") or "")[:10],
        )
        for item in response.json().get("results") or []
    ]


def search(query: str, searxng_url: str = "") -> tuple[str, list[Result], list[str]]:
    """
    Search with the first engine that gives results.

    Returns:
        (engine used, its results, why each earlier engine was passed over)

    Raises:
        SearchError: if every engine failed. Engines that worked but found
            nothing give an empty list instead.
    """
    engines = dict(KEYLESS_ENGINES)
    if searxng_url:
        engines = {"searxng": lambda q: search_searxng(searxng_url, q), **engines}

    problems = []
    found_nothing = ""
    for name, engine in engines.items():
        try:
            results = engine(query)
        except SearchError as e:
            problems.append(f"{name}: {e}")
        except requests.exceptions.HTTPError as e:
            problems.append(f"{name}: HTTP {e.response.status_code}")
        except (requests.exceptions.RequestException, ValueError) as e:
            problems.append(f"{name}: {type(e).__name__}")
        else:
            if results:
                return name, results, problems
            found_nothing = name
            problems.append(f"{name}: no results")
    if not found_nothing:
        raise SearchError("; ".join(problems))
    return found_nothing, [], problems
