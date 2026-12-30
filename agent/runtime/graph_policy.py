"""Bind injected graph dependencies to the policy covered by the run digest."""

from dataclasses import replace

from agent.architect.research_limits import configured_round_limit
from agent.architect.runtime import ArchitectRuntime
from agent.developer.runtime import DEFAULT_MAX_RESEARCH_TURNS, DeveloperRuntime
from agent.runtime.config import RunConfig


def bind_graph_runtimes(
    config: RunConfig,
    architect: ArchitectRuntime,
    developer: DeveloperRuntime,
    *,
    default_rounds: int | None = None,
) -> tuple[ArchitectRuntime, DeveloperRuntime]:
    """Defaults inherit RunConfig. Explicit overrides must match it exactly."""
    if (architect.architect_variant is not config.architect_variant
            or architect.compact_exchanges is not config.compact_exchanges):
        raise ValueError("Architect experiment differs from RunConfig")
    rounds = configured_round_limit(architect, config, default=default_rounds)
    window = config.last_n_observations
    for runtime in (architect, developer):
        requested = runtime.last_n_observations
        if requested is not None and (type(requested) is not int or requested != window):
            raise ValueError("Observation window differs from RunConfig")
    limit = developer.format_retry_limit
    if type(limit) is not int or limit not in (0, config.format_retry_limit):
        raise ValueError("Developer format retry limit differs from RunConfig")
    retries = developer.local_retry_limit
    if type(retries) is not int or retries not in (0, config.local_retry_limit):
        raise ValueError("Developer retry limit differs from RunConfig")
    research_turns = developer.max_research_turns
    if (
        type(research_turns) is not int
        or research_turns != DEFAULT_MAX_RESEARCH_TURNS
    ):
        raise ValueError(
            "Developer max_research_turns differs from the digest-bound default"
        )
    return (
        replace(architect, research_round_limit=rounds, last_n_observations=window),
        replace(developer, format_retry_limit=config.format_retry_limit,
                local_retry_limit=config.local_retry_limit, last_n_observations=window),
    )
