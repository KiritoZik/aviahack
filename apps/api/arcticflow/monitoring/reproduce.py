"""Recalculate the archived inputs and check the stored numerical result."""
import argparse

from contracts.event_replan import EventReplanInput

from arcticflow.db import engine
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.carrier_replay import ReplayObservation, calculate_preview


def reproduce(run_id):
    with engine.connect() as conn:
        run = ledger.read_record(conn, "run", run_id)
        if run is None:
            raise ValueError("Расчёт отсутствует")
        source = ledger.read_record(conn, "snapshot", run["snapshot_id"])
    algorithm = source.get("versions", {}).get("algorithm")
    before = EventReplanInput.model_validate(source["before_input"])
    after = EventReplanInput.model_validate(source["after_input"])
    if algorithm is None and source["policy_version"] == "yana-carrier-replay-v1":
        from logistics.routing.event_replan_v1 import solve_event_replan
        computed = {"as_of": source["as_of"], "event": source["event"],
                    "before": solve_event_replan(before).model_dump(mode="json", exclude_unset=True),
                    "after": solve_event_replan(after).model_dump(mode="json", exclude_unset=True)}
    else:
        event = ReplayObservation.model_validate(source["event"]) if source["event"] else None
        computed = calculate_preview(before, after, event, algorithm=algorithm).model_dump(mode="json")
    if ledger.digest(computed) != ledger.digest(run["preview"]):
        raise ValueError("Повторный результат расходится с журналом")
    print(run_id, source["revision"], ledger.digest(run["preview"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    reproduce(parser.parse_args().run_id)
