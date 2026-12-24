"""The comparison that the cases of both review services rest on, and the two
copies it compares: a difference it does not see, or a side that is the other
one, makes every one of them green.
"""

import json
import re
from types import SimpleNamespace

import pytest

from tests.servicepair import Accepted, Answer, compare, open_side, rust_service  # noqa: F401  (fixtures)
from tests.servicevaults import Reviews

PAGE = Answer(200, {"etag": '"1"', "server": "CompassReview", "date": "now"}, b"<p>one</p>")
BLANK = Accepted("each service stamps its own time", lambda value: re.sub(rb"at \d+", b"at", value)
                 if isinstance(value, bytes) else value)

# name: (what Python gives, what Rust gives, accepted, the place the failure names or None)
CASES = {
    "equal": (PAGE, PAGE, [], None),
    "a transport header": (PAGE, PAGE._replace(headers={"etag": '"1"', "connection": "keep-alive"}), [], None),
    "a status": (PAGE, PAGE._replace(status=404), [], "it.status"),
    "a header Rust lacks": (PAGE, PAGE._replace(headers={}), [], "only Python has it"),
    "a header Rust adds": (PAGE, PAGE._replace(headers={**PAGE.headers, "x": "1"}), [], "only Rust has it"),
    "a header's value": (PAGE, PAGE._replace(headers={"etag": '"2"'}), [], "it.headers['etag']"),
    "one byte": (PAGE, PAGE._replace(body=b"<p>onE</p>"), [], "differs from 5 on"),
    "a body cut short": (PAGE, PAGE._replace(body=b"<p>one"), [], "differs from 6 on"),
    "an answer inside a dict": ({"a": [PAGE]}, {"a": [PAGE._replace(status=500)]}, [], "it['a'][0].status"),
    "a list that is longer": ([PAGE], [PAGE, PAGE], [], "Python has 1, Rust 2"),
    "a file one side lacks": ({"x.seen": b""}, {}, [], "it['x.seen']"),
    "a number for a truth": ({"n": 1}, {"n": True}, [], "it['n']"),
    "an accepted time": ({"f": b"at 1 x"}, {"f": b"at 2 x"}, [BLANK], None),
    "another change beside an accepted time": ({"f": b"at 1 x"}, {"f": b"at 2 y"}, [BLANK], "differs from 3 on"),
}


@pytest.mark.parametrize("name", CASES)
def test_a_comparison_fails_at_each_difference_that_is_not_accepted(name):
    """Adversarial where: a value inside a container is not looked at, a header or
    a file that one side lacks is skipped, a shorter body equals its start, or an
    accepted difference hides the one beside it."""
    python, rust, accepted, place = CASES[name]
    twin = SimpleNamespace(gives=python, twin=None)
    side = SimpleNamespace(gives=rust, twin=twin)
    if place is None:
        assert compare(side, lambda one: one.gives, accepted) is rust
        return
    with pytest.raises(AssertionError) as failure:
        compare(side, lambda one: one.gives, accepted)
    assert place in str(failure.value)


@pytest.mark.parametrize("own_process", [False, True])
def test_each_side_serves_a_copy_of_its_own_with_one_secret(open_side, tmp_path, own_process):  # noqa: F811
    """Adversarial where: a second project is answered by the service of the first,
    both sides are one service or one folder, the secrets differ, or a file
    written on both sides has two times of change."""
    opened = []
    for name in ("one", "two"):
        reviews = Reviews(tmp_path / name)
        reviews.request(1, [reviews.page("a.html")])
        opened.append(open_side(tmp_path / name, own_process))

    def case(side):
        said = side.ask("GET", "/ping?nonce=" + "a" * 32)
        path = side.put("beside.png", b"x")
        return said.status, json.loads(said.body)["proof"], path.stat().st_mtime_ns, side.review_files()

    proofs = {compare(side, case)[1] for side in opened}
    assert len(proofs) == 2
    for side in opened:
        assert not (tmp_path / side.folder.name / "beside.png").exists(), "the folder that was built is served"
        if side.twin is not None:
            assert side.pid != side.twin.pid and side.port != side.twin.port and side.folder != side.twin.folder
