"""Cold path (5.3): raw events (duplicates included) as dt=/hr= gzip JSON lines."""
import glob
import gzip
import json
import os
from collections import defaultdict
from datetime import datetime, timezone

from .privacy import pseudonymize
from .schema import parse_ts


class ColdWriter:
    def __init__(self, root, salt=None):
        self.root, self.buf, self.rows, self.parts, self.salt = root, defaultdict(list), 0, 0, salt

    def write(self, e):
        if self.salt:
            e = dict(e, user_id=pseudonymize(e["user_id"], self.salt))
        d = datetime.fromtimestamp(parse_ts(e["ts"]), timezone.utc)
        self.buf[(d.strftime("%Y-%m-%d"), d.strftime("%H"))].append(e)
        self.rows += 1

    def flush(self):
        for (dt, hr), rows in self.buf.items():
            folder = os.path.join(self.root, f"dt={dt}", f"hr={hr}")
            os.makedirs(folder, exist_ok=True)
            self.parts += 1
            with gzip.open(os.path.join(folder, f"part-{self.parts:05d}.jsonl.gz"), "wt") as f:
                f.writelines(json.dumps(r) + "\n" for r in rows)
        self.buf.clear()


def read_all(root):
    for path in sorted(glob.glob(os.path.join(root, "dt=*", "hr=*", "*.jsonl.gz"))):
        with gzip.open(path, "rt") as f:
            for line in f:
                yield json.loads(line)


def load_unique(root):
    seen, out = set(), []
    for e in read_all(root):          # same as drop_duplicates on event_id
        if e["event_id"] not in seen:
            seen.add(e["event_id"])
            out.append(e)
    return out
