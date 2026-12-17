"""Fake services with the replies `compass citations similar` needs on top of
the ones in `fake_citation_services.py`.

`SimilarServices` is an injected opener. Besides everything `FakeServices`
answers, it serves:

- Semantic Scholar's recommendations (`/recommendations/v1/papers/forpaper/ID`
  and the POST form `/recommendations/v1/papers/`): an ordered
  `{"recommendedPapers": [...]}` list shaped like the service's documented
  reply, with metadata and order but no similarity strength field.
- OpenAlex's `related_works`: a list of work URLs added to every work object
  the fake returns.

`recommendations` and `related` map a work key to the ordered keys of the
works the service lists for it. `recommend_status` makes only the
recommendations path fail with that HTTP status, leaving the other Semantic
Scholar paths healthy. Every recommendations request's headers are kept in
`recommendation_headers`, lower-cased by name.
"""

import json
import urllib.parse

from fake_citation_services import (
    FakeResponse, FakeServices, make_http_error, s2_json)


class SimilarServices(FakeServices):
    def __init__(self, world, clock=None, recommendations=None, related=None,
                 recommend_status=None, **options):
        super().__init__(world, clock=clock, **options)
        self.recommendations = {
            key: list(value) for key, value in (recommendations or {}).items()}
        self.related = {
            key: list(value) for key, value in (related or {}).items()}
        self.recommend_status = recommend_status
        self.recommendation_headers = []
        self._by_openalex_id = {w["oa_id"]: w for w in world.works}

    def _s2(self, request, parsed):
        path = urllib.parse.unquote(parsed.path)
        if "/recommendations/" not in path:
            return super()._s2(request, parsed)
        self.recommendation_headers.append(
            {name.lower(): value for name, value in request.header_items()})
        if self.recommend_status:
            raise self._error(request, self.recommend_status)
        if request.data:
            body = json.loads(request.data.decode("utf-8"))
            text = " ".join(body.get("positivePaperIds", []))
        else:
            text = path
        found = self.world.find_all(text, "s2")
        if not found:
            raise make_http_error(request.full_url, 404)
        query = urllib.parse.parse_qs(parsed.query)
        limit = self._limit(query, ("limit",), default=100)
        listed = [self.world.by_key[key]
                  for key in self.recommendations.get(found[0]["key"], [])]
        listed = [w for w in listed if not w["no_s2"]][:limit]
        return FakeResponse(
            {"recommendedPapers": [s2_json(w) for w in listed]})

    def _openalex(self, request, parsed):
        response = super()._openalex(request, parsed)
        payload = json.loads(response.getvalue().decode("utf-8"))
        objects = payload["results"] if "results" in payload else [payload]
        for obj in objects:
            self._add_related(obj)
        return FakeResponse(payload)

    def _add_related(self, obj):
        work = self._by_openalex_id.get(obj["id"].rsplit("/", 1)[-1])
        keys = self.related.get(work["key"], []) if work else []
        obj["related_works"] = [
            f"https://openalex.org/{self.world.by_key[key]['oa_id']}"
            for key in keys]
