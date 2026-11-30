#!/usr/bin/env python3
"""End-to-end content check of POST /wrk2-api/post/compose.

Creates one text-only post with a unique text and checks that it is stored correctly:
  1. the author's user timeline contains it, with the same text, author, empty media/urls/mentions;
  2. the home timeline of a follower of the author contains the same post id and text;
  3. the home timeline of a user who does not follow the author does not contain it;
  4. the author's own home timeline does not contain it (DSB writes a post to the followers'
     home timelines and to the mentioned users', not to the author's).
HTTP 200 alone is not taken as success: every check looks at the returned content.

Runs inside the loadgen container (stdlib only); exit code 1 on any mismatch.
  docker compose run --rm -T loadgen python3 /loadgen/check_feeds.py [--author 17]
"""
import argparse
import json
import random
import sys
import time
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict

EDGES = "/dsb/datasets/social-graph/socfb-Reed98/socfb-Reed98.edges"


def http(url, data=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read().decode()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://nginx-thrift:8080")
    p.add_argument("--author", type=int, help="author id (default: random user with followers)")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--depth", type=int, default=20, help="timeline entries read")
    a = p.parse_args()
    rnd = random.Random(a.seed)

    followers = defaultdict(set)  # follows are loaded in both directions
    users = set()
    for line in open(EDGES):
        x, y = map(int, line.split()[:2])
        followers[x].add(y)
        followers[y].add(x)
        users.update((x, y))
    author = a.author if a.author is not None else rnd.choice(sorted(u for u in users if followers[u]))
    follower = rnd.choice(sorted(followers[author]))
    stranger = rnd.choice(sorted(users - followers[author] - {author}))

    marker = f"check-{uuid.uuid4().hex}"
    text = marker + "-" + "".join(rnd.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=200))
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"[{'ok' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))

    print(f"author {author} ({len(followers[author])} followers), follower {follower}, non-follower {stranger}")
    status, body = http(f"{a.url}/wrk2-api/post/compose",
                        {"username": f"username_{author}", "user_id": str(author), "text": text, "post_type": "0"})
    check("compose returns 200", status == 200, f"{status} {body.strip()[:80]}")
    time.sleep(0.2)

    def timeline(kind, user):
        q = urllib.parse.urlencode({"user_id": user, "start": 0, "stop": a.depth})
        st, b = http(f"{a.url}/wrk2-api/{kind}/read?{q}")
        return st, json.loads(b)

    st, ut = timeline("user-timeline", author)
    mine = [x for x in ut if x["text"] == text]
    check("post in the author's user timeline", st == 200 and len(mine) == 1, f"{len(ut)} posts read")
    if mine:
        post = mine[0]
        check("author fields", post["creator"]["user_id"] == str(author)
              and post["creator"]["username"] == f"username_{author}", json.dumps(post["creator"]))
        # lua-cjson encodes an empty Lua table as {} (it cannot tell an empty array from an empty object)
        check("no media / urls / mentions", all(post[k] in ([], {}) for k in ("media", "urls", "user_mentions")),
              json.dumps({k: post[k] for k in ("media", "urls", "user_mentions")}))
        check("post_type 0, id and timestamp present", post["post_type"] == 0 and post["post_id"] not in ("", "0")
              and int(post["timestamp"]) > 0, f"id {post['post_id']} ts {post['timestamp']}")
        check("newest in the author's timeline", ut[0]["post_id"] == post["post_id"])
        pid = post["post_id"]

        st, ht = timeline("home-timeline", follower)
        hit = [x for x in ht if x["post_id"] == pid]
        check("post in the follower's home timeline", st == 200 and len(hit) == 1 and hit[0]["text"] == text,
              f"{len(ht)} posts read")
        st, ht = timeline("home-timeline", stranger)
        check("not in a non-follower's home timeline", st == 200 and not any(x["post_id"] == pid for x in ht))
        st, ht = timeline("home-timeline", author)
        check("not in the author's own home timeline", st == 200 and not any(x["post_id"] == pid for x in ht))

    print("PASS" if all(results) else "FAIL")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
