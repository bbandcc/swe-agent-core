"""Task-specific deadline codes over the shared structural byte publisher."""
from agent.evaluation import native_source_view as _view
from .profile import check_deadline

protected_component=_view.protected_component


def publish_view(source,destination,*,execution_deadline):
    check_deadline(execution_deadline)
    try:
        return _view.publish_view(source,destination,execution_deadline=execution_deadline)
    except _view.SourceViewDeadlineExpired:
        raise ValueError('seaborn_data_deadline') from None
