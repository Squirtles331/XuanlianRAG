import { execFileSync } from 'node:child_process'

const permanent = new Set(['master', 'java', 'web', 'python'])

// 只给当前 Git 命令提供认证，分支名始终作为独立参数传递。
function git(...args) {
  return execFileSync('git', [
    '-c', 'credential.helper=',
    '-c', 'credential.https://github.com.helper=!gh auth git-credential',
    ...args,
  ], { encoding: 'utf8', env: { ...process.env, GIT_TERMINAL_PROMPT: '0' } })
}

export function cleanupMergedBranch(repository, pr, run = git) {
  if (!repository?.id || pr?.merged !== true || pr.base?.ref !== 'master' ||
      pr.base.repo?.id !== repository.id || pr.head?.repo?.id !== repository.id) {
    return 'No merged local PR into master'
  }
  const { ref: name, sha } = pr.head
  if (!name || permanent.has(name.toLowerCase()) || name === repository.default_branch) {
    return 'Keeping permanent branch'
  }
  if (!/^[0-9a-f]{40}$/.test(sha)) throw new Error('Invalid merged head SHA')

  const ref = 'refs/heads/' + name
  run('check-ref-format', ref)
  const current = () => run('ls-remote', '--refs', 'origin', ref).trim().split(/\s/)[0]
  if (current() !== sha) return 'Branch already deleted or advanced'

  // 在服务端以合并时的 SHA 为条件删除。即使查询和推送之间有新提交，也不删除它。
  try {
    run('push', '--force-with-lease=' + ref + ':' + sha, 'origin', ':' + ref)
  } catch (error) {
    if (current() !== sha) return 'Branch already deleted or advanced'
    throw error
  }
  return 'Deleted merged temporary branch for PR #' + pr.number
}
