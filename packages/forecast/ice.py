from contracts.decision import Evidence, Leg
from forecast.evidence import reports_for_passage


FIRST_FLOATING_ICE = "Первые плавучие формы льда"


def ice_conflicts(reports: list[Evidence], leg: Leg) -> list[str]:
    """Return ice clearance requirements from reports already known at decision time."""
    if leg.mode != "river" or leg.operation != "sail":
        return []

    return [
        f"Требуется подтверждение ледового допуска на участке {leg.segment}. "
        f"Ожидаемое появление первых плавучих форм льда — {report.value}."
        for report in reports_for_passage(reports, leg.segment, leg.start, leg.end)
        if report.kind == "forecast" and report.measure == FIRST_FLOATING_ICE
    ]
