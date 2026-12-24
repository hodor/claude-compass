"""What the review service knows of every review of one project without reading
it again: which reviews wait on the human, which are not over, and the files
each one holds.

The index is built by one listing of the review folder and kept by the names of
the files that change. A `lazy` index lists the names at once and reads the
requests as `step` is called, newest first; until every one is read it judges no
answered review and no page to read, offers no change of the waiting list and leaves `reviewlib` to
search the folder itself. `reading(<id>)` makes `reviewlib`'s directory searches
answer from it, so reading one review costs the same beside a thousand others.
"""

import collections
import contextlib
import itertools
import os
import threading
import time

import reviewlib

REQUEST = ".request.json"
# The changes of the waiting list kept for a page that asks what changed since it was drawn.
HISTORY = 4096
# A folder changed twice within one tick of the file system's clock keeps the time of the first
# change, so a listing stands for that time only once the time is this old.
SETTLED_NS = 100_000_000
# The `synced` of a folder that has to be listed again, and the time of a page or a notes file that
# has to be read again; no time of a file and no missing file equals it.
UNSETTLED = object()


def review_of(name):
    """The review id a file of the review folder belongs to, or None for a
    lock, a half-written file and the service's own files."""
    if name.endswith((".tmp", ".lock")) or "." not in name:
        return None
    rid = name.split(".", 1)[0]
    return None if rid in ("", "serve") else rid


class ReviewIndex:
    def __init__(self, vault, lazy=False):
        self.vault = vault
        self.directory = reviewlib.review_dir(vault)
        self.lock = threading.RLock()
        self.names = {}
        self.requests = {}
        self.documents = {}
        self.open = set()
        self.ends = {}
        # `{review id: {page path: modification time}}` of the answered reviews, whose open
        # questions come from their pages, and of the files held when they were judged.
        self.pages = {}
        self.waiting = {}
        # Counting from the clock, a version a page holds from before a restart is never a current one.
        self.version = time.time_ns() // 1_000_000
        # The reviews judged since `take` was last asked.
        self.pending = set()
        self.history = collections.deque(maxlen=HISTORY)
        self.synced = None
        self._listed = None
        # The ids whose request is still to be read, the newest last, and the answered reviews and
        # pages to read that wait for all of them to be read before they are judged.
        self.unread = []
        self.unjudged = set()
        self.ready = not lazy
        if lazy:
            stamp = self._stamp()
            self.names = self._scan()
            self.synced = self._settle_stamp(stamp)
            self.unread = sorted(rid for rid, names in self.names.items() if rid + REQUEST in names)
        else:
            self.sync()

    # ----- keeping up with the folder

    def _stamp(self, path=None):
        try:
            return os.stat(path or self.directory).st_mtime_ns
        except OSError:
            return None

    def _settle_stamp(self, stamp):
        """`stamp` of the folder when a listing made now holds every change
        that leaves the folder at that time, else `UNSETTLED`."""
        return UNSETTLED if stamp is not None and time.time_ns() - stamp < SETTLED_NS else stamp

    def sync(self):
        """List the folder when it gained, lost or renamed a file the index
        has not heard of; the ids of the reviews that changed."""
        with self.lock:
            changed = {rid for rid, read in self.pages.items()
                       if any(self._stamp(path) != at for path, at in read.items())}
            stamp = self._stamp()
            if stamp != self.synced:
                found = self._scan()
                changed |= {rid for rid in found.keys() | self.names.keys()
                            if found.get(rid) != self.names.get(rid)}
                self.names = found
                self.synced = self._settle_stamp(stamp)
            return self.refresh(changed) if changed else set()

    def _scan(self):
        """`{review id: names}` of the files of the folder."""
        found = {}
        try:
            with os.scandir(self.directory) as entries:
                for entry in entries:
                    rid = review_of(entry.name)
                    if rid is not None:
                        found.setdefault(rid, set()).add(entry.name)
        except OSError:
            pass
        return found

    def step(self, seconds):
        """Read and judge what a lazy index still has to, for about `seconds`;
        True once nothing is left."""
        with self.lock:
            until = time.monotonic() + seconds
            while not self.ready:
                if self.unread:
                    rid = self.unread.pop()
                    if rid not in self.requests and rid in self.names:
                        self.refresh([rid])
                elif self.unjudged:
                    self._judge(self.unjudged.pop())
                else:
                    self.ready = True
                    # A page drawn while the list was partial is given the whole one again.
                    self.history.clear()
                    self.version += 1
                if time.monotonic() >= until:
                    break
            return self.ready

    def finish(self):
        """Read everything a lazy index still has to."""
        while not self.step(1.0):
            pass

    def update(self, names):
        """Take in the files `names` that changed; the ids of the reviews whose
        state may differ. The notices naming them may leave out a later file of
        the folder, so the next `sync` still lists it."""
        with self.lock:
            changed = set()
            for name in names:
                rid = review_of(name)
                if rid is None:
                    continue
                held = self.names.setdefault(rid, set())
                if os.path.exists(os.path.join(self.directory, name)):
                    held.add(name)
                else:
                    held.discard(name)
                    if not held:
                        del self.names[rid]
                changed.add(rid)
            return self.refresh(changed)

    def refresh(self, changed):
        """Judge the reviews `changed` again, and those that share a document
        with one whose request is new or gone; the ids judged."""
        with self.lock:
            judged = set(changed)
            for rid in changed:
                name = rid + REQUEST
                request = None
                if name in self.names.get(rid, ()):
                    try:
                        request = reviewlib.read_released_json(self.directory / name)
                    except PermissionError:
                        # A file that stays held is not taken in, so the next `sync` reads it.
                        self.names[rid].discard(name)
                        self.synced = UNSETTLED
                        continue
                former = self.requests.get(rid)
                if request == former:
                    continue
                for document in self._documents_of(former):
                    holders = self.documents.get(document, set())
                    holders.discard(rid)
                    judged |= holders
                    if not holders:
                        self.documents.pop(document, None)
                if request is None:
                    self.requests.pop(rid, None)
                    continue
                self.requests[rid] = request
                for document in self._documents_of(request):
                    holders = self.documents.setdefault(document, set())
                    judged |= holders
                    holders.add(rid)
            for rid in sorted(judged):
                self._judge(rid)
            self.pending |= judged
            return judged

    def take(self):
        """The ids of the reviews judged since the last call."""
        with self.lock:
            judged, self.pending = self.pending, set()
            return judged

    def _documents_of(self, request):
        """The documents of `request` as `reviewlib` compares them: by resolved
        path, whatever surface named them."""
        if request is None:
            return ()
        return [os.path.normcase(str(path)) for path in reviewlib._placed(request, self.vault)]

    def _judge(self, rid):
        request = self.requests.get(rid)
        names = self.names.get(rid, ())
        waiting, unended, ends, pages = None, False, None, {}
        if request is not None and f"{rid}.closed" not in names:
            path = self.directory / (rid + REQUEST)
            if reviewlib.is_read_only(request) or any(
                    name.startswith((f"{rid}.verdict.", f"{rid}.revision.")) and name.endswith(".json")
                    for name in names):
                if self.unread:
                    self.unjudged.add(rid)
                    return
                with self.reading(rid):
                    state = reviewlib.review_state(path, request, only=("lifecycle",), exact=False)
                    lifecycle = state["parts"]["lifecycle"]
                    unended = lifecycle not in reviewlib.ENDED_LIFECYCLES
                    if (unended and reviewlib.is_revisable(request) and reviewlib.is_answered(path, request)
                            and not reviewlib.holds_untaken(path, request)):
                        newest = reviewlib._window_start(path, request)
                        ends = None if newest is None else newest + reviewlib.REVISE_SECONDS
            else:
                unended, lifecycle = True, "open"
            if lifecycle == "all_answered":
                located = reviewlib.locate(self.vault, request)
                pages = {page: self._stamp(page) for rel, page in (located[1] if located else ())
                         if rel.lower().endswith(".html")}
            held = []
            with self.reading(rid):
                if reviewlib.waits_on_human(path, request, lifecycle, held):
                    waiting = self._waiting_entry(rid, request)
            if held:
                # The review stays as it was, and the next `sync` reads these files.
                waiting = self.waiting.get(rid)
                pages.update(dict.fromkeys(held, UNSETTLED))
        if unended:
            self.open.add(rid)
        else:
            self.open.discard(rid)
        if pages:
            self.pages[rid] = pages
        else:
            self.pages.pop(rid, None)
        if ends is None:
            self.ends.pop(rid, None)
        else:
            self.ends[rid] = ends
        if waiting != self.waiting.get(rid):
            if waiting is None:
                del self.waiting[rid]
            else:
                self.waiting[rid] = waiting
            self.version += 1
            self.history.append((self.version, rid))
            self._listed = None

    def _waiting_entry(self, rid, request):
        if request.get("id") != rid:
            return None
        title = request.get("title")
        if not isinstance(title, str) or not title.strip():
            files = reviewlib.request_files(request)
            title = os.path.basename(files[0]) if files else rid
        try:
            sent = os.stat(self.directory / (rid + REQUEST)).st_mtime_ns
        except OSError:
            return None
        return sent, " ".join(title.split())

    # ----- reading

    def read_waiting_page(self, except_id, offset, limit):
        """`([(id, title)], total)`: `limit` of the reviews other than
        `except_id` that wait on the human, newest first, from place `offset`,
        and how many there are."""
        with self.lock:
            if self._listed is None:
                self._listed = [(rid, entry[1]) for rid, entry in
                                sorted(self.waiting.items(), key=lambda item: (item[1][0], item[0]), reverse=True)]
            others = (pair for pair in self._listed if pair[0] != except_id)
            found = list(itertools.islice(others, offset, offset + limit))
            return found, len(self.waiting) - (except_id in self.waiting)

    def waiting_since(self, version):
        """`(added [(id, title)], removed [id])` between `version` of the
        waiting list and now, or None when the history does not reach back."""
        with self.lock:
            if not self.ready:
                return [], []
            oldest = self.history[0][0] if self.history else self.version + 1
            if version > self.version or version < oldest - 1:
                return None
            changed = []
            for at, rid in reversed(self.history):
                if at <= version:
                    break
                changed.append(rid)
            changed = list(dict.fromkeys(changed))
            added = sorted((rid for rid in changed if rid in self.waiting),
                           key=lambda rid: (self.waiting[rid][0], rid), reverse=True)
            return ([(rid, self.waiting[rid][1]) for rid in added],
                    [rid for rid in changed if rid not in self.waiting])

    def names_of(self, rid, prefix, suffix):
        """The names of the review folder that `reviewlib` asks for while it
        reads review `rid`."""
        if not prefix:
            request = self.requests.get(rid)
            sharing = {other for document in self._documents_of(request)
                       for other in self.documents.get(document, ())}
            return [other + suffix for other in sharing]
        owner = prefix.split(".", 1)[0]
        return [name for name in self.names.get(owner, ()) if name.startswith(prefix) and name.endswith(suffix)]

    @contextlib.contextmanager
    def reading(self, rid):
        """Answer the directory searches of `reviewlib` on this thread from the
        index while review `rid` is read."""
        with self.lock:
            if self.unread:
                yield
                return
        with self.lock, reviewlib.listed_by(self.directory, lambda prefix, suffix: self.names_of(rid, prefix, suffix)):
            yield
