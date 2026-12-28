"""Dispatch a frozen journey to the same isolated product that was reviewed.

The v1 form renderer/fingerprint lives in its byte-identical original module
so introducing an unrelated adapter does not invalidate existing form plans.
"""
from . import form_journeys
from .recovery import replay as recovery
from .crossmodule import replay as tickets

ADAPTERS = {**form_journeys.ADAPTERS, tickets.ADAPTER: tickets.TITLE, recovery.ADAPTER: recovery.TITLE}
# Existing generated tests import exercise_form from this path.
exercise_form = form_journeys.exercise_form
valid_form = form_journeys.valid_form
driver = form_journeys.driver


def version(adapter):
    if adapter == recovery.ADAPTER:
        return recovery.version()
    return tickets.version() if adapter == tickets.ADAPTER else form_journeys.version(adapter)


def trace_for(point):
    if not point.study_id or point.study.adapter not in (tickets.ADAPTER, recovery.ADAPTER):
        return form_journeys.trace_for(point)
    trace = next((row for row in point.study.traces
                  if f"flow-{point.study_id}-{row['key']}" == point.scenario_key), None)
    if trace is None:
        raise ValueError("复核记录缺少对应路径")
    return trace


def make(point, trace):
    if point.study.adapter == recovery.ADAPTER:
        return recovery.make(point, trace)
    if point.study.adapter == tickets.ADAPTER:
        return tickets.make(point, trace)
    return form_journeys.make(point, trace)


def render(code, check):
    if check.get("adapter") == recovery.ADAPTER:
        return recovery.render(code, check)
    if check.get("adapter") == tickets.ADAPTER:
        return tickets.render(code, check)
    return form_journeys.render(code, check)
