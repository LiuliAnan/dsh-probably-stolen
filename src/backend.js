import { spawn } from 'node:child_process'
import { resolve, isAbsolute } from 'node:path'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

export const root = fileURLToPath(new URL('../', import.meta.url))
const sidecar = fileURLToPath(new URL('../bridge/observe.py', import.meta.url))

export function locate(env = process.env) {
  const config = env.PAWNSHOP_DSH_CONFIG || env.PAWNSHOP_CONFIG || ''
  const python = env.PAWNSHOP_DSH_PYTHON || ''
  return { config, python, skills: resolve(root, 'skills') }
}

export function createBackend(paths) {
  return (request, signal) => new Promise((resolveResult) => {
    if (!isAbsolute(paths.python) || !existsSync(paths.python)) return resolveResult({ok:false,error:'python_not_configured'})
    if (!isAbsolute(paths.config) || !existsSync(paths.config)) return resolveResult({ok:false,error:'config_not_found'})
    if (signal?.aborted) return resolveResult({ok:false,error:'request_cancelled'})
    const nativeStep=request.op==='model_live_act'
    const writes=nativeStep||['keeper_execute','keeper_operator_day'].includes(request.op)
    const timeout = request.op.startsWith('model_live_') ? (nativeStep?105_000:45_000) : request.op === 'keeper_operator_day' ? 720_000 : request.op === 'keeper_execute' ? 240_000 : request.op === 'round' ? 70_000 : request.op === 'bridge_read' ? 35_000 : 12_000
    // Do not inherit model credentials, PYTHONPATH or workspace-driven interpreter settings.
    const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => /^(SYSTEMROOT|WINDIR|SYSTEMDRIVE|USERPROFILE|LOCALAPPDATA|APPDATA|PATH|TEMP|TMP|HOME|LANG)$/i.test(k)))
    const child = spawn(paths.python, ['-I','-X','utf8',sidecar,paths.config,paths.control], {windowsHide:true, cwd:root,env,stdio:['pipe','pipe','ignore']})
    let data = [], bytes = 0, completed = false
    const finish = (value) => { if(completed)return; completed=true; clearTimeout(timer); signal?.removeEventListener('abort', abort); resolveResult(value) }
    const stop = (error) => { if(!nativeStep)child.kill();else child.unref(); finish({ok:false,error,...(writes?{followup:'check_keeper_state_do_not_retry'}:{})}) }
    const abort = () => stop('request_cancelled')
    const timer = setTimeout(()=>stop('backend_timeout'),timeout)
    if(!nativeStep)signal?.addEventListener('abort',abort,{once:true})
    if(!nativeStep&&signal?.aborted) abort()
    child.on('error',()=>finish({ok:false,error:'backend_spawn_failed'}))
    child.stdin.on('error',()=>{})
    child.stdout.on('data', (buf) => {bytes+=buf.length; if(bytes>512*1024)stop('backend_response_too_large');else data.push(buf)})
    child.on('close', (code) => {
      if (completed)return
      if (code !== 0) return finish({ok:false,error:'backend_exit_failed'})
      try { const result=JSON.parse(Buffer.concat(data).toString('utf8')); if(typeof result?.ok!=='boolean')throw Error(); finish(result) }
      catch { finish({ok:false,error:'backend_response_invalid'}) }
    })
    child.stdin.end(JSON.stringify(request))
  })
}
