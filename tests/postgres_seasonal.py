"""Isolated rehearsal with the running Compose worker and real PostgreSQL locks.

Run inside backend on a disposable test project. The training copy owns its vehicle.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from arcticflow.monitoring.pilot_credentials import pilot_token
from arcticflow.monitoring.reproduce import reproduce


def call(path, body=None, **query):
    url = "http://frontend/api/v1/" + path
    if query:
        url += "?" + urlencode(query)
    req = Request(url, data=json.dumps(body).encode() if body is not None else None,
                  headers={"Authorization": "Bearer " + pilot_token(), "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=60) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def ok(path, body=None, **query):
    status, result = call(path, body, **query)
    assert status == 200, (path, status, result)
    return result


sid = ok("carrier/demo-copies", {"scenario_id":"winter-yana-v1"})["scenario_id"]
def run(at):
    snapshot = ok("carrier/snapshots", {"scenario_id":sid, "as_of":at})
    result = ok("carrier/planning-runs", {"snapshot_id":snapshot["id"]})
    return result

earlier = run("2026-12-02T00:00:00Z")
assert earlier["preview"]["after"]["plans"][0]["delivered_kg"] == 4000
reproduce(earlier["id"])
runs = [run(t) for t in ("2026-12-05T00:00:00Z","2026-12-05T00:00:01Z")]
for result in runs:
    plan = result["preview"]["after"]["plans"][0]
    assert (plan["delivered_kg"],plan["direct_cost_rub"],len(plan["moves"])) == (8000,32000,1)
    assert len(plan["moves"][0]["assignments"]) == 2

def choose(result):
    return call("carrier/decisions",{"planning_run_id":result["id"],"strategy":"critical","reason":"Проверка общей брони"})
with ThreadPoolExecutor(2) as pool:
    choices = list(pool.map(choose,runs))
assert sorted(code for code,_ in choices) == [200,409], choices
decision = next(row for code,row in choices if code==200)
first = decision["plan"]["moves"][0]["assignments"][0]["lot"]
at = decision["plan"]["acceptance_at"]
doc = {"kind":"final","decision_id":decision["id"],"lot_id":first,"use_registration_clock":True,
       "occurred_at":at,"published_at":at,"known_at":at,"source_ref":"Частичный акт 1","accepted_kg":2000}
registered = ok("carrier/execution-events",doc)
assert registered["availability_basis"] == "server_receipt" and registered["known_at"] == registered["received_at"]
assert ok("carrier/execution-events",doc) == registered
def view(when):
    return ok(f"scenarios/{sid}/snapshot",point="kazachye",cargo="food",as_of=when)
old = view((datetime.fromisoformat(registered["known_at"]) - timedelta(microseconds=1)).isoformat())
current = view(registered["known_at"])
assert old["totals"]["accepted_kg"] == 0
assert (current["totals"]["accepted_kg"],current["totals"]["remaining_kg"]) == (2000,6000)
assert sum(row["remaining_kg"] for row in current["lot_states"]) == 6000
with ThreadPoolExecutor(2) as pool:
    acts = list(pool.map(lambda ref:call("carrier/execution-events",doc|{"source_ref":ref}),("Конкурирующий акт 2","Конкурирующий акт 3")))
assert sorted(code for code,_ in acts) == [200,409], acts
final = next(row for code,row in acts if code==200)
assert view(final["known_at"])["totals"]["accepted_kg"] == 4000
assert len(ok(f'carrier/decisions/{decision["id"]}/executions')) == 2
assert ok("carrier/seasonal-preview",scenario_id="winter-yana-v1",as_of="2026-12-05T00:00:00Z")["after"]["plans"][0]["delivered_kg"] == 8000
reproduce(runs[0]["id"])
print("PostgreSQL: 4→8 т, общая цена, конкурирующая бронь и приёмка, доступность акта и изоляция копии.")
