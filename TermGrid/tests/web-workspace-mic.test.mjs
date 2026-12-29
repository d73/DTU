import test from 'node:test';
import assert from 'node:assert/strict';
import { store } from '../static/workspace-store.js';
import { createWebWorkspaces } from '../static/web-workspaces.js';

test('only managed aiChat receives origin-scoped microphone delegation before navigation', t => {
  let frame;
  const link = { setAttribute() {} };
  const view = { querySelector: tag => tag === 'iframe' ? frame : link, setAttribute() {} };
  const template = { content: { firstElementChild: { cloneNode: () => view } } };
  globalThis.document = { querySelector: () => template };
  globalThis.location = new URL('http://127.0.0.1:9001/');
  const previous = store.state;
  t.after(() => {
    store.state = previous;
    delete globalThis.document;
    delete globalThis.location;
  });
  for (const [url, chatPort, expected, policy] of [
    ['termgrid://aichat', 9123, 'http://127.0.0.1:9123/', 'microphone http://127.0.0.1:9123'],
    ['http://localhost:8338', 8338, 'http://localhost:8338/'],
    ['http://127.0.0.1:8338', 8338, 'http://127.0.0.1:8338/'],
    ['http://127.0.0.1:8339', 8338, 'http://127.0.0.1:8339/'],
    ['https://localhost.example.org:8338', 8338, 'https://localhost.example.org:8338/'],
    ['termgrid://aichat', undefined, undefined],
  ]) {
    store.state = { chatPort };
    let navigation;
    frame = { dataset: {}, set src(value) { navigation = { value, policy: this.allow }; } };
    const space = { id: 'chat', type: 'web', name: 'aiChat', url };
    createWebWorkspaces({ after() {} }, () => {})(space, [space]);
    assert.equal(frame.allow, policy, url);
    assert.deepEqual(navigation, expected ? { value: expected, policy } : undefined, url);
  }
});
