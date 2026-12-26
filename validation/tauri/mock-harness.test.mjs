globalThis.window = globalThis;
import test from 'node:test';
import assert from 'node:assert/strict';
import { invoke } from '@tauri-apps/api/core';
import { installJourney } from './mock-harness.mjs';

test('records an optional build ID for only its own journey', () => {
  for (const buildId of ['1', 'demo-v1', 'Release_2.0', 'a'.repeat(80)]) {
    const harness = installJourney({}, { buildId });
    try {
      assert.equal(window.__QA_TAURI__.buildId, buildId);
    } finally {
      harness.reset();
    }
  }
  const harness = installJourney({}, {});
  try {
    assert.equal(Object.hasOwn(window.__QA_TAURI__, 'buildId'), false);
  } finally {
    harness.reset();
  }
});

test('rejects invalid build IDs before installing mocks', () => {
  for (const buildId of [
    '', '.build', 'a/b', 'a b', 'v1\n', 'a'.repeat(81), null, undefined, 123, ['v1'],
  ]) {
    assert.throws(() => installJourney({}, { buildId }), /Invalid Tauri buildId/);
    assert.equal(Object.hasOwn(window, '__QA_TAURI__'), false);
  }
});

test('matches reordered JSON keys and records command, argument types and result type', async () => {
  const harness = installJourney({
    greet: { payload: { user: { name: 'Maya', id: 71 }, loud: false }, result: 'Hello' },
  });
  try {
    assert.deepEqual(window.__QA_TAURI__, { version: '2.13.0', calls: [], blocked: false });
    const result = await invoke('greet', { loud: false, user: { id: 71, name: 'Maya' } });
    assert.equal(result, 'Hello');
    assert.deepEqual(harness.calls, [{
      command: 'greet',
      shape: { user: { name: 'string', id: 'number' }, loud: 'boolean' },
      resultShape: 'string',
    }]);
    assert.deepEqual(window.__QA_TAURI__.calls, harness.calls);
    assert.equal(window.__QA_TAURI__.blocked, false);
  } finally {
    harness.reset();
  }
  assert.deepEqual(harness.calls, []);
  assert.equal(Object.hasOwn(window, '__QA_TAURI__'), false);
});

for (const [reason, command, payload, ids = [1, 2]] of [
  ['unknown command', 'other', {}],
  ['different array order', 'save', { ids: [2, 1] }],
  ['different value type', 'save', { ids: ['1', 2] }],
  ['undefined field hidden by JSON serialization', 'save', { ids: [1, 2], extra: undefined }],
  ['non-JSON number', 'save', { ids: [1, NaN] }, [1, null]],
]) {
  test('stays blocked after a caught rejection for ' + reason, async (t) => {
    const harness = installJourney({ save: { payload: { ids }, result: true } });
    t.after(() => harness.reset());
    assert.equal(window.__QA_TAURI__.blocked, false);
    await assert.rejects(() => invoke(command, payload));
    assert.equal(window.__QA_TAURI__.blocked, true);
    assert.deepEqual(harness.calls, []);
    assert.equal(await invoke('save', { ids }), true);
    assert.equal(window.__QA_TAURI__.blocked, true);
  });
}

test('records nested and null result types without values', async (t) => {
  const result = { rows: [{ title: 'Private', count: 31, active: false }, null] };
  const harness = installJourney({ load: { result }, clear: { result: null } });
  t.after(() => harness.reset());
  assert.deepEqual(await invoke('load'), result);
  assert.equal(await invoke('clear'), null);
  assert.deepEqual(harness.calls, [
    {
      command: 'load',
      shape: {},
      resultShape: { rows: [{ title: 'string', count: 'number', active: 'boolean' }, 'null'] },
    },
    { command: 'clear', shape: {}, resultShape: 'null' },
  ]);
});

test('returns independent copies of nested fixture results', async (t) => {
  const result = { rows: [{ count: 1 }] };
  const harness = installJourney({ load: { payload: {}, result } });
  t.after(() => harness.reset());
  const first = await invoke('load');
  first.rows[0].count = 9;
  assert.equal(result.rows[0].count, 1);
  assert.equal((await invoke('load')).rows[0].count, 1);
});

test('supports mocked event listen and emit', async (t) => {
  const harness = installJourney({});
  t.after(() => harness.reset());
  const { listen, emit } = await import('@tauri-apps/api/event');
  let seen;
  const unlisten = await listen('journey-ready', event => { seen = event.payload; });
  await emit('journey-ready', { ready: true });
  assert.deepEqual(seen, { ready: true });
  await unlisten();
  assert.equal(window.__QA_TAURI__.blocked, false);
});

test('blocks unsupported targeted events even when the UI handles the error', async (t) => {
  const harness = installJourney({});
  t.after(() => harness.reset());
  const { emitTo } = await import('@tauri-apps/api/event');
  await assert.rejects(() => emitTo('main', 'journey-ready', { ready: true }));
  assert.equal(window.__QA_TAURI__.blocked, true);
  assert.deepEqual(harness.calls, []);
});
