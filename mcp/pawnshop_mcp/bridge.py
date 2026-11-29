"""Use the pinned upstream read client, not a new game protocol."""
from enum import StrEnum
import hashlib
import importlib.util
import threading

from .water_appearance import from_item_detail
from .water_memory import read_item_water_memory

CLIENT_HASH = '3d1871ee39c6cc955363fd48ee1c9a2e6eda1c69163f2bf9a764f06e93c99ca0'
LIGHT = {'finance','run','shop'}
VISIBLE = {'inventory':'items', 'containers':'containers'}
READS = {'capabilities':'capabilities.list', 'business':'business.inspect',
         'trade':'trade.inspect', 'showcase':'showcase.inspect', 'ledger':'shop.ledger'}
HEARTBEAT_KEYS = ('online','mod_id','mod_version','session_id','scene','game_version','ready',
                  'stopped','native_dev_mode','bridge_enabled','slot_id','run_id','observed_at_ms')

class Resource(StrEnum):
    heartbeat = 'heartbeat'
    capabilities = 'capabilities'
    run = 'run'
    finance = 'finance'
    shop = 'shop'
    business = 'business'
    trade = 'trade'
    showcase = 'showcase'
    ledger = 'ledger'
    inventory = 'inventory'
    containers = 'containers'

class Game:
    def __init__(self, settings, *, test_client=None):
        self.settings = settings
        self._client = test_client
        self._lock = threading.RLock()

    def client(self):
        if self._client is None:
            if not self.settings.bridge_root:
                raise RuntimeError('APIbridge checkout is not configured')
            path = self.settings.bridge_root / 'host' / 'client.py'
            data = path.read_bytes()
            if hashlib.sha256(data.replace(b'\r\n',b'\n')).hexdigest() != CLIENT_HASH:
                if hashlib.sha256(data).hexdigest() != CLIENT_HASH:
                    raise RuntimeError('APIbridge Python client does not match the pinned source')
            spec = importlib.util.spec_from_file_location('_pawnshop_apibridge_client', path)
            module = importlib.util.module_from_spec(spec)
            # Execute the bytes already checked, not another read of the source path.
            exec(compile(data, str(path), 'exec'), module.__dict__)
            self._client = module.Bridge(self.settings.bridge_data)
        return self._client

    @staticmethod
    def scope(hb):
        return {key: hb.get(key) for key in ('session_id','slot_id','run_id')}

    def observe(self, resource: Resource | str):
        resource = Resource(resource)
        try:
            with self._lock:
                client = self.client()
                hb = client.heartbeat()
                scope = self.scope(hb)
                if resource == Resource.heartbeat:
                    return {'available':True, 'data':{k:hb.get(k) for k in HEARTBEAT_KEYS}}
                if resource != Resource.capabilities and (not hb.get('ready') or not scope['run_id'] or scope['slot_id'] is None):
                    return {'available':False, 'reason':'no_ready_run', 'identity':scope}
                if resource != Resource.capabilities and hb.get('native_dev_mode'):
                    return {'available':False, 'reason':'native_developer_mode', 'identity':scope}
                if resource in LIGHT:
                    read = client.query_light(resource, timeout=8)
                elif resource in VISIBLE:
                    read = client.call('state.query', {'resource':VISIBLE[resource], 'limit':512}, timeout=8)
                else:
                    read = client.call(READS[resource], {}, timeout=8)
                end = client.heartbeat()
                if self.scope(end) != scope or read.get('session_id') != scope['session_id']:
                    return {'available':False,'reason':'observation_identity_changed'}
                body = read.get('data')
                if read.get('status') != 'completed' or not isinstance(body,dict) or body.get('available') is False:
                    return {'available':False,'reason':'bridge_observation_unavailable', 'status':read.get('status'),
                            'request_id':read.get('request_id'), 'identity':scope}
                if resource in VISIBLE:
                    if (body.get('session_id') != scope['session_id'] or not body.get('identity_scope')
                            or type(body.get('state_version')) is not int or body.get('resource') != VISIBLE[resource]
                            or body.get('available') is not True or body.get('complete') is not True
                            or not isinstance(body.get('data'), list) or body.get('total') != len(body['data'])):
                        return {'available':False,'reason':'incomplete_or_unbound_visible_projection',
                                'request_id':read.get('request_id'), 'identity':scope}
                    body = {k:body[k] for k in ('identity_scope','state_version','resource','complete','total','data')}
                if resource in LIGHT and any(body.get(key) != val for key,val in scope.items()):
                    return {'available':False,'reason':'light_reply_identity_mismatch'}
                if resource in LIGHT:
                    body = body.get('data')
                    if not isinstance(body,dict):
                        return {'available':False,'reason':'missing_light_resource_data'}
                if resource == Resource.capabilities:
                    body = {k:body[k] for k in ('operations','resources','light_state_resources') if k in body}
                return {'available':True, 'identity':scope, 'request_id':read.get('request_id'),
                        'source':'current_native_bridge_observation', 'data':body}
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            return {'available':False,'reason':str(error)}

    def water_appearance(self, item_id: str, item_token: str | None = None):
        return self._water_observe(from_item_detail, item_id, item_token)

    def water_memory(self, item_id: str, item_token: str | None = None):
        return self._water_observe(read_item_water_memory, item_id, item_token)

    def _water_observe(self, project, item_id, item_token):
        if not item_id:
            return {'available':False,'reason':'item_id_required'}
        try:
            with self._lock:
                client = self.client()
                hb = client.heartbeat()
                scope = self.scope(hb)
                if not hb.get('ready') or not scope['run_id'] or scope['slot_id'] is None:
                    return {'available':False,'reason':'no_ready_run','identity':scope}
                if hb.get('native_dev_mode'):
                    return {'available':False,'reason':'native_developer_mode','identity':scope}
                args = {'item_id':item_id}
                if item_token is not None:
                    args['item_token'] = item_token
                receipt = client.call('items.detail', args, timeout=8)
                end = client.heartbeat()
                if (self.scope(end) != scope or receipt.get('session_id') != scope['session_id']
                        or not end.get('ready') or end.get('native_dev_mode')):
                    return {'available':False,'reason':'observation_identity_changed'}
                if receipt.get('status') != 'completed':
                    return {'available':False,'reason':'bridge_item_detail_unavailable','identity':scope,
                            'request_id':receipt.get('request_id')}
                return project(receipt.get('data'), item_id, item_token) | {
                    'identity':scope,'item_id':item_id,'request_id':receipt.get('request_id')}
        except (RuntimeError, OSError, ValueError, TimeoutError) as error:
            return {'available':False,'reason':str(error)}

    def route_snapshot(self):
        with self._lock:
            first = self.observe('run')
            if not first['available']:
                return {'available':False, 'reason':first['reason']}
            finance, business = self.observe('finance'), self.observe('business')
            last = self.observe('run')
            for sample in (finance, business, last):
                if not sample['available']:
                    return {'available':False, 'reason':sample['reason']}
                if sample['identity'] != first['identity']:
                    return {'available':False, 'reason':'observation_identity_changed'}
            if first['data'].get('day_counter') != last['data'].get('day_counter'):
                return {'available':False, 'reason':'observation_day_changed'}
            return {'available':True,'identity':first['identity'],'run':last['data'],'finance':finance['data'],
                    'obligations':business['data'].get('obligations',{}), 'consistency':'same_run_and_day_not_atomic'}
