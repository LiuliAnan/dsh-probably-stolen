"""Real stdio handshake, tools and retrieval test. No game mutation in either mode."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

QUESTIONS = [
    ('现金买断 房东 获取房契','ending-and-buyout'),
    ('红魔鬼酿酒厂 订货 8815 冷却','joe-wild-starter-kits'),
    ('交租 宽限 欠租 409','ending-and-buyout'),
    ('营业许可证 捐赠 1500','ending-and-buyout'),
    ('顾客预算 种类多样 超过预算','customer-requests'),
    ('水商 开局 存款 微型净水器','water-merchant'),
    ('管道畅通 存款 开局特性','starting-traits'),
    ('瓶子与容器 两件物品都要属于你 倒水','bottles-and-containers'),
    ('水瓶打印机 小瓶 电源 输出','bottles-and-containers'),
    ('杰克逊 水质扫描仪 水资源交易 净水设备','jackson'),
    ('清洁服务 店铺吸引力','janitorial-service'),
    ('展示柜 吸引力 100','display-case-and-customers'),
    ('料斗 保留 液体','hoppers'),
    ('浑浊水 净水器 99.01','water-purifier'),
    ('侦测 假烟 海明威 防伪标','hemingway-cigarette-authenticity-handbook'),
    ('夜间保险 账单 睡前','theft-insurance-and-alarms'),
    ('卢 原装物品 玩具箱','lou'),
    ('市场委托 剩余1天','marketplace-requests'),
    ('放射性废料 怎么扔 垃圾倾倒场 乔治奥返还','radioactive-waste'),
]

async def smoke(config, require_live, require_live_run):
    env = dict(os.environ) | {'PAWNSHOP_CONFIG':str(config.resolve()),'PYTHONUTF8':'1'}
    params = StdioServerParameters(command=sys.executable,args=['-m','pawnshop_mcp.server'],env=env)
    async with stdio_client(params) as (read,write), ClientSession(read,write) as client:
        result=await client.initialize()
        tools=(await client.list_tools()).tools
        assert {tool.name for tool in tools} == {'kb_search','kb_get','game_observe','game_plan','route_rules','water_appearance','water_memory'}
        assert all(tool.annotations.readOnlyHint for tool in tools)
        async def invoke(name,args=None):
            call = await client.call_tool(name,args or {})
            assert not call.isError, call.content
            return call.structuredContent or json.loads(call.content[0].text)
        evaluation=[]
        for query,expected in QUESTIONS:
            hits=(await invoke('kb_search',{'query':query,'limit':5}))['results']
            assert hits and all(row['authority']=='community_wiki_not_live_state' and row['line_start']<=row['line_end'] for row in hits)
            rank=next((i for i,row in enumerate(hits,1) if row['slug'].endswith('/'+expected)),None)
            assert rank is not None, (query,expected)
            evidence=(await invoke('kb_get',{'chunk_id':hits[rank-1]['id']}))['result']
            assert evidence['source'] and evidence['sha256']==hits[rank-1]['sha256']
            evaluation.append({'query':query,'expected_page':expected,'rank':rank})
        assert {r['id'] for r in (await invoke('route_rules'))['cards']} == {f'BUY-{i:02}' for i in range(1,9)} | {f'WATER-{i:02}' for i in range(1,7)}
        prompts=await client.list_prompts()
        assert {p.name for p in prompts.prompts}=={'water_merchant'}
        guide_uri = 'pawnshop://guides/steam-water-trading'
        assert guide_uri in {str(r.uri) for r in (await client.list_resources()).resources}
        guide = (await client.read_resource(guide_uri)).contents[0].text
        assert '3828856121' in guide and '98.00%' in guide and 'Hydroreed' in guide
        prompt=await client.get_prompt('water_merchant')
        assert len(prompt.messages)==1
        text=prompt.messages[0].content.text
        assert all(x in text for x in ('game_plan','SQLite','顾客带瓶','前后柜台','inventory','containers',
                                       '水瓶打印机','未核实','state_version','不得重发','杂货周转'))
        water=await invoke('game_plan',{'route':'water_merchant'})
        assert water['mode']=='dry_run' and water['route']=='water_merchant'
        assert {r['id'] for r in water['reference_cards']}=={f'WATER-{i:02}' for i in range(1,7)}
        assert water['knowledge']['status']=='retrieved', water['knowledge']
        assert {r['card_id'] for r in water['knowledge']['excerpts']}=={f'WATER-{i:02}' for i in range(1,7)}
        assert {'zh-hans/wiki/water-merchant:36-51','zh-hans/wiki/bottles-and-containers:133-153',
                'zh-hans/guides/water-purification:73-78','zh-hans/guides/customer-requests:18-20',
                'zh-hans/wiki/items-prices:224-261'} <= {r['id'] for r in water['knowledge']['excerpts']}
        assert all(r['sha256'] and r['source'] and r['authority']=='community_wiki_not_live_state'
                   for r in water['knowledge']['excerpts'])
        rejected=await client.call_tool('game_observe',{'resource':'action.execute'})
        assert rejected.isError
        heartbeat=await invoke('game_observe',{'resource':'heartbeat'})
        capabilities=None
        run=None
        visible=None
        if require_live or require_live_run:
            assert heartbeat['available'], heartbeat
            capabilities=await invoke('game_observe',{'resource':'capabilities'})
            assert capabilities['available'] and 'business.inspect' in capabilities['data']['operations'], capabilities
        if require_live_run:
            run=await invoke('game_observe',{'resource':'run'})
            assert run['available'] and 'day_counter' in run['data'],run
            inventory=await invoke('game_observe',{'resource':'inventory'})
            containers=await invoke('game_observe',{'resource':'containers'})
            for observation, source in ((inventory,'items'),(containers,'containers')):
                assert observation['available'] and observation['identity']==run['identity'],observation
                native=observation['data']
                assert native['resource']==source and native['complete'] and native['total']==len(native['data']),native
            assert inventory['data']['identity_scope']==containers['data']['identity_scope']
            visible={'items':inventory['data']['total'],'containers':containers['data']['total']}
            plan=await invoke('game_plan')
            assert plan['mode']=='dry_run' and plan['status']!='paused', plan
            if run['data']['start_scenario_id']=='water_merchant':
                assert water['live_profile_matches'], water
                assert water['status'] in {'water_route_review','rent_priority','rent_shortfall'}, water
                if water['status'] != 'water_route_review':
                    assert water['cash'] < water['reserve_rent'] or water['rent_days_remaining'] <= 1, water
        return {'protocol':result.protocolVersion, 'tools':len(tools),'retrieval_hit_at_5':len(evaluation),
                'retrieval_hit_at_1':sum(q['rank']==1 for q in evaluation),'queries':evaluation,
                'prompt':'water_merchant', 'water_plan':{'status':water['status'],'knowledge':water['knowledge']['status'],
                'chunks':[r['id'] for r in water['knowledge']['excerpts']], 'live_profile_matches':water['live_profile_matches']},
                'heartbeat':heartbeat, 'capability_count':len(capabilities['data']['operations']) if capabilities else None,
                'run':run, 'visible':visible, 'dry_plan':{'status':plan['status'],'cash':plan['cash'],'day':plan['day']} if run else None}

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('config',type=Path)
    p.add_argument('--require-live',action='store_true'); p.add_argument('--require-live-run',action='store_true')
    opt=p.parse_args()
    print(json.dumps(asyncio.run(smoke(opt.config,opt.require_live,opt.require_live_run)),ensure_ascii=False,indent=2))
