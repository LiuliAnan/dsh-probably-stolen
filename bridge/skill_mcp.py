"""DSH-native stdio MCP. No model client, business policy or generic game RPC."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import hmac
import re
import secrets
import sys
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import Literal
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit, Review

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from model_actions import ModelShift, reject
from observe import main as lookup_sources
from shopkeeper import arm, permit, read, scope_receipt, session_live, stop, write

RUN_NAME = re.compile(r'APIbridge-test-DSH-Skill-[a-f0-9]{10}\Z')
TRANSPORT = 'dsh_native_mcp'
READ = ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)
CLAIM = ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False)
STEP = ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=False,openWorldHint=False)
ERRORS = (RuntimeError, OSError, ValueError, KeyError, TypeError, TimeoutError)


def digest(code):
    return hashlib.sha256(code.encode('ascii')).hexdigest()


class SkillRun:
    """Plain MCP has no trusted DSH session/model metadata. Use a local, one-use grant instead.

    Lease and observation tickets never enter the game's audit files. A process
    crash or reconnect cannot resume a claimed grant; pending state survives.
    """
    def __init__(self,settings,root=None,game=None,clock=monotonic):
        self.settings=settings
        self.root=root
        self.game=game if game is not None else Game(settings)
        self.clock=clock
        self.mutex=RLock()
        self.lease=None
        self.lease_id=None
        self.ticket=None
        self.seen_trade_panels=set()

    def check_scope(self):
        p=permit(self.root)
        grant=read(self.root/'skill-grant.json')
        scope=scope_receipt(self.root,p)
        owner=read(self.settings.index.parent/'water-attempts'/str(scope['slot_id'])/'dsh-owner.json')
        if (p['days']!=1 or p['equipment_cap']!=0 or not RUN_NAME.fullmatch(p['name']) or
            owner!={'test_root':str(self.root),'scope':scope} or grant['scope']!=scope or grant['transport']!=TRANSPORT):
            raise Review('invalid_skill_scope')
        return scope,grant

    def frozen(self):
        return any((self.root/name).exists() for name in ('STOP.json','pending','skill-finished.json'))

    def match_lease(self,lease):
        return self.lease is not None and isinstance(lease,str) and len(lease)==len(self.lease) and lease.isascii() and hmac.compare_digest(lease,self.lease)

    def claim(self,code):
        if self.lease or (self.root/'skill-claim.json').exists():
            return reject('skill_grant_already_used')
        scope,grant=self.check_scope()
        if (not isinstance(code,str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}',code) or
            not hmac.compare_digest(digest(code),grant['activation_hash'])):
            return reject('invalid_activation_code')
        if not session_live(self.game.client().heartbeat(),scope):
            return reject('original_run_not_active')
        lease_id=uuid4().hex
        try:
            write(self.root/'skill-claim.json',{'lease_id':lease_id,'scope':scope,'via':TRANSPORT})
        except FileExistsError:
            return reject('skill_grant_already_used')
        self.lease_id=lease_id
        self.lease=secrets.token_urlsafe(24)
        # Separate claim and observe. If reading the game fails next, the
        # caller already holds the lease and may safely retry a read only.
        return {'status':'authorized','lease':self.lease,'slot':scope['slot_id'],'next':'observe_with_lease'}

    def audit(self,prefix):
        path=self.root/'skill-audit'/f'{prefix}-{uuid4().hex}'
        path.mkdir(parents=True,exist_ok=False)
        return Audit(path)

    def visit_options(self,snapshot,options,*,remember=False):
        """Do not expose dismissal before this visit's settled trade surface has been seen."""
        visitor=snapshot.get('customer',{})
        visit=visitor.get('visit_ref')
        if not visit or visitor.get('intent') not in ('SELL','BUY','SELLNBUY'):
            return options
        r=snapshot['readiness']
        if (remember and visitor.get('arrived') is True and visitor.get('greeting_started') is True
            and r.get('wait_reason')=='ready' and r.get('counter_goods_complete') is True
            and r.get('negotiation_open') is True and snapshot.get('negotiation') is not None):
            self.seen_trade_panels.add(visit)
        seen=visit in self.seen_trade_panels
        visitor['trade_panel_observed']=seen
        return options if seen else {k:v for k,v in options.items() if v['public']['kind']!='dismiss_guest'}

    @staticmethod
    def ticket_options(snapshot,native):
        """Short IDs are valid only in this ticket; preflight still compares the full native ID."""
        counts=Counter()
        aliases={}
        options=[]
        for key, option in native.items():
            row=option['public']
            kind=row['kind']
            counts[kind]+=1
            alias=f'{kind}:{counts[kind]}'
            aliases[alias]=key
            options.append(row|{'option_id':alias})
        snapshot['options']=options
        return aliases

    def observe(self,lease=None,activation_code=None):
        with self.mutex:
            if self.root is None:
                return {'status':'reference_only','available':False,'reason':'no_live_root_configured'}
            if self.frozen():
                return reject('run_frozen')
            try:
                if activation_code:
                    if lease:
                        return reject('choose_activation_or_lease')
                    return self.claim(activation_code)
                if not self.match_lease(lease):
                    return reject('skill_lease_required')
                self.ticket=None
                scope,_=self.check_scope()
                audit=self.audit('observe')
                head=ModelShift(self.game.client(),scope,audit,self.root,'shift')
                snapshot,options=head.project()
                if snapshot['day']!=1:
                    return reject('test_day_already_finished')
                token=uuid4().hex
                options=self.visit_options(snapshot,options,remember=True)
                self.ticket=(token,self.clock()+90,self.ticket_options(snapshot,options))
                audit.log('skill-observation',{'transport':TRANSPORT,'lease_id':self.lease_id,'observation_id':token,'snapshot':snapshot})
                return {'status':'observed','observation_id':token,'snapshot':snapshot}
            except ERRORS:
                self.ticket=None
                return reject('native_observation_unavailable')

    def act(self,lease,observation_id,option_id,reason):
        with self.mutex:
            if self.root is None:
                return reject('no_live_root_configured')
            if self.frozen():
                return reject('run_frozen')
            if not self.match_lease(lease):
                return reject('skill_lease_required')
            if not isinstance(reason,str) or not reason.strip() or len(reason)>240:
                return reject('invalid_public_reason')
            if self.ticket is None or self.ticket[0]!=observation_id or self.ticket[1]<=self.clock():
                return reject('refresh_observation_required')
            if not isinstance(option_id,str) or option_id not in self.ticket[2]:
                return reject('option_not_observed_copy_latest')
            native_id=self.ticket[2][option_id]
            self.ticket=None
            try:
                scope,grant=self.check_scope()
                public_reason=reason.strip().replace(self.lease,'[授权已隐去]')
                public_reason=re.sub(r'[A-Za-z0-9_-]{32}',lambda m: '[授权已隐去]'
                    if hmac.compare_digest(digest(m[0]),grant['activation_hash']) else m[0],public_reason)
                audit=self.audit('act')
            except ERRORS:
                return reject('preflight_unavailable')
            lock=self.root/'pending'
            try:
                lock.mkdir()
            except FileExistsError:
                return reject('run_frozen')
            except OSError:
                return reject('reservation_failed')
            dispatch_id=audit.path.name
            binding={'dispatch_id':dispatch_id,'observation_id':observation_id,'option_id':option_id,
                     'native_option_id':native_id,'lease_id':self.lease_id,'transport':TRANSPORT,'scope':scope}
            try:
                write(lock/'intent.json',binding)
                audit.log('skill-intent',binding|{'reason':public_reason})
                head=ModelShift(self.game.client(),scope,audit,self.root,'shift')
                snapshot,options=head.project(preflight=True)
                chosen=self.visit_options(snapshot,options).get(native_id)
            except ERRORS:
                # This block has not called the native mutation callback.
                result=reject('preflight_unavailable')
            else:
                try:
                    if self.frozen_after_reservation():
                        result=reject('run_frozen')
                    elif snapshot['day']!=1:
                        result=reject('test_day_already_finished')
                    elif chosen is None:
                        result=reject('option_changed_refresh')
                    else:
                        result=head.dispatch(chosen)
                        if not isinstance(result,dict) or result.get('status') not in ('verified','rejected_no_dispatch'):
                            raise Review('unverified_native_outcome')
                except ERRORS:
                    # No unlock or retry: we cannot establish whether the game applied this request.
                    return {'status':'unknown_after_dispatch','dispatch_id':dispatch_id,'code':'verify_receipt_do_not_retry'}
            try:
                audit.log('skill-outcome',result)
                if result.get('status')=='verified' and result.get('kind')=='finish_night':
                    write(self.root/'skill-finished.json',result)
                persisted=lock/'intent.json'
                if persisted.exists():
                    persisted.unlink()
                lock.rmdir()
            except ERRORS:
                return {'status':'unknown_after_dispatch','dispatch_id':dispatch_id,'code':'verify_receipt_do_not_retry'}
            return result|{'dispatch_id':dispatch_id}

    def frozen_after_reservation(self):
        return any((self.root/name).exists() for name in ('STOP.json','skill-finished.json'))


def make_server(settings,root=None):
    run=SkillRun(settings,root)
    server=FastMCP('Pawnshop DSH native skill',instructions=(
        'Local game API adapter, not an agent. Use the pawnshop skill in the current DSH conversation. '
        'Lookup is reference only. Native tools need a separate local one-use grant. '
        'Never repeat an action with an uncertain receipt.'))

    @server.tool(annotations=READ)
    def lookup(query:str,kind:Literal['search','rules','section']='search',
               topic:Literal['shift','restock','trade','night','buyout']='shift')->dict:
        """按需查简中水商规则和本地 Wiki。返回资料和出处，不是现场报价。"""
        if not query.strip() or len(query)>160:
            return {'status':'invalid_query','sources':[]}
        try:
            data=lookup_sources({'op':'lookup','kind':kind,'query':query,'topic':topic},settings,run.game)
        except ERRORS:
            return {'status':'reference_unavailable','sources':[]}
        found=data.get('sources',[])[:4]
        fields=('id','title','kind','excerpt','body','conditions','steps','verification','references','path','line_start','line_end')
        sources=[{k:r[k] for k in fields if k in r} for r in found]
        return {'status':'reference' if sources else 'reference_no_match','sources':sources}

    @server.tool(annotations=CLAIM)
    def observe(lease:str|None=None,activation_code:str|None=None)->dict:
        """读原版状态和单步选项。只有用户提供新档授权码时才用 activation_code 绑定；绑定不写游戏。"""
        return run.observe(lease,activation_code)

    @server.tool(annotations=STEP)
    def act(lease:str,observation_id:str,option_id:str,reason:str)->dict:
        """在已授权独立首日档执行一个刚观察到的原版选项。未知回执冻结，不重试。"""
        return run.act(lease,observation_id,option_id,reason)

    return server


def cli():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    serve=commands.add_parser('serve'); serve.add_argument('--config',required=True,type=Path); serve.add_argument('--live-root',type=Path)
    start=commands.add_parser('arm-new'); start.add_argument('--config',required=True,type=Path)
    start.add_argument('--root',required=True,type=Path); start.add_argument('--game',required=True,type=Path)
    start.add_argument('--confirm-named-test',action='store_true',required=True)
    halt=commands.add_parser('stop'); halt.add_argument('--root',type=Path,required=True)
    args=parser.parse_args()
    if args.command=='stop':
        root=args.root.resolve()
        if not (root/'skill-grant.json').is_file():
            parser.error('not a native skill control root')
        print(stop(root)); return
    settings=Settings.load(args.config.resolve())
    if args.command=='serve':
        make_server(settings,args.live_root.resolve() if args.live_root else None).run(transport='stdio'); return
    if not args.root.is_absolute() or not args.game.is_absolute():
        parser.error('absolute root and game paths required; start the game at the original main menu')
    root=args.root.resolve()
    result=arm(root,settings,args.game,'APIbridge-test-DSH-Skill-'+uuid4().hex[:10],1,0)
    code=secrets.token_urlsafe(24)
    write(root/'skill-grant.json',{'activation_hash':digest(code),'scope':result['scope'],'transport':TRANSPORT})
    print(f"Dedicated QA slot: {result['scope']['slot_id']}\nControl root: {root}\nOne-use activation code: {code}")


if __name__=='__main__':
    cli()
