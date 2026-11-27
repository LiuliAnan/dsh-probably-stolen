"""Route-owned visit interludes using only the original, visible business UI."""
import time

from pawnshop_mcp.shift import Review

WATCH_SECONDS = 4
JOE = '乔·王尔德'
INSPECTOR = '治安部盘查员'
ACCEPT_INSPECTION = '[接受盘查。]'


def wild_intro(t):
    return (t.get('customer_name') == JOE and t.get('intent') == 'DIALOGUE'
            and t.get('arrived') is True and t.get('greeting_started') is True
            and not t.get('dialogue_active')
            and any('来看看我为你准备的东西吧' in line for line in t.get('observed_customer_speech', ())))


def untouched_water_network(panel, cash):
    """Do not close another popup, a player-selected offer, or an unfinished purchase."""
    if (panel.get('available') is not True
            or panel.get('source') != 'current_native_network_tab_slots_and_selected_detail'
            or type(cash) is not int or panel.get('cash') != cash
            or type(panel.get('favor')) is not int or panel['favor'] < 0
            or panel.get('quote_id') is not None or panel.get('quote') is not None
            or panel.get('phone', {}).get('open') is not False
            or panel.get('selected', {}).get('upgrade_id') is not None
            or panel.get('selected', {}).get('can_purchase') is not False):
        return False
    rows = [r for r in panel.get('upgrades', ()) if r.get('upgrade_id') == 'WATER_TRADER']
    return len(rows) == 1 and rows[0].get('unlocked') is True


def inspection_context(t):
    return (t.get('customer_name')==INSPECTOR and t.get('intent')=='INSPECTION'
            and t.get('arrived') is True and t.get('greeting_started') is True
            and not t.get('dialogue_active') and not t.get('readiness',{}).get('negotiation_open')
            and any('打开货舱门，然后退一边去' in line for line in t.get('observed_customer_speech', ())))


def inspection_accept_only(action, all_actions):
    visible=[a for a in all_actions if a['id'].startswith('button:') and a.get('input')=='click'
             and a.get('label','').startswith('[')]
    return action.get('label')==ACCEPT_INSPECTION and visible==[action]


class GuestFlow:
    def cooperate_inspection(self, t, choices):
        if (not inspection_context(t) or len(choices)!=1 or choices[0].get('label')!=ACCEPT_INSPECTION):
            return False
        identity=t.get('customer_id')
        before=self.read('shop.ledger')
        if not identity or before.get('available') is not True or before.get('actual_cash')!=t.get('cash'):
            raise Review('inspection_wallet_or_customer_unverified')
        fresh=self.trade()
        if (not inspection_context(fresh) or fresh.get('customer_id')!=identity or fresh.get('cash')!=t.get('cash')):
            raise Review('inspection_changed_before_consent')
        surface,button=self.stable_choice(inspection_accept_only,'sole_native_inspection_consent_not_stable')
        self.customer_plan(fresh,'cooperate_with_inspection','sole_original_accept_option_no_bribe_or_other_commitment')
        self.click(surface,button,lambda:not any(a['id']==button['id'] for a in self.state('actions')['data']))
        self.stage('native_inspection_consent_verified',day=self.day,customer_id=identity,action_id=button['id'])
        return True

    def watch_guest(self, phase, t, row=None):
        if self.plan.get('pace') != 'watch':
            return False
        ident = t['customer_id']
        key = (ident,phase)
        seen = getattr(self,'_watch_seen',set())
        if key in seen:
            return False
        self._watch_seen = seen
        seen.add(key)
        row = row or self.guest(t) or {}
        decisions = [{k:d[k] for k in ('decision','reason','grade','quote','cap') if k in d}
                     for d in row.get('decisions', ()) if d['decision'] != 'assess_dialogue_and_counter'][-5:]
        self.audit.log('keeper-watch',{'day':self.day,'phase':phase,'name':t.get('customer_name'),
                       'intent':t.get('intent'),'dialogue':row.get('dialogue', [])[-4:],
                       'decisions':decisions,'ends_at_ms':int((time.time()+WATCH_SECONDS)*1000)})
        deadline = time.monotonic()+WATCH_SECONDS
        while (remaining := deadline-time.monotonic())>0:
            self.guard()  # stop, identity and original session still checked during the wait
            time.sleep(min(.25,remaining))
        self.guard()
        return True

    def service_customer_interlude(self, t, *, purchases, has_advance, choices):
        if not t.get('arrived') or has_advance or t.get('dialogue_active'):
            return False
        if not choices and not t.get('can_dismiss'):
            return False
        if not choices and wild_intro(t) and t.get('readiness',{}).get('dialogue_flow_pending'):
            # Native dialogue text can settle before the scheduled network UI
            # opens. Let Shift's bounded native wait run; do not quote, dismiss
            # or turn this intermediate frame into a permanent review lock.
            return False
        if self.watch_guest('ready',t):
            return True  # discard the old observation before dispatching anything
        ident = t['customer_id']
        if choices or not wild_intro(t) or getattr(self,'_closed_wild_intro',None)==ident:
            return False
        panel = self.read('network.inspect')
        if (panel.get('available') is False and panel.get('reason')=='open_native_network_UI'
                and panel.get('phone',{}).get('open') is False):
            # The pending bit may clear before the native camera/window opens.
            # The enclosing shift's original deadline remains in force.
            if getattr(self,'_waiting_wild_intro',None)!=ident:
                self._waiting_wild_intro=ident
                self.stage('wild_intro_waiting_for_native_network_window',day=self.day,customer_id=ident)
            return False
        if not untouched_water_network(panel,t.get('cash')):
            raise Review('wild_intro_network_unavailable_selected_or_water_trade_not_unlocked')
        # No purchase is authorized in this branch. Revalidate both views after
        # reading the original panel; no coordinate clicks or hidden menu data.
        fresh = self.trade()
        if (not wild_intro(fresh) or fresh.get('readiness',{}).get('dialogue_flow_pending')
                or fresh.get('customer_id')!=ident or fresh.get('cash')!=t['cash']
                or self.read('network.inspect') != panel):
            raise Review('wild_intro_network_changed_before_close')
        self.customer_plan(fresh,'close_network_without_purchase','water_trade_already_unlocked_and_no_authorized_network_spend',
                           visible_favor=panel['favor'])
        def closed():
            current = self.read('network.inspect')
            return current.get('available') is False and current.get('reason') == 'open_native_network_UI'
        reply = self.change('network.close',{},closed)
        after = self.trade()
        if (reply.get('closed') is not True or reply.get('quote_cancelled') is not True
                or after.get('cash') != t['cash'] or after.get('store_state') != t.get('store_state')
                or after.get('customer_id') not in (ident,None)):
            raise Review('wild_intro_network_close_or_wallet_unverified')
        self._closed_wild_intro = ident
        self.stage('wild_intro_network_closed_no_purchase',day=self.day,customer_id=ident,
                   cash_before=t['cash'],cash_after=after['cash'],favor_seen=panel['favor'])
        return True

    def may_finish_dialogue_visit(self, t):
        return (getattr(self,'_closed_wild_intro',None) is not None
                and getattr(self,'_closed_wild_intro',None)==t.get('customer_id')
                and wild_intro(t) and not t.get('goods')
                and not t.get('readiness',{}).get('negotiation_open')) or super().may_finish_dialogue_visit(t)
