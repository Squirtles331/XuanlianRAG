import assert from 'node:assert/strict'
import { test } from 'node:test'
import { mergeVerified } from './policy.mjs'

function fixture() {
  const repository = { id: 1 }
  const head = { sha: 'tested', repo: repository, ref: 'feature/changes' }
  const base = { ref: 'master', sha: 'base' }
  const run = {
    id: 30, event: 'pull_request', path: '.github/workflows/ci.yml', conclusion: 'success',
    head_repository: repository, head_sha: 'tested', pull_requests: [{ number: 9, head, base }],
  }
  const pr = {
    number: 9, state: 'open', draft: false, mergeable: true, mergeable_state: 'clean',
    head: { ...head }, base: { ...base }, requested_reviewers: [], requested_teams: [], changed_files: 1,
  }
  const jobs = ['quality', 'windows-tests', 'supply-chain', 'integration', 'coverage', 'Web CI', 'Java CI']
    .map(name => ({ name, conclusion: 'success' }))
  const files = [{ filename: 'web/frontend/src/App.vue' }]
  const reviews = []
  const writes = []
  async function api(path, body) {
    switch (path) {
      case 'actions/runs/30/jobs?per_page=100': return { total_count: jobs.length, jobs }
      case 'pulls/9/files?per_page=100': return files
      case 'pulls/9/reviews?per_page=100': return reviews
      case 'pulls/9': return pr
      case 'pulls/9/merge':
        writes.push(body)
        return { merged: true, sha: 'merged' }
      default: throw new Error(path)
    }
  }
  const cleanups = []
  return { run, pr, jobs, files, reviews, writes, cleanups, check: (wait = async () => {}) =>
    mergeVerified({ repository, workflow_run: run }, 'base', api, {
      wait, onMerged: merged => cleanups.push(merged),
    }) }
}

test('merges only the tested head after all jobs passed', async () => {
  const item = fixture()
  assert.equal(await item.check(), 'Merged #9 at merged')
  assert.deepEqual(item.writes, [{ sha: 'tested', merge_method: 'merge' }])
  assert.deepEqual(item.cleanups, [{ ...item.pr, merged: true }])
})

test('rechecks a pending merge calculation', async () => {
  const item = fixture()
  item.pr.mergeable = null
  await item.check(async () => { item.pr.mergeable = true })
  assert.equal(item.writes.length, 1)
})

for (const [reason, change] of Object.entries({
  push: ({ run }) => { run.event = 'push' },
  'different workflow': ({ run }) => { run.path = 'other.yml' },
  'failed CI': ({ run }) => { run.conclusion = 'failure' },
  'skipped job': ({ jobs }) => { jobs[1].conclusion = 'skipped' },
  'missing job': ({ jobs }) => jobs.pop(),
  'missing coverage': ({ jobs }) => jobs.splice(jobs.findIndex(job => job.name === 'coverage'), 1),
  'missing supply-chain': ({ jobs }) => jobs.splice(jobs.findIndex(job => job.name === 'supply-chain'), 1),
  'missing windows-tests': ({ jobs }) => jobs.splice(jobs.findIndex(job => job.name === 'windows-tests'), 1),
  'ambiguous PR': ({ run }) => run.pull_requests.push({ number: 10 }),
  fork: ({ pr }) => { pr.head.repo = { id: 2 } },
  draft: ({ pr }) => { pr.draft = true },
  closed: ({ pr }) => { pr.state = 'closed' },
  retargeted: ({ pr }) => { pr.base.ref = 'dev' },
  'new head': ({ pr }) => { pr.head.sha = 'later' },
  'new master': ({ pr }) => { pr.base.sha = 'later' },
  conflict: ({ pr }) => { pr.mergeable = false },
  unknown: ({ pr }) => { pr.mergeable = null },
  'other checks failing': ({ pr }) => { pr.mergeable_state = 'unstable' },
  blocked: ({ pr }) => { pr.mergeable_state = 'blocked' },
  'changes requested': ({ reviews }) => reviews.push({ user: { id: 2 }, state: 'CHANGES_REQUESTED' }),
  'pending review': ({ pr }) => pr.requested_reviewers.push({ id: 2 }),
  'partial file list': ({ pr }) => { pr.changed_files++ },
  workflow: ({ files }) => { files[0].filename = '.github/workflows/ci.yml' },
  migration: ({ files }) => { files[0].filename = 'migrations/versions/new.py' },
  registry: ({ files }) => { files[0].filename = 'PrivateRegistry.java' },
  'renamed contract': ({ files }) => { files[0].previous_filename = 'src/contracts/identity.py' },
  'Python migration': ({ files }) => { files[0].filename = 'python/migrations/versions/new.py' },
  'Python contract': ({ files }) => { files[0].filename = 'python/src/industrial_ai/contracts/document.py' },
  'Java API contract': ({ files }) => { files[0].filename = 'java/openapi.yaml' },
  'moved legacy API contract': ({ files }) => { files[0].previous_filename = 'services/java/openapi.yaml' },
})) {
  test('holds PR: ' + reason, async () => {
    const item = fixture()
    change(item)
    await item.check()
    assert.deepEqual(item.writes, [])
    assert.deepEqual(item.cleanups, [])
  })
}
