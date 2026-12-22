"""Production graph assembly with one concrete cooperative repository observer."""
from agent.evaluation.repository_runner import RepositoryAdmission, RepositoryObserverRunner
from agent.evaluation.repository_runtime import RepositoryRuntimes


def repository_graph_factory(runner, identity, event_sink, runtimes):
    """Return the durable graph seam; no provider, workspace or sink globals."""
    if type(runner) is not RepositoryObserverRunner or type(runtimes) is not RepositoryRuntimes:
        raise ValueError('Concrete repository dependencies required')

    def factory(config, run_id, saver, clock):
        from agent.runtime.graph_policy import bind_graph_runtimes
        from agent.architect.graph import create_architect_workflow
        from agent.developer.graph import create_developer_workflow
        from agent.graph import create_workflow_graph
        from agent.runtime.boundary import DurableBudgetBoundary
        from agent.runtime.secrets import KnownSecretFilter
        from agent.runtime.trajectory import EventRecorder
        if (run_id != identity.run_id or config.workspace_root != runner.generation_root
                or config.runtime_root != runner.runtime_root
                or tuple(config.verification_specs) != (runner.spec,)
                or config.access_policy != runtimes.access_policy):
            raise ValueError('Repository graph identity/configuration mismatch')
        boundary = DurableBudgetBoundary(run_id, clock=clock,
            model_request_timeout_seconds=config.model_request_timeout_seconds)
        secrets = KnownSecretFilter.from_run_config(config)
        recorder = EventRecorder(event_sink, run_id=run_id, thread_id=identity.thread_id,
            task_id=identity.task_id, secret_filter=secrets, clock=clock)
        common = dict(research_tools=list(runtimes.tools), budget_boundary=boundary,
            secret_filter=secrets, event_recorder=recorder, access_policy=config.access_policy)
        architect, developer = bind_graph_runtimes(
            config, runtimes.architect, runtimes.developer,
        )
        return create_workflow_graph(
            architect=create_architect_workflow(architect, **common),
            developer=create_developer_workflow(developer, **common),
            repair_policy=config.repair_policy,
            verification_specs=config.verification_specs, verification_runner=runner,
            workspace_root=config.workspace_root, runtime_root=config.runtime_root,
            durable_runtime=True, clock=clock, secret_filter=secrets, event_recorder=recorder,
            access_policy=config.access_policy, reviewed_inputs=RepositoryAdmission(runner),
        ).compile(checkpointer=saver)
    return factory
