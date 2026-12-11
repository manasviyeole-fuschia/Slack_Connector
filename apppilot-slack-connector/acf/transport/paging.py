"""Pagination styles. Pick the one your vendor uses; never hand-roll a loop.

  NextLink   Microsoft Graph (@odata.nextLink), many REST APIs ("next")
  LinkHeader Okta, GitHub-style RFC 8288 Link: <...>; rel="next"
  Cursor     Slack (response_metadata.next_cursor)
  Offset     ServiceNow (sysparm_offset/sysparm_limit), SCIM (startIndex/count, start=1)
  StartAt    Jira / Confluence (startAt/maxResults, isLast)

Every style stops at MAX_PAGES so a vendor bug can never loop forever, and says so
(ResultTruncated) instead of returning a silently partial list.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterator

from ..errors import ResultTruncated

if TYPE_CHECKING:  # pragma: no cover
    from .http import HttpClient

MAX_PAGES = 500


def _page_budget():
    """Yields MAX_PAGES times, then raises: a listing that needs more pages fails loudly."""
    yield from range(MAX_PAGES)
    raise ResultTruncated(f"listing exceeded {MAX_PAGES} pages; narrow the query or raise the cap")


def _dig(data: Any, path: str | None) -> Any:
    if path is None:
        return data
    if isinstance(data, dict) and path in data:      # keys like "@odata.nextLink" contain dots
        return data[path]
    for part in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(part)
    return data


class Pager:
    def pages(self, http: "HttpClient", path: str, params: dict[str, Any]) -> Iterator[list[Any]]:
        raise NotImplementedError  # pragma: no cover

    def items(self, http: "HttpClient", path: str, params: dict[str, Any] | None = None,
              limit: int | None = None) -> Iterator[Any]:
        count = 0
        for page in self.pages(http, path, dict(params or {})):
            for item in page:
                yield item
                count += 1
                if limit is not None and count >= limit:
                    return


class NextLink(Pager):
    def __init__(self, items: str = "value", next_field: str = "@odata.nextLink"):
        self.items_key, self.next_field = items, next_field

    def pages(self, http, path, params):
        url: str | None = path
        for _ in _page_budget():
            data = http.get_json(url, params=params)
            yield _dig(data, self.items_key) or []
            url = _dig(data, self.next_field)
            params = {}                      # the next link already carries the query
            if not url:
                return


class LinkHeader(Pager):
    def __init__(self, items: str | None = None):
        self.items_key = items

    def pages(self, http, path, params):
        url: str | None = path
        for _ in _page_budget():
            resp = http.request("GET", url, params=params)
            data = resp.json() if resp.content else []
            yield _dig(data, self.items_key) or []
            nxt = resp.links.get("next", {}).get("url")
            url, params = nxt, {}
            if not url:
                return


class Cursor(Pager):
    def __init__(self, items: str, cursor_path: str = "response_metadata.next_cursor",
                 param: str = "cursor"):
        self.items_key, self.cursor_path, self.param = items, cursor_path, param

    def pages(self, http, path, params):
        for _ in _page_budget():
            data = http.get_json(path, params=params)
            yield _dig(data, self.items_key) or []
            cursor = _dig(data, self.cursor_path)
            if not cursor:
                return
            params = {**params, self.param: cursor}


class Offset(Pager):
    def __init__(self, items: str | None, offset_param: str, limit_param: str,
                 page_size: int = 100, start: int = 0):
        self.items_key, self.offset_param, self.limit_param = items, offset_param, limit_param
        self.page_size, self.start = page_size, start

    def pages(self, http, path, params):
        offset = self.start
        for _ in _page_budget():
            data = http.get_json(path, params={**params, self.offset_param: offset,
                                               self.limit_param: self.page_size})
            page = _dig(data, self.items_key) or []
            yield page
            if len(page) < self.page_size:
                return
            offset += len(page)


class StartAt(Offset):
    """Jira/Confluence: like Offset, but also honours isLast when present."""

    def __init__(self, items: str | None = "values", page_size: int = 50,
                 last_field: str = "isLast"):
        super().__init__(items, "startAt", "maxResults", page_size, 0)
        self.last_field = last_field

    def pages(self, http, path, params):
        offset = 0
        for _ in _page_budget():
            data = http.get_json(path, params={**params, "startAt": offset,
                                               "maxResults": self.page_size})
            page = _dig(data, self.items_key) or [] if isinstance(data, dict) else (data or [])
            yield page
            is_last = data.get(self.last_field) if isinstance(data, dict) else None
            if is_last is True or not page or (is_last is None and len(page) < self.page_size):
                return
            offset += len(page)
