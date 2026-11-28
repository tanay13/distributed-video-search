"""Query planner: turn a plain-English query into a QueryPlan (README §5.3). The LLM only suggests; we check.

    "person exits a red car, then enters the building"
        -> events: [1 "person exits red car", 2 "person enters building"]
           relations: [1 before 2, within 60 s]

Rules that keep search working no matter what the model does:
  - The answer must be valid JSON that passes validate_plan(); anything else is rejected.
  - On ANY failure (no key, network, timeout, refusal, bad JSON, invalid plan) plan_query returns the
    fallback: the whole query as ONE event with the default weights. Search never fails because of the planner.
  - Good plans are cached by query hash, so the same query costs one API call.
"""
import hashlib
import json
from collections import OrderedDict

from vsearch.common.contracts import Event, QueryPlan, Relation
from vsearch.common.log import log
from vsearch.search import settings
from vsearch.search.rerank import chain_order

SYSTEM_PROMPT = """You split a video-search query into the events the user wants to find.

Return JSON only. Rules:
- One event per distinct thing that happens or is said. Keep each event description short and visual or spoken
  ("person exits red car", "speaker says deadlock"). Do not invent details the query does not contain.
- A query with a single thing to find has exactly one event and no relations.
- Use a relation only when the query states an order ("then", "after", "before", "followed by"). The events must
  form one chain in time order; `before` happens first. max_gap_sec is how many seconds may pass between them
  (default 60 if the query does not say).
- weights.visual is how much to trust what the picture shows; weights.speech is how much to trust spoken words.
  They are between 0 and 1. Use mostly speech for things people say ("says", "mentions", "talks about"),
  mostly visual for things you can see, and about 0.8 / 0.2 when unsure.
- Event ids are 1, 2, 3 ... in the order they appear in the query."""

PLAN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["events", "relations"],
    "properties": {
        "events": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "description", "weights"],
            "properties": {
                "id": {"type": "integer"},
                "description": {"type": "string"},
                "weights": {"type": "object", "additionalProperties": False,
                            "required": ["visual", "speech"],
                            "properties": {"visual": {"type": "number"}, "speech": {"type": "number"}}},
            }}},
        "relations": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["before", "after", "max_gap_sec"],
            "properties": {"before": {"type": "integer"}, "after": {"type": "integer"},
                           "max_gap_sec": {"type": "number"}}}},
    },
}


class PlanError(ValueError):
    """The model's answer is not a usable plan."""


def default_plan(query: str) -> QueryPlan:
    """The fallback: the whole query is one event with the default weights."""
    return QueryPlan([Event(1, query.strip(), {"visual": settings.W_VISUAL, "speech": settings.W_SPEECH})], [])


def validate_plan(data) -> QueryPlan:
    """Strictly check parsed JSON and build a QueryPlan. Raises PlanError on anything unexpected."""
    try:
        if not isinstance(data, dict) or set(data) != {"events", "relations"}:
            raise PlanError("top level must be exactly {events, relations}")
        raw_events, raw_relations = data["events"], data["relations"]
        if not isinstance(raw_events, list) or not isinstance(raw_relations, list):
            raise PlanError("events and relations must be lists")
        if not 1 <= len(raw_events) <= settings.PLANNER_MAX_EVENTS:
            raise PlanError(f"need 1..{settings.PLANNER_MAX_EVENTS} events, got {len(raw_events)}")

        events = []
        for e in raw_events:
            if not isinstance(e, dict) or set(e) != {"id", "description", "weights"}:
                raise PlanError("bad event shape")
            if type(e["id"]) is not int or not isinstance(e["description"], str) or not e["description"].strip():
                raise PlanError("event needs an integer id and a non-empty description")
            w = e["weights"]
            if not isinstance(w, dict) or set(w) != {"visual", "speech"}:
                raise PlanError("weights must be exactly {visual, speech}")
            vals = [w["visual"], w["speech"]]
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in vals):
                raise PlanError("weights must be numbers between 0 and 1")
            total = sum(vals)
            if total <= 0:
                raise PlanError("weights must not both be 0")
            events.append(Event(e["id"], e["description"].strip(),
                                {"visual": w["visual"] / total, "speech": w["speech"] / total}))   # sum to 1

        relations = []
        for r in raw_relations:
            if not isinstance(r, dict) or set(r) != {"before", "after", "max_gap_sec"}:
                raise PlanError("bad relation shape")
            gap = r["max_gap_sec"]
            if type(r["before"]) is not int or type(r["after"]) is not int:
                raise PlanError("relation ids must be integers")
            if isinstance(gap, bool) or not isinstance(gap, (int, float)) or not 0 < gap <= 24 * 3600:
                raise PlanError("max_gap_sec must be a positive number")
            relations.append(Relation(r["before"], r["after"], float(gap)))

        plan = QueryPlan(events, relations)
        chain_order(plan)          # ids unique, relations form one chain over exactly these events
        return plan
    except PlanError:
        raise
    except (KeyError, TypeError, ValueError) as exc:     # chain_order's ValueError and any shape surprise
        raise PlanError(str(exc)) from exc


def parse_plan(text: str) -> QueryPlan:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PlanError(f"not JSON: {exc}") from exc
    return validate_plan(data)


# ------------------------------------------------------------------ calling the model + caching

_cache: OrderedDict[str, QueryPlan] = OrderedDict()


def query_key(query: str) -> str:
    return hashlib.sha256(" ".join(query.lower().split()).encode()).hexdigest()


def _make_client():
    import anthropic            # imported here so tests and offline use never need the package or a key
    return anthropic.Anthropic(timeout=settings.PLANNER_TIMEOUT_SEC, max_retries=1)


def _ask_model(client, query: str) -> QueryPlan:
    response = client.messages.create(
        model=settings.PLANNER_MODEL,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": query}],
        output_config={"effort": settings.PLANNER_EFFORT,
                       "format": {"type": "json_schema", "schema": PLAN_SCHEMA}},
    )
    if response.stop_reason != "end_turn":      # refusal, max_tokens (cut-off JSON), ...
        raise PlanError(f"model stopped with {response.stop_reason}")
    text = next((b.text for b in response.content if b.type == "text"), "")
    return parse_plan(text)


def plan_query(query: str, client=None) -> QueryPlan:
    """Plan a query. Never raises: falls back to one event. `client` is for tests."""
    query = query.strip()
    if not query:
        return default_plan(query)
    key = query_key(query)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    try:
        plan = _ask_model(client or _make_client(), query)
    except Exception as exc:        # deliberately broad: network, auth, timeout, refusal, bad plan
        log(f"query planner failed ({type(exc).__name__}: {exc}); using one-event fallback")
        return default_plan(query)
    _cache[key] = plan
    while len(_cache) > settings.PLANNER_CACHE_SIZE:
        _cache.popitem(last=False)
    return plan


def clear_cache() -> None:
    _cache.clear()
