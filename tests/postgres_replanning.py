"""Compose acceptance test. Run only on a fresh isolated database via scripts/check-replanning.sh."""
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from arcticflow.db import engine
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.pilot_credentials import pilot_token
from arcticflow.monitoring.reproduce import reproduce
from arcticflow.monitoring.seed import load

base = "http://frontend/api/v1/"
headers = {"Authorization": "Bearer " + pilot_token(), "Content-Type": "application/json"}


def call(path, body=None, *, status=200, **query):
    request = Request(base + path + ("?" + urlencode(query) if query else ""),
                      data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=60) as response:
            code, document = response.status, json.load(response)
    except HTTPError as error:
        code, document = error.code, json.load(error)
    assert code == status, (path, code, document)
    return document


def plan(source):
    frozen = call("carrier/snapshots", source)
    job = call("carrier/jobs", {"snapshot_id": frozen["id"]})
    run = call("carrier/planning-runs", {"snapshot_id": frozen["id"]})
    assert job["id"] == run["id"] and call("carrier/jobs/" + job["id"])["status"] == "succeeded"
    return frozen, run


def check_paid_outcome(decision):
    path = f'carrier/decisions/{decision["id"]}/confirmed-costs'
    original = call(path)
    assert original["confirmed_cost_rub"] is None
    invoice = {"kind": "paid_expense", "document_id": "test-registry/paid-01", "source_ref": "Тестовый платёжный реестр",
               "decision_id": decision["id"], "paid_at": "2026-09-26T14:00:00Z",
               "known_at": "2026-09-27T09:00:00Z", "amount_rub": 65000}
    with TemporaryDirectory() as directory:
        target = Path(directory)
        for file in Path("/app/data").glob("*.json"):
            shutil.copyfile(file, target / file.name)
        file = target / "yana-food-v2.outcomes.json"
        file.write_text(json.dumps([*json.loads(file.read_text()), invoice, invoice]))
        load(target / "catalog.json", engine)
    assert call(path, outcome_revision=original["outcome_revision"])["confirmed_cost_rub"] is None
    assert call(path, as_of=invoice["paid_at"])["confirmed_cost_rub"] is None
    paid = call(path, as_of=invoice["known_at"])
    assert paid["confirmed_cost_rub"] == invoice["amount_rub"] and len(paid["documents"]) == 1
    assert paid["outcome_revision"] != original["outcome_revision"]
    reproduce(decision["planning_run_id"])


def check():
    with engine.connect() as connection:
        assert not ledger.decisions(connection), "Требуется отдельная БД без решений"
    demo = call("carrier/demo")
    observation = call("carrier/events", demo["observation"])
    early = {"as_of": demo["as_of"], "event_id": observation["id"]}
    frozen, run = plan(early)
    _, rival = plan(early | {"point": "ust-kuyga", "cargo": "food"})
    assert run["id"] != rival["id"]

    def confirm(candidate):
        try:
            return call("carrier/decisions", {"planning_run_id": candidate["id"], "strategy": "critical", "reason": "Проверка конкурирующих броней"})
        except AssertionError as error:
            assert error.args[0][1] == 409, error
            return None

    with ThreadPoolExecutor(2) as pool:
        decisions = [d for d in pool.map(confirm, [run, rival]) if d]
    assert len(decisions) == 1
    decision = decisions[0]
    assert decision == call("carrier/decisions/" + decision["id"])
    reproduce(decision["planning_run_id"])
    lot = "yana-food-lot-v1"
    template = {"decision_id": decision["id"], "lot_id": lot, "source_ref": "Приёмка №1", "accepted_kg": 2000}
    def timed(**kwargs):
        data = template | kwargs
        data.setdefault("published_at", data["occurred_at"])
        data.setdefault("known_at", data["published_at"])
        return data

    path = decision["plan"]["moves"][0]
    with engine.connect() as conn:
        stored = ledger.read_record(conn, "snapshot", decision["snapshot_id"])
    trip = next(t for t in stored["after_input"]["trips"] if t["path"]["id"] == path["path_id"])
    minute = (datetime.fromisoformat(trip["path"]["legs"][0]["start"]) + timedelta(minutes=1)).isoformat()
    end = datetime.fromisoformat(path["acceptance_at"])
    call("carrier/execution-events", timed(path_id=path["path_id"], occurred_at=minute), status=422)
    # A specific approach report can document early arrival. It does not settle the lot.
    actual = (end - timedelta(minutes=20)).isoformat()
    arrival_known = (datetime.fromisoformat(actual) + timedelta(minutes=5)).isoformat()
    arrival = timed(kind="arrival", known_at=arrival_known, path_id=path["path_id"], occurred_at=actual, node="ust-kuyga", source_ref="Сообщение о прибытии")
    call("carrier/execution-events", arrival)
    view = "scenarios/yana-food-v2/snapshot"
    filt = {"point": "ust-kuyga", "cargo": "food"}
    def balance(at, **extra):
        state = call(view, as_of=at, **filt, **extra)
        row = next(r for r in state["lot_states"] if r["lot_id"] == lot)
        return row["accepted_kg"], row["remaining_kg"]

    limit_path = "carrier/decisions/" + decision["id"] + "/acceptance-limit"
    assert call(limit_path, lot_id=lot, as_of=early["as_of"], occurred_at=minute) == 0
    assert call(limit_path, lot_id=lot, as_of=arrival_known, occurred_at=actual, known_at=actual) == 0
    assert call(limit_path, lot_id=lot, as_of=arrival_known, occurred_at=actual, known_at=arrival_known) == 2000

    first = timed(occurred_at=actual, path_id=path["path_id"], known_at=end.isoformat())
    act = call("carrier/execution-events", first)
    assert act == call("carrier/execution-events", first)
    assert balance(actual) == (0, 8000)
    assert balance(early["as_of"], snapshot_id=frozen["id"]) == (0, 8000)
    assert balance(first["known_at"]) == (2000, 6000)
    diag = call("scenarios/yana-food-v2/diagnostics", as_of=first["known_at"], **filt)
    assert diag["current"]["accepted_kg"] == 2000
    journal = call("carrier/decisions/" + decision["id"] + "/executions", as_of=first["known_at"])
    assert sum(r["accepted_kg"] for r in journal if r["kind"] == "final") == 2000
    _, late = plan({"as_of": first["known_at"]})
    assert next(r["requested_kg"] for r in late["preview"]["after"]["baseline"]["rows"] if r["lot"] == lot) == 6000
    second_at = (datetime.fromisoformat(decision["plan"]["acceptance_at"]) + timedelta(hours=1)).isoformat()
    call("carrier/execution-events", timed(occurred_at=second_at, source_ref="Приёмка №2", accepted_kg=6000))
    assert balance(second_at) == (8000, 0)
    assert balance(first["known_at"]) == (2000, 6000)

    river = "demo-indigirka-coal-v1"
    _, ind = plan({"scenario_id": river, "as_of": "2026-09-22T00:00:00Z"})
    chosen = call("carrier/decisions", {"planning_run_id": ind["id"], "strategy": "critical", "reason": "Проверка перевалки"})
    move = next(m for m in chosen["plan"]["moves"] if m["path_id"] == "lighter")
    with engine.connect() as connection:
        inp = ledger.read_record(connection, "snapshot", ind["snapshot_id"])["after_input"]
    leg = next(t for t in inp["trips"] if t["path"]["id"] == "lighter")["path"]["legs"][1]
    params = dict(point="belaya-gora", cargo="coal", as_of=leg["end"])
    prior = call(f"scenarios/{river}/snapshot", **params)["lot_states"][0]
    transfer = timed(kind="transfer", decision_id=chosen["id"], lot_id=move["assignments"][0]["lot"], path_id="lighter",
                     source_ref="Акт перевалки", node=leg["destination"], occurred_at=leg["end"])
    call("carrier/execution-events", transfer)
    after = call(f"scenarios/{river}/snapshot", **params)["lot_states"][0]
    assert prior["accepted_kg"] == after["accepted_kg"] and after["locations_kg"][leg["destination"]] == 2000
    assert (chosen["plan"]["delivered_kg"], chosen["plan"]["total_cost_rub"]) == (90000, 300000)
    limit_path = f"carrier/decisions/{chosen['id']}/acceptance-limit"
    lot_id = move["assignments"][0]["lot"]
    at = "2026-09-26T14:00:00Z"
    assert call(limit_path, lot_id=lot_id, as_of="2026-09-22T00:00:00Z", occurred_at=at) == 90000
    assert call(limit_path, lot_id=lot_id, as_of="2026-09-23T00:00:00Z", occurred_at=at) == 80000
    receipt = timed(decision_id=chosen["id"], lot_id=lot_id, occurred_at=at, accepted_kg=2000, source_ref="Уголь 2 т")
    accepted = call("carrier/execution-events", receipt)
    assert accepted == call("carrier/execution-events", receipt)
    assert call(limit_path, lot_id=lot_id, as_of=at, occurred_at=at) == 78000
    call("carrier/execution-events", receipt | {"source_ref": "Уголь сверх остатка", "accepted_kg": 88000}, status=409)

    def try_receipt(number):
        try:
            return call("carrier/execution-events", receipt | {"source_ref": f"Приёмка остатка {number}", "accepted_kg": 78000})
        except AssertionError as error:
            assert error.args[0][1] == 409, error
            return None

    with ThreadPoolExecutor(2) as pool:
        assert sum(r is not None for r in pool.map(try_receipt, [1, 2])) == 1
    assert call(limit_path, lot_id=lot_id, as_of=at, occurred_at=at) == 0
    reproduce(chosen["planning_run_id"])
    check_paid_outcome(decision)
    print("Яна 0/8 → 2/6 → 8/0 т; одна из двух конкурирующих броней; повтор и досрочное прибытие; перевалка Индигирки.")


check()
