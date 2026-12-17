"""Lookup services whose arXiv replies carry an `<updated>` date.

`LookupServices` serves each arXiv entry with only a `<published>` date. The
real Atom entry also holds `<updated>`, the date of the latest version of the
work, so a preprint posted in one year and revised in a later one lists both
years. `VersionedServices` takes `updated`, a mapping from an arXiv id to the
ISO date its entry carries, and adds that element to the entry of each such id
in the replies to an id retrieval.
"""

import re

from fake_lookup_services import LookupServices, Reply


class VersionedServices(LookupServices):
    def __init__(self, *args, updated=None, **options):
        super().__init__(*args, **options)
        self.updated = dict(updated or {})

    def __call__(self, request, *args, **kwargs):
        reply = super().__call__(request, *args, **kwargs)
        if not self.calls[-1]["service"] == "arxiv" or (
                "id_list" not in self.calls[-1]["query"]):
            return reply
        body = reply.getvalue().decode("utf-8")
        for ident, date in self.updated.items():
            body = re.sub(
                rf"(<id>http://arxiv\.org/abs/{re.escape(ident)}v\d+</id>"
                r"<published>[^<]*</published>)",
                lambda found: f"{found.group(1)}<updated>{date}</updated>",
                body)
        return Reply(body, "application/atom+xml")
