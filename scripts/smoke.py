"""Checks the running system from the outside, as two people would use it: python3 scripts/smoke.py"""

import json
import os
import time
import urllib.error
import urllib.request

BASE = os.environ.get("BASE_URL", "http://localhost:4300")


def person(name):
    reply = urllib.request.urlopen(request("/api/sign-in", {"person": name}))
    cookie = reply.headers["Set-Cookie"].split(";")[0]

    def call(path, body=None):
        r = request(path, body)
        r.add_header("Cookie", cookie)
        with urllib.request.urlopen(r, timeout=10) as answer:
            return json.load(answer)

    return call


def request(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    return urllib.request.Request(BASE + path, data, {"Content-Type": "application/json"})


def wait(call, case, *statuses, seconds=120):
    end = time.time() + seconds
    while time.time() < end:
        found = call(f"/api/cases/{case}")
        if found["status"] in statuses:
            return found
        time.sleep(0.5)
    raise SystemExit(f"Case {case} is still {found['status']}, and should be {' or '.join(statuses)}")


priya, tom = person("priya"), person("tom")

heat = priya("/api/cases", {"title": "Smoke test: bad heat", "notice": "Brandt Titanium: lot L-4471 failed its test."})["id"]
found = wait(priya, heat, "approval")
try:
    priya(f"/api/cases/{heat}/reply", {"pause": found["pause_id"], "verdict": "approve"})
    raise SystemExit("A planner could approve a proposal")
except urllib.error.HTTPError as e:
    assert e.code == 403
tom(f"/api/cases/{heat}/reply", {"pause": found["pause_id"], "verdict": "reject", "text": "Only a test"})
wait(tom, heat, "rejected")
print("A proposal was made, refused to the wrong person, and rejected by the right one")

lost = priya("/api/cases", {"title": "Smoke test: which lot?", "notice": "Tamar Metals: lot L-4999 is bad."})["id"]
found = wait(priya, lost, "question")
priya(f"/api/cases/{lost}/reply", {"pause": found["pause_id"], "text": "They mean PO-311, new day 2027-02-15"})
found = wait(priya, lost, "approval")
tom(f"/api/cases/{lost}/reply", {"pause": found["pause_id"], "verdict": "approve"})
wait(tom, lost, "done")
print("A question was asked and answered, and the case was finished")

late = priya("/api/cases", {"title": "Smoke test: partner", "notice": "Pell Sealing: PO-310 will arrive on 2027-03-01."})["id"]
kinds = {a["kind"] for a in wait(priya, late, "approval")["pause"]["proposal"]["actions"]}
assert "buy" in kinds, "the partner's quote is missing"
tom(f"/api/cases/{late}/reply", {"pause": tom(f"/api/cases/{late}")["pause_id"], "verdict": "reject"})
print("The partner's agent answered with quotes")
time.sleep(2)
assert len(tom(f"/api/cases/{late}/trace")) > 5, "no trace was recorded"
print("Everything works")
