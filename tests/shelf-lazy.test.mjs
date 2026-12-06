import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(new URL('../app/web/js/shelf.js', import.meta.url), 'utf8')
  .replace(/^import .*;\n/gm, '').replace('export async function', 'async function');
const flush = () => new Promise(resolve => setImmediate(resolve));

function setup({ face = true, cached = false } = {}) {
  const calls = { cover: [], fit: [], tint: [] };
  const pending = new Map();
  const nodes = [];
  const root = { innerHTML: '', contains: sp => nodes.includes(sp),
    querySelectorAll: selector => selector === '.spine[data-slug]' ? nodes : [] };
  const classes = new Set(face ? ['face'] : []);
  const body = {};
  const sp = { dataset: { slug: 'sample' }, isConnected: true, art: null,
    classList: { contains: x => classes.has(x), add: x => classes.add(x) },
    style: { setProperty: (key, value) => calls.tint.push([key, value]) },
    querySelector: selector => selector === '.art' ? sp.art : body,
    insertBefore: el => { sp.art = el; }, appendChild: el => { sp.art = el; },
    parentElement: {} };
  nodes.push(sp);
  const context = vm.createContext({
    window: { addEventListener() {} }, document: { createElement: () => ({ style: {} }) },
    store: { books: [] }, loadAll: async () => {}, isOurs: () => true,
    serialTag: () => '', bookUnread: () => [], bookStatus: () => 'unread',
    unreadState: { source: 'api', books: {} },
    coverSync: () => ({ cover: cached ? '/cached.png' : null }),
    coverOf: slug => {
      calls.cover.push(slug);
      return new Promise((resolve, reject) => pending.set(slug, { resolve, reject }));
    },
    dominantColor: async () => '#123456',
    SITE: { name: '读书角', homeLink: null },
    PEOPLE: Object.fromEntries(['birch', 'alder', 'cedar', 'dune', 'user']
      .map(key => [key, { name: key, color: '#fff' }])),
    // 图例里的成员名来自配置，shelf.js 用 people.js 的 esc 转义；import 被剥掉了，这里补一个同款
    esc: s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;'),
  });
  vm.runInContext(source, context);
  context.captureFit = node => calls.fit.push(node);
  vm.runInContext('fitTitles = () => {}; fitFaceTitles = () => {}; fitCoverArt = captureFit;', context);
  return { context, root, sp, nodes, classes, calls, pending };
}

test('render finishes with pending cover requests; book data precedes covers', async () => {
  const s = setup();
  await s.context.renderShelf(s.root);
  assert.match(s.root.innerHTML, /shelf-page/);
  assert.deepEqual(s.calls.cover, ['sample']);
  assert.equal(s.sp.art, null);
});

test('an unavailable unread summary does not show a false zero', async () => {
  const s = setup();
  s.context.unreadState.source = 'local';
  await s.context.renderShelf(s.root);
  assert.match(s.root.innerHTML, /待看汇总暂不可用/);
  assert.doesNotMatch(s.root.innerHTML, /<b>0<\/b> 条待看/);
});

test('face cover fills once and only refits its own slot', async () => {
  const s = setup();
  s.context.fillCovers(s.root);
  s.pending.get('sample').resolve({ cover: '/cover.png' });
  await flush();
  assert.equal(s.sp.art.style.backgroundImage, "url('/cover.png')");
  assert.equal(s.classes.has('has-img'), true);
  assert.deepEqual(s.calls.fit, [s.sp.parentElement]);
});

test('book spine receives dominant tint, not face art', async () => {
  const s = setup({ face: false });
  s.context.fillCovers(s.root);
  s.pending.get('sample').resolve({ cover: '/cover.png' });
  await flush();
  assert.equal(s.sp.art, null);
  assert.deepEqual(s.calls.tint, [['--tint', '#123456']]);
  assert.equal(s.classes.has('tinted'), true);
});

test('detached or replaced spine is not updated', async () => {
  for (const detached of [true, false]) {
    const s = setup();
    s.context.fillCovers(s.root);
    if (detached) s.sp.isConnected = false;
    else s.nodes.length = 0;
    s.pending.get('sample').resolve({ cover: '/cover.png' });
    await flush();
    assert.equal(s.sp.art, null);
    assert.equal(s.calls.fit.length, 0);
  }
});

test('missing and failed cover leave text fallback intact', async () => {
  for (const failed of [true, false]) {
    const s = setup();
    s.context.fillCovers(s.root);
    const task = s.pending.get('sample');
    if (failed) task.reject(new Error('synthetic failure'));
    else task.resolve({ cover: null });
    await flush();
    assert.equal(s.sp.art, null);
    assert.equal(s.classes.has('has-img'), false);
  }
});

test('cached cover bypasses probing and existing art is never duplicated', async () => {
  const cached = setup({ cached: true });
  cached.context.fillCovers(cached.root);
  assert.equal(cached.calls.cover.length, 0);
  const s = setup();
  const original = { style: {} };
  s.sp.art = original;
  s.context.fillCovers(s.root);
  s.pending.get('sample').resolve({ cover: '/cover.png' });
  await flush();
  assert.equal(s.sp.art, original);
  assert.equal(s.calls.fit.length, 0);
});

test('a failed whole-book annotation request resolves false and can be retried', async () => {
  const storeSource = readFileSync(new URL('../app/web/js/store.js', import.meta.url), 'utf8')
    .replace(/^import .*;\n/gm, '').replace(/^export /gm, '');
  let fail = true;
  const context = vm.createContext({
    console: { warn() {} },
    api: {
      bookAnnotations: async () => {
        if (fail) throw new Error('synthetic annotations failure');
        return [{ ch: 0, annos: [] }];
      },
      annotations: async () => [],
    },
    refreshUnread: async () => {},
    unreadOf: () => [], bookmarkActors: () => [], hasNewChapter: () => false,
    lastOpenedLocal: () => 0, authorActor: () => null,
  });
  vm.runInContext(storeSource, context);
  const state = vm.runInContext('store', context);
  const book = { slug: 'fixture', chapters: ['one'] };
  assert.equal(await context.loadBookAnnotations(book), false);
  assert.equal(Object.hasOwn(state.annos, book.slug), false);
  fail = false;
  assert.equal(await context.loadBookAnnotations(book), true);
  assert.equal(state.annos.fixture[0].ch, 0);
});

test('a chapter-only refresh after failure does not masquerade as a complete book', async () => {
  const storeSource = readFileSync(new URL('../app/web/js/store.js', import.meta.url), 'utf8')
    .replace(/^import .*;\n/gm, '').replace(/^export /gm, '');
  let fail = true;
  let fullCalls = 0;
  const context = vm.createContext({
    console: { warn() {} },
    api: {
      bookAnnotations: async () => {
        fullCalls += 1;
        if (fail) throw new Error('synthetic annotations failure');
        return [{ ch: 0, annos: ['first'] }, { ch: 1, annos: ['second'] }];
      },
      annotations: async () => ['chapter-only'],
    },
    refreshUnread: async () => {},
    unreadOf: () => [], bookmarkActors: () => [], hasNewChapter: () => false,
    lastOpenedLocal: () => 0, authorActor: () => null,
  });
  vm.runInContext(storeSource, context);
  const state = vm.runInContext('store', context);
  const book = { slug: 'fixture', chapters: ['one', 'two'] };
  assert.equal(await context.loadBookAnnotations(book), false);
  assert.deepEqual(await context.reloadChapterAnnos(book.slug, 0), ['chapter-only']);
  assert.equal(state.annos.fixture[0].annos[0], 'chapter-only');
  fail = false;
  assert.equal(await context.loadBookAnnotations(book), true);
  assert.equal(fullCalls, 2);
  assert.equal(state.annos.fixture[1].annos[0], 'second');
});

test('the entry point and every local module import share one release generation', () => {
  // 12/3 合包后 index.html 只引 app.bundle.js；源码模块之间的 import 仍统一在同一代际（见 tools/build_web.mjs）
  const generation = 'v1';
  const index = readFileSync(new URL('../app/web/index.html', import.meta.url), 'utf8');
  assert.match(index, new RegExp(`src="js/app\\.bundle\\.js\\?v=${generation}"`));

  const jsDir = new URL('../app/web/js/', import.meta.url);
  for (const name of readdirSync(jsDir).filter(value => value.endsWith('.js') && value !== 'app.bundle.js')) {
    const module = readFileSync(new URL(name, jsDir), 'utf8');
    const imports = [...module.matchAll(/from\s+["'](\.\/[^"']+\.js(?:\?[^"']*)?)["']/g)];
    for (const [, specifier] of imports) {
      assert.match(specifier, new RegExp(`\\?v=${generation}$`), `${name}: ${specifier}`);
    }
  }
});
