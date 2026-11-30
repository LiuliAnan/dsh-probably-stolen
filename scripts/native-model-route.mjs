import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { resolve } from 'node:path'

export const nativeModel = Object.freeze(JSON.parse(readFileSync(new URL('../reference/native-model-route.json', import.meta.url), 'utf8')))

// Fresh shipped Headless profiles don't inherit locally configured providers.
// Apply the existing local patch in place before the pawnshop overlay. Do not
// copy credentials, vendor endpoints, or other local settings into the repo.
export function headlessProviderPatch(env = process.env) {
  const path = resolve(env.DSH_HOME || resolve(homedir(), '.dsh'), 'profiles', 'headless', 'cordis.patch.yml')
  assert(existsSync(path), 'Configure the requested model in the local DSH Headless profile first (no official fallback)')
  return path
}

export function assertNativeModelRegistered(result) {
  assert.equal(result.status, 0, 'Could not prepare the isolated DSH Headless profile')
  // Inspect the rendered provider block without printing any of the local config.
  const lines = (result.stdout ?? '').split(/\r?\n/)
  const start = lines.findIndex(line => line.trim() === `${nativeModel.provider}:`)
  const indent = line => line.length - line.trimStart().length
  const providerIndent = start < 0 ? 0 : indent(lines[start])
  let found = false
  for (let i = start + 1; start >= 0 && i < lines.length; i++) {
    if (!lines[i].trim() || lines[i].trimStart().startsWith('#')) continue
    if (indent(lines[i]) <= providerIndent) break
    if (lines[i].trim() === `id: ${nativeModel.model}`) { found = true; break }
  }
  assert(found, `DSH Headless does not register ${nativeModel.provider}/${nativeModel.model}; no official fallback`)
}
