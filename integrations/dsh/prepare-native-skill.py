"""Prepare a filesystem skill and a DSH built-in MCP overlay; does not run or arm the game."""
import argparse
import json
from pathlib import Path


HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
# Only the isolated pawnshop session: keep the host agent, filesystem skill,
# MCP and session journal. Unused generic tools cost input even if never called.
QA_DISABLED=('session-log-deepseek','session-title-llm','tool-bash','tool-pwsh','tool-fs','tool-fs-search',
    'tool-subagent','tool-subagent-control','tool-subagent-fork','tool-agent-team','tool-plugin-manager',
    'tool-workflow','tool-web','tool-jobs','tool-goal','tool-todo','mcp-resources')
# The DSH compactor may summarize the user-role skill invocation itself. Keep a
# small fixed contract in the system message, not a second copy of the skill.
QA_CORE=(
    '水商会话常驻规则：你在当前 DSH 会话玩深空当铺，只用 pawnshop MCP，经营决策由你做。'
    '未经用户明确新档授权与一次性绑定不得操作。不要向用户复述授权码或租约。'
    '以最新现场和本件原版证据为准：旧会话摘要不是报价、授权或票据；不确定就观察或按需查接口/攻略。'
    '每次只选一个当前 option_id，优先用回执附带的新票据；未知回执、停止或授权到期立即停，不重发。'
    '问候后逐件评估进货，估值不当实价，颜色及标签不当实测；考虑净化和杂货周转，不浪费试纸。'
    '离客前清柜，关店核账清洁；不要让摘要替代真实回执。只记录简短可核对的公开决策理由。')


def absolute(value):
    path=Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError('use an absolute path')
    return path.resolve()


def prepare(python,config,skill_dir,overlay,live_root=None,qa_default_model=False):
    if not python.is_file() or not config.is_file():
        raise ValueError('Python executable or MCP configuration not found')
    if live_root and not (live_root/'skill-grant.json').is_file():
        raise ValueError('provide a correctly armed Skill control root, not a standalone plugin run')
    source=(REPO/'skills'/'pawnshop'/'SKILL.md').read_text(encoding='utf-8')
    # Explicit /pawnshop invocation is a host feature, not part of the shared skill.
    front, body=source[4:].split('\n---\n', 1)
    source=('---\n'+front+'\ndisable-model-invocation: true\nuser-invocable: true\n---\n'+body).encode('utf-8')
    destination=skill_dir/'pawnshop'/'SKILL.md'
    if overlay.exists():
        raise ValueError('overlay already exists; it will not be replaced')
    if destination.exists() and destination.read_bytes()!=source:
        raise ValueError('a different pawnshop skill is already installed; it will not be replaced')
    args=['-I','-X','utf8','-m','pawnshop_skill_mcp.skill_mcp','serve','--config',str(config)]
    # Keep an existing checkout-local index usable for older DSH configs. New
    # configs can select both runtime paths without any host override.
    raw=json.loads(config.read_text(encoding='utf-8-sig'))
    for key, flag, path in (('rag_index','--rag-index',REPO/'.local'/'rag'/'index.sqlite'),
                            ('rag_model_cache','--rag-model-cache',REPO/'.local'/'rag-model')):
        if not raw.get(key) and path.exists():
            args += [flag,str(path)]
    if live_root:
        args += ['--live-root',str(live_root)]
    rows=[{'insert':[{'id':'pawnshop-native-mcp','name':'@deepseek-ai/dsh-mcp-client',
           'config':{'transport':'stdio','serverName':'pawnshop','command':str(python),'args':args,
                     'cwd':str(REPO),'toolCallTimeoutMs':120000,'failOnStartupError':True}}]}]
    if qa_default_model:
        rows.append({'id':'skill-filesystem','config':{'includeDefaultRoots':False,'customSkillDirs':[str(skill_dir)]}})
        rows.append({'id':'credentials','disabled':False})
        rows.extend({'id':name,'disabled':True} for name in ('deepseek-account','llm-deepseek-account','llm-deepseek'))
        model=json.loads((HERE/'model-route.json').read_text(encoding='utf-8'))
        rows.append({'id':'agent-default-model','config':model})
        rows.append({'id':'system-prompt','config':{'personaSuffix':QA_CORE}})
        # DSH's own between-step compactor. Route its summary explicitly too:
        # do not let a budget optimization accidentally call the official model.
        rows.append({'id':'compaction-basic','disabled':False,'config':{'auto':True,'modelPolicies':[
            model|{'thresholdRatio':0.075,'retainTokens':24_000,'maxTokens':4096,
                   'summarizationProvider':model['provider'],'summarizationModel':model['model']}]}})
        rows.extend({'id':name,'disabled':True} for name in QA_DISABLED)
    destination.parent.mkdir(parents=True,exist_ok=True)
    if not destination.exists():
        with destination.open('xb') as f:
            f.write(source)
    with overlay.open('x',encoding='utf-8') as f:
        json.dump(rows,f,ensure_ascii=False,indent=2)
    return {'skill':str(destination),'overlay':str(overlay),'mode':'named_qa' if live_root else 'reference_only'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for option in ('python','config','skill-dir','overlay'):
        parser.add_argument('--'+option,type=absolute,required=True)
    parser.add_argument('--live-root',type=absolute)
    parser.add_argument('--qa-default-model',action='store_true',help='Set the model only in this generated overlay (isolated tests)')
    args=parser.parse_args()
    try:
        result=prepare(args.python,args.config,args.skill_dir,args.overlay,args.live_root,args.qa_default_model)
    except (OSError,ValueError) as error:
        parser.exit(2,str(error)+'\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()
