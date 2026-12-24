"""The comparison that the cases of both review services rest on: a difference it
does not see makes every one of them green.
"""

import re
from types import SimpleNamespace

import pytest

from tests.servicepair import Accepted, Answer, compare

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
