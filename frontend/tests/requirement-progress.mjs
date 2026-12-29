// Node 22.18+ or node --experimental-strip-types --test tests/requirement-progress.mjs
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { nextRequirementStep as next } from '../src/requirementProgress.ts'

const requirement = {
  id: 1, code: 'REQ-1', title: 'First', status: 'active',
  case_count: 0, current_active_case_ids: [], needs_review: false,
}
const current = { ...requirement, case_count: 1, current_active_case_ids: [10] }
const linked = { id: 10, code: 'TC-1', title: 'Case', kind: 'api', status: 'active', last_status: '', has_code: false, current_script_state: 'missing', current_run_status: '' }

test('unknown metadata, a partial case list or empty data cannot imply readiness', () => {
  assert.equal(next([], []), null)
  assert.equal(next([{ ...current, needs_review: undefined }], [linked]), null)
  assert.equal(next([current], []), null)
  assert.equal(next([current], [{ ...linked, status: 'disabled' }]), null)
})

test('only active requirements influence the review and creation queues', () => {
  const archived = { ...requirement, id: 3, status: 'archived', needs_review: true }
  const pending = { ...current, id: 2, needs_review: true }
  assert.equal(next([archived], []).action, 'archive')
  assert.equal(next([archived, requirement, pending], []).action, 'review')
  assert.deepEqual(next([archived, requirement, pending], []).targets, [pending])
  assert.equal(next([archived, requirement], []).action, 'create')
  assert.equal(next([{ ...requirement, case_count: 4 }], []).action, 'links')
})

test('only the current related cases affect script preparation and execution guidance', () => {
  const unrelated = { ...linked, id: 11, last_status: 'failed' }
  const ready = { ...linked, has_code: true, current_script_state: 'ready' }
  assert.equal(next([current], [linked, unrelated]).action, 'script')
  assert.equal(next([current], [{ ...linked, kind: 'app' }]).action, 'platform')
  assert.equal(next([current], [ready, unrelated]).action, 'plan')
  for (const last_status of ['failed', 'error']) {
    assert.equal(next([current], [{ ...ready, last_status, current_run_status: last_status }]).action, 'report')
  }
  const seen = { ...ready, last_status: 'passed', current_run_status: 'passed' }
  assert.equal(next([current], [seen]).action, 'report')
  const another = { ...ready, id: 12 }
  assert.equal(next([{ ...current, current_active_case_ids: [10, 12] }], [seen, another]).action, 'plan')
  assert.deepEqual(next([current, { ...current, id: 5 }], [linked]).targets, [linked])
})

test('historical scripts and execution records are not current-version readiness', () => {
  const oldPass = { ...linked, has_code: true, last_status: 'passed', current_script_state: 'review' }
  assert.equal(next([current], [oldPass]).action, 'script')
  const updated = { ...oldPass, current_script_state: 'ready' }
  assert.equal(next([current], [updated]).action, 'plan')
  assert.equal(next([current], [{ ...updated, last_status: 'failed' }]).action, 'plan')
  assert.equal(next([current], [{ ...updated, current_script_state: undefined }]), null)
  assert.equal(next([current], [{ ...updated, current_run_status: 'passed' }]).action, 'report')
})
