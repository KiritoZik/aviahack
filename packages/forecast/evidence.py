from datetime import datetime

from contracts.decision import Evidence


def known_reports(reports: list[Evidence], as_of: datetime) -> list[Evidence]:
    return [
        r
        for r in reports
        if r.kind != "historical_outcome" and max(r.issued_at, r.known_at) <= as_of
    ]


def reports_for_passage(
    known: list[Evidence], segment: str, start: datetime, end: datetime
) -> list[Evidence]:
    """Match the same reach and any overlap with the half-open sailing interval."""
    if not segment.strip():
        return []
    return [
        report
        for report in known
        if report.segment == segment
        and report.period.start < end
        and start < report.period.end
    ]
