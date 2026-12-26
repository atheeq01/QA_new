import { mockIPC, clearMocks } from '@tauri-apps/api/mocks';

// Canonicalize objects without allowing JSON.stringify to drop unsupported values.
function normalize(value, typesOnly = false) {
  if (value === null) return typesOnly ? 'null' : null;
  if (typeof value === 'string' || typeof value === 'boolean' || Number.isFinite(value))
    return typesOnly ? typeof value : value;
  if (Array.isArray(value) && Object.keys(value).length === value.length)
    return Array.from(value, item => normalize(item, typesOnly));
  if (typeof value === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(value))
      && !Object.getOwnPropertySymbols(value).length)
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, normalize(value[key], typesOnly)]));
  throw new TypeError('Expected JSON data');
}

export function installJourney(fixtures, options = {}) {
  const approved = normalize(fixtures);
  const calls = [];
  const state = { version: '2.13.0', calls, blocked: false };
  if (Object.hasOwn(options, 'buildId')) {
    const { buildId } = options;
    if (typeof buildId !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$/.test(buildId))
      throw new TypeError('Invalid Tauri buildId');
    state.buildId = buildId;
  }
  mockIPC((command, payload = {}) => {
    if (!Object.hasOwn(approved, command))
      throw new Error('Unapproved Tauri command');
    const fixture = approved[command];
    if (!Object.hasOwn(fixture, 'result') || !payload || typeof payload !== 'object'
        || Array.isArray(payload) || JSON.stringify(normalize(payload)) !== JSON.stringify(fixture.payload ?? {}))
      throw new Error('Unexpected payload or missing result for Tauri command');
    calls.push({
      command,
      shape: normalize(payload, true),
      resultShape: normalize(fixture.result, true),
    });
    return structuredClone(fixture.result);
  }, { shouldMockEvents: true });

  // Tauri dispatches event methods before the mock callback, silently ignoring emit_to.
  const invoke = window.__TAURI_INTERNALS__.invoke;
  const events = new Set(['plugin:event|listen', 'plugin:event|emit', 'plugin:event|unlisten']);
  window.__TAURI_INTERNALS__.invoke = async (command, ...args) => {
    try {
      if (command.startsWith('plugin:event|') && !events.has(command))
        throw new Error('Unsupported mocked Tauri event');
      return await invoke(command, ...args);
    } catch (error) {
      state.blocked = true;
      throw error;
    }
  };
  window.__QA_TAURI__ = state;
  return {
    calls,
    reset() {
      calls.length = 0;
      if (window.__QA_TAURI__ === state) {
        delete window.__QA_TAURI__;
        clearMocks();
      }
    },
  };
}
