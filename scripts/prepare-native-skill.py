"""Prepare a filesystem skill and a DSH built-in MCP overlay; does not run or arm the game."""
import argparse
import json
from pathlib import Path


REPO=Path(__file__).resolve().parents[1]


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
    source=(REPO/'native-skill'/'pawnshop'/'SKILL.md').read_bytes()
    destination=skill_dir/'pawnshop'/'SKILL.md'
    if overlay.exists():
        raise ValueError('overlay already exists; it will not be replaced')
    if destination.exists() and destination.read_bytes()!=source:
        raise ValueError('a different pawnshop skill is already installed; it will not be replaced')
    args=['-I','-X','utf8',str(REPO/'bridge'/'skill_mcp.py'),'serve','--config',str(config)]
    if live_root:
        args += ['--live-root',str(live_root)]
    rows=[{'insert':[{'id':'pawnshop-native-mcp','name':'@deepseek-ai/dsh-mcp-client',
           'config':{'transport':'stdio','serverName':'pawnshop','command':str(python),'args':args,
                     'cwd':str(REPO),'toolCallTimeoutMs':120000,'failOnStartupError':True}}]}]
    if qa_default_model:
        rows.append({'id':'skill-filesystem','config':{'includeDefaultRoots':False,'customSkillDirs':[str(skill_dir)]}})
        rows.extend([{'id':'authorization','disabled':False},{'id':'credentials','disabled':False},{'id':'deepseek-account','disabled':False}])
        rows.append({'id':'agent-default-model','config':json.loads((REPO/'reference'/'model-route.json').read_text(encoding='utf-8'))})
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
