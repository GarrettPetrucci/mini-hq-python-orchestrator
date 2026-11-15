"""Dedicated request-bound adapters; no menu execution and no automatic retries."""
from datetime import datetime, timedelta, timezone
from .profiles import ProfileAdapter, request_id
from . import data_policy as policy

def verified_receipt(receipt, context):
    if not isinstance(receipt,dict) or not isinstance(context,dict): return False
    try:
        completed=datetime.fromisoformat(receipt['completed_at'])
        started=datetime.fromisoformat(context['started_at'])
        deadline=datetime.fromisoformat(context['deadline_at'])
        return (receipt.get('authenticated') is True and receipt.get('context')==context and
                receipt.get('current_required') is True and
                isinstance(receipt.get('generation'),str) and len(receipt['generation'])==64 and
                all(c in '0123456789abcdef' for c in receipt['generation']) and
                isinstance(receipt.get('artifacts'),dict) and bool(receipt['artifacts']) and
                started<=completed<=deadline)
    except (KeyError,ValueError,TypeError): return False

class DataAdapter(ProfileAdapter):
    # Reuse pipe draining, exact interpreter checks and post-exit observation.
    bridge_name='data_bridge.py'

    def execute(self, parameters, progress):
        if parameters.get('execution_context') is not None:
            raise ValueError('Never replay a retained data execution context')
        operation=parameters['operation_id']
        if operation not in policy.OPERATIONS[1:]: raise ValueError('Unsupported dedicated data adapter')
        now=datetime.now(timezone.utc)
        context=dict(request_id=request_id(parameters['request_id']), operation_id=operation,
            season=parameters['season'], week=parameters['week'], phase=parameters.get('phase'),
            occurrence=parameters['occurrence'], source_generation=parameters.get('source_generation'),
            source_receipt=parameters.get('source_receipt'),started_at=now.isoformat(),
            deadline_at=(now+timedelta(hours=1)).isoformat(),
            use_ollama=parameters.get('use_ollama',False))
        progress('Data acquisition context bound',dict(kind='acquisition_context',context=context))
        before=self.invoke('prepare',context['season'],context,progress)
        if before['code'] or (before.get('result') or {}).get('ready') is not True:
            source=before.get('result') or {}
            return dict(execution_verified=False,execution_state='deferred' if source.get('deferred') is True else 'blocked',
                        deferred=source.get('deferred') is True and source.get('writer_started') is False,
                        writer_started=False,retry_safe=False,
                        error=source.get('reason','Data request prerequisites unavailable'),execution=before['execution'])
        source=before.get('result') or {}
        if operation==policy.RANKINGS and source.get('saved_output_only') is True:
            saved=source.get('saved_receipt') or {};old_context=saved.get('context') or {}
            if any(old_context.get(k)!=context.get(k) for k in ('operation_id','season','week','occurrence')):
                raise ValueError('Saved Rankings receipt belongs to another occurrence')
            authentication=self.invoke('authenticate',context['season'],old_context,progress)
            receipt=authentication.get('result') or {}
            if authentication['code'] or receipt!=saved or not verified_receipt(receipt,old_context):
                raise ValueError('Saved Rankings proof failed independent post-exit authentication')
            return dict(execution_verified=False,execution_state='skipped',skipped_authenticated=True,
                        saved_receipt=receipt,writer_started=False,retry_safe=False,
                        execution=dict(prepare=before['execution'],authentication=authentication['execution']))
        progress('Data request bound before writer',dict(kind='request_context',context=context))
        writer=self.invoke('execute',context['season'],context,progress)
        proof=self.invoke('authenticate',context['season'],context,progress)
        receipt=proof.get('result') or {}
        verified=proof['code']==0 and verified_receipt(receipt,context)
        return dict(execution_verified=verified,execution_state='completed' if verified else 'review_required',
                    receipt=receipt,retry_safe=False,execution_context=context,
                    error=None if verified else 'Data completion requires reconciliation; never retry a writer',
                    committed_despite_producer_error=verified and writer['code']!=0,
                    execution=dict(prepare=before['execution'],writer=writer['execution'],authentication=proof['execution']))
