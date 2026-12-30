import { setTimeout as sleep } from 'node:timers/promises'

const gates = ['quality', 'windows-tests', 'supply-chain', 'integration', 'coverage', 'Web CI', 'Java CI']
// 共享契约、迁移和注册表须先评审。门禁本身及冻结文件只能人工合并。
const manual = [
  /(^|\/)(\.github|specs|contracts?|migrations?)(\/|\.|$)/i,
  /^(services\/)?java\/openapi\.yaml$/i,
  /registry/i,
  /^(AGENTS\.md|PACKAGE_MANIFEST\.sha256)$/i,
  /^execution\/(EXECUTION_GRAPH\.json|EXECUTION_RULES\.md|REQUIREMENTS\.json|TEST_CASES\.json)$/i,
]

export async function mergeVerified({ repository, workflow_run: run }, master, api, { wait = sleep, onMerged } = {}) {
  if (run.event !== 'pull_request' || run.path !== '.github/workflows/ci.yml' ||
      run.conclusion !== 'success' || run.head_repository?.id !== repository.id ||
      run.pull_requests.length !== 1) return 'No single verified PR'

  const [tested] = run.pull_requests
  if (tested.base.ref !== 'master' || tested.base.sha !== master ||
      tested.head.sha !== run.head_sha || tested.head.repo.id !== repository.id) {
    return 'CI ran on another revision or repository'
  }

  const path = 'pulls/' + tested.number
  const jobs = await api('actions/runs/' + run.id + '/jobs?per_page=100')
  if (jobs.jobs.length !== jobs.total_count ||
      !gates.every(name => jobs.jobs.some(job => job.name === name)) ||
      jobs.jobs.some(job => job.conclusion !== 'success')) {
    return 'Incomplete CI checks'
  }

  const files = await api(path + '/files?per_page=100', 'pages')
  const paths = files.flatMap(file => [file.filename, file.previous_filename].filter(Boolean))
  if (paths.some(name => manual.some(pattern => pattern.test(name)))) {
    return 'Manual review required for protected paths'
  }

  // 评论不会撤销同一评审人的修改请求，只有新的评审结论才能解除阻塞。
  const pending = new Set()
  for (const review of await api(path + '/reviews?per_page=100', 'pages')) {
    if (review.state === 'CHANGES_REQUESTED') pending.add(review.user.id)
    if (review.state === 'APPROVED') pending.delete(review.user.id)
  }
  if (pending.size) return 'Changes requested'

  // 重新读取实时状态，避免使用已过期的检查结果；合并 API 再原子校验源提交。
  let pr = await api(path)
  for (let retry = 0; retry < 12; retry++) {
    if (pr.mergeable !== null && !['unknown', 'unstable'].includes(pr.mergeable_state)) break
    await wait(5000)
    pr = await api(path)
  }
  if (pr.state !== 'open' || pr.draft || pr.base.ref !== 'master' ||
      pr.base.sha !== master || pr.head.repo?.id !== repository.id ||
      pr.head.sha !== run.head_sha || pr.changed_files !== files.length ||
      pr.requested_reviewers.length || pr.requested_teams.length ||
      pr.mergeable !== true || pr.mergeable_state !== 'clean') {
    return 'PR changed, not ready, or awaiting review'
  }

  const result = await api(path + '/merge', { sha: run.head_sha, merge_method: 'merge' })
  if (result.merged !== true) throw new Error('GitHub did not merge the tested revision')
  // 内置令牌合并 PR 后不依赖新的 closed 事件，在当前作业直接清理。
  onMerged?.({ ...pr, merged: result.merged })
  return 'Merged #' + pr.number + ' at ' + result.sha
}
