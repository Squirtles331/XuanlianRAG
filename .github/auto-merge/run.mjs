import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { mergeVerified } from './policy.mjs'
import { cleanupMergedBranch } from './cleanup.mjs'

const event = JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, 'utf8'))
const root = 'repos/' + process.env.GITHUB_REPOSITORY + '/'

// 不把分支名、文件名或 PR 文本插入 shell。分页失败或返回非 JSON 时终止。
function api(path, mode) {
  const args = ['api', root + path]
  if (mode === 'pages') args.push('--paginate', '--slurp')
  if (mode?.sha) args.push('--method', 'PUT', '--input', '-')
  const result = JSON.parse(execFileSync('gh', args, {
    input: mode?.sha ? JSON.stringify(mode) : undefined,
    maxBuffer: 16 * 1024 * 1024,
    encoding: 'utf8',
  }))
  return mode === 'pages' ? result.flat() : result
}

function onMerged(pr) {
  console.log(cleanupMergedBranch(event.repository, pr))
}

if (process.env.GITHUB_EVENT_NAME === 'pull_request_target' && event.action === 'closed') {
  onMerged(event.pull_request)
} else if (process.env.GITHUB_EVENT_NAME === 'workflow_run') {
  console.log(await mergeVerified(event, process.env.GITHUB_SHA, api, { onMerged }))
}
