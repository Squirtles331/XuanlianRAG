import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, realpathSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { test } from 'node:test'
import { cleanupMergedBranch } from './cleanup.mjs'

const repository = { id: 42, default_branch: 'master' }
function merged(ref, sha = 'a'.repeat(40)) {
  return {
    number: 7, merged: true,
    head: { repo: repository, ref, sha },
    base: { repo: repository, ref: 'master' },
  }
}

for (const name of ['master', 'java', 'web', 'python']) {
  test('keeps ' + name, () => {
    assert.equal(cleanupMergedBranch(repository, merged(name), assert.fail), 'Keeping permanent branch')
  })
}

test('rejects unmerged PRs, forks and other targets before using Git', () => {
  const pr = merged('topic')
  for (const change of [
    { merged: false },
    { head: { ...pr.head, repo: { id: 24 } } },
    { head: { ...pr.head, repo: null } },
    { base: { ...pr.base, ref: 'web' } },
    { base: { ...pr.base, repo: { id: 24 } } },
  ]) {
    assert.match(cleanupMergedBranch(repository, { ...pr, ...change }, assert.fail), /^No merged/)
  }
})

test('invalid or incomplete head information cannot trigger deletion', () => {
  assert.throws(() => cleanupMergedBranch(repository, merged('topic', 'bad'), assert.fail), /SHA/)
})

test('propagates a push error if the branch still points to the merged commit', () => {
  const pr = merged('topic')
  assert.throws(() => cleanupMergedBranch(repository, pr, command => {
    if (command === 'push') throw new Error('forbidden')
    return pr.head.sha
  }), /forbidden/)
})

test('Git deletes only the exact tested ref, including when a push races cleanup', t => {
  const parent = realpathSync(tmpdir())
  const dir = mkdtempSync(join(parent, 'xlr-cleanup-test-'))
  t.after(() => {
    assert.equal(dirname(realpathSync(dir)), parent)
    rmSync(dir, { recursive: true, force: true })
  })
  const git = (...args) => execFileSync('git', args, {
    cwd: dir, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'],
  })
  git('init', '--initial-branch=master')
  git('init', '--bare', '--initial-branch=master', 'test-origin.git')
  git('remote', 'add', 'origin', join(dir, 'test-origin.git'))
  const commit = () => {
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
      'commit', '--no-gpg-sign', '--allow-empty', '-m', 'fixture')
    return git('rev-parse', 'HEAD').trim()
  }
  const pr = merged('topic/merged', commit())
  const ref = 'refs/heads/' + pr.head.ref
  git('push', 'origin', 'HEAD:' + ref, 'HEAD:refs/heads/java')
  assert.match(cleanupMergedBranch(repository, pr, git), /^Deleted/)
  assert.equal(git('ls-remote', '--refs', 'origin', ref), '')
  assert.match(cleanupMergedBranch(repository, pr, git), /already deleted/)
  assert.ok(git('ls-remote', '--refs', 'origin', 'refs/heads/java').startsWith(pr.head.sha))

  git('push', 'origin', 'HEAD:' + ref)
  const newer = commit()
  const raced = (...args) => {
    if (args[0] === 'push') git('push', 'origin', 'HEAD:' + ref)
    return git(...args)
  }
  assert.match(cleanupMergedBranch(repository, pr, raced), /advanced/)
  assert.ok(git('ls-remote', '--refs', 'origin', ref).startsWith(newer))
  assert.match(cleanupMergedBranch(repository, pr, git), /advanced/)
})
