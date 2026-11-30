"""Exact APIbridge 0.17.8 evidence for a rejected native showcase stock attempt."""

ERROR = 'no_native_slot_for_full_requested_quantity'
REFRESH = 'native_showcase_capacity_refresh'


def capacity_rejection(scope, sent, receipt, args):
    """RetailAccess.Move -> WorkbenchAccess.PrepareMove, before TryAcceptOnce."""
    request = receipt.get('request', {})
    if not isinstance(request, dict):
        return False
    rid = sent.get('request_id')
    session = scope.get('session_id')
    return bool(
        type(args) is dict and set(args) == {'action', 'item_id', 'item_token', 'count', 'container_id'}
        and args['action'] == 'stock' and type(args['count']) is int and args['count'] == 1
        and all(isinstance(args[k], str) and args[k] for k in ('item_id', 'item_token', 'container_id'))
        and rid and session and sent.get('identity') == scope
        and rid == receipt.get('request_id') == request.get('request_id')
        and session == receipt.get('session_id') == request.get('session_id')
        and sent.get('operation') == receipt.get('operation') == request.get('operation') == 'showcase.move'
        and sent.get('args') == request.get('args') == args
        and receipt.get('status') == 'rejected' and receipt.get('data') == {
            'error': ERROR, 'error_type': 'InvalidOperationException'}
    )


def placement_blocked(reply, query):
    """Only an exact, read-only negative can suppress the option; unknown cannot."""
    return (isinstance(reply, dict) and type(reply.get('count')) is int and all(reply.get(k) == v for k, v in query.items())
            and reply.get('mutation_performed') is False
            and (reply.get('native_admission') is False or reply.get('placement_available') is False))
