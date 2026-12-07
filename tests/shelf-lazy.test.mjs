// 书架（视觉第二版「封面墙」）：书数据先画、封面逐本补；版式先按本机记录画，第一次见到的书先画布面，
// 探到封面只做「布面 → 封面淡入」这一种变化，绝不「封面 → 布面」；封面下不重复书名；续读卡按最近读的排、点进上次停的那一章。
// 成员是可配置的：书签颜色与图例都取自成员表，布面不按作者写死配色。
// 另有 store.js 的整书批注加载失败重试两条（与书架同一份懒加载口径，沿用旧测试）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(new URL('../app/web/js/shelf.js', import.meta.url), 'utf8')
  .replace(/^import .*;\n/gm, '').replace(/^export /gm, '');
const flush = () => new Promise(resolve => setImmediate(resolve));

const BOOKS = [
  { slug: 'a', title: '示例长篇', author: 'Birch', chapters: Array(10).fill('c') },
  { slug: 'b', title: '一个很长很长的书名用来测试封面上的书名换行', author: 'Alder', chapters: Array(6).fill('c') },
  { slug: 'c', title: '导入的样书', chapters: Array(4).fill('c') },
];
const MEMBERS = { birch: { name: 'Birch', color: '#123456' }, alder: { name: '<Alder>', color: '#654321' }, user: { name: '我', color: '#f4813b' } };

/** 假 DOM：root.innerHTML 是字符串，querySelectorAll 按 data-cover / data-thumb 现解析出槽位对象（带类名） */
function fakeRoot() {
  const root = { innerHTML: '', slots: null };
  root.querySelectorAll = () => {
    if (!root.slots) {
      root.slots = [...root.innerHTML.matchAll(/class="([^"]*)" data-(cover|thumb)="([^"]+)"/g)].map(([, cls, kind, slug]) => {
        const el = { dataset: { [kind]: slug }, isConnected: true, className: cls };
        el.classList = { contains: (c) => el.className.split(' ').includes(c) };
        return el;
      });
    }
    return root.slots;
  };
  root.contains = el => root.slots.includes(el);
  return root;
}

function setup({ known = {}, probed = [], progress = {}, status = {}, newCh = [], unreadSource = 'api' } = {}) {
  const calls = { cover: [], fade: [] };
  const pending = new Map();
  const context = vm.createContext({
    store: { books: BOOKS, progress },
    loadAll: async () => {},
    isOurs: b => !!b.author,
    bookStatus: b => status[b.slug] || 'unread',
    serialTag: b => (b.author ? '连载' : null),
    ribbonsOf: slug => (slug === 'a' ? ['birch', 'alder'] : []),
    newChapterDot: b => newCh.includes(b.slug),
    lastReadAt: b => (progress[b.slug]?.ts || 0) * 1000,
    progressOf: b => {
      const p = progress[b.slug];
      return p ? { ch: p.ch, total: b.chapters.length, ratio: (p.ch + 1) / b.chapters.length, started: true, seen: [] }
        : { ch: 0, total: b.chapters.length, ratio: 0, started: false, seen: [] };
    },
    resumeOf: b => (progress[b.slug] ? progress[b.slug].resume : null),
    unreadState: { source: unreadSource, books: { a: { count: 2 } } },
    PEOPLE: MEMBERS,
    person: k => MEMBERS[k] || { name: '已不在成员表', color: 'rgba(28,28,28,.4)' },
    esc: s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
    coverSync: slug => known[slug] || { cover: null, known: false },
    coverProbed: slug => probed.includes(slug),
    coverOf: slug => {
      calls.cover.push(slug);
      return new Promise((resolve, reject) => pending.set(slug, { resolve, reject }));
    },
  });
  vm.runInContext(source, context);
  // 淡入本身是 DOM 动画，这里只记「对哪个块、叠了什么层、最后换成什么类」
  context.captureFade = (el, html, finalClass) => calls.fade.push({ el, html, finalClass });
  vm.runInContext('fadeInLayer = captureFade;', context);
  return { context, root: fakeRoot(), calls, pending };
}

test('render finishes with pending cover requests; books never seen before start as linen, never as a placeholder cover', async () => {
  const s = setup();
  await s.context.renderShelf(s.root);
  assert.match(s.root.innerHTML, /shelf-page/);
  assert.equal((s.root.innerHTML.match(/class="book"/g) || []).length, 3);
  assert.deepEqual(s.calls.cover, ['a', 'b', 'c']);
  for (const slug of ['a', 'b', 'c']) {
    assert.match(s.root.innerHTML, new RegExp(`class="cover no-img linen-plain" data-cover="${slug}"`)); // 成员可配置：一律素布面
  }
  assert.doesNotMatch(s.root.innerHTML, /is-img/);
  assert.match(s.root.innerHTML, /foil-title">一个很长很长的书名用来测试封面上的书名换行</);
  assert.equal(s.calls.fade.length, 0);
});

test('an unavailable unread summary does not show a false zero', async () => {
  const s = setup({ unreadSource: 'local' });
  await s.context.renderShelf(s.root);
  assert.match(s.root.innerHTML, /待看汇总暂不可用/);
  assert.doesNotMatch(s.root.innerHTML, /<b>0<\/b> 条待看/);
});

test('legend and ribbons come from the configured members: members first, owner last, names escaped', async () => {
  const s = setup();
  await s.context.renderShelf(s.root);
  const legend = /<div class="legend">(.*?)<\/div>/.exec(s.root.innerHTML)[1];
  const names = [...legend.matchAll(/<\/i>([^<]*)<\/span>/g)].map(m => m[1]);
  assert.deepEqual(names, ['Birch', '&lt;Alder&gt;', '我']);
  assert.match(s.root.innerHTML, /<div class="ribbons"><i class="ribbon" style="background:#123456"><\/i><i class="ribbon" style="background:#654321"><\/i><\/div>/);
});

test('a found cover fades in over its own linen block only, ending as a cover', async () => {
  const s = setup();
  await s.context.renderShelf(s.root);
  s.pending.get('a').resolve({ cover: '/v2/covers/a/cover.png', known: true });
  await flush();
  assert.equal(s.calls.fade.length, 1);
  const f = s.calls.fade[0];
  assert.equal(f.el.dataset.cover, 'a');
  assert.equal(f.finalClass, 'cover');
  assert.match(f.html, /class="cover-inner paper-grain is-img fade-layer"/);
  assert.match(f.html, /background-image:url\('\/v2\/covers\/a\/cover\.png'\)/);
});

test('no cover, an unknown probe or a detached block: nothing changes', async () => {
  const s = setup();
  await s.context.renderShelf(s.root);
  s.root.slots[0].isConnected = false;
  s.pending.get('a').resolve({ cover: '/x.png', known: true });
  s.pending.get('b').resolve({ cover: null, known: true });
  s.pending.get('c').resolve({ cover: null, known: false });
  await flush();
  assert.equal(s.calls.fade.length, 0);
  const t = setup();
  await t.context.renderShelf(t.root);
  t.pending.get('a').reject(new Error('synthetic failure'));
  await flush();
  assert.equal(t.calls.fade.length, 0);
});

test('recorded results render final: covers as covers, linen as linen; already probed books are not probed again', async () => {
  const s = setup({ known: { a: { cover: '/a.png', known: true }, b: { cover: null, known: true } }, probed: ['a', 'b'] });
  await s.context.renderShelf(s.root);
  assert.deepEqual(s.calls.cover, ['c']);
  assert.match(s.root.innerHTML, /class="cover" data-cover="a"><div class="ribbons">.*?class="cover-inner paper-grain is-img"/);
  assert.match(s.root.innerHTML, /url\('\/a\.png'\)/);
  assert.match(s.root.innerHTML, /class="cover no-img linen-plain" data-cover="b"/);
});

test('a block already drawn as a cover is never switched to linen, even if this probe finds nothing', async () => {
  const s = setup({ known: { a: { cover: '/a.png', known: true } } }); // 只有本机记录，本次还会再探
  await s.context.renderShelf(s.root);
  assert.ok(s.calls.cover.includes('a'));
  s.pending.get('a').resolve({ cover: null, known: true });
  s.pending.get('b').resolve({ cover: '/b.png', known: true });
  await flush();
  assert.equal(s.root.slots.find(el => el.dataset.cover === 'a').className, 'cover');
  assert.deepEqual(s.calls.fade.map(f => f.el.dataset.cover), ['b']);
});

test('under the cover: only progress and the new-chapter pill, never the title', async () => {
  const s = setup({ progress: { a: { ch: 5, resume: 4, ts: 100 } }, status: { a: 'reading' }, newCh: ['a'] });
  await s.context.renderShelf(s.root);
  const foots = [...s.root.innerHTML.matchAll(/<div class="book-foot">(.*?)<\/div>/g)].map(m => m[1]);
  assert.equal(foots.length, 3);
  for (const [i, f] of foots.entries()) assert.ok(!f.includes(BOOKS[i].title), f);
  assert.match(foots[0], /读到 <\/span>6\/10/);
  assert.match(foots[0], /badge-new">新章/);
  assert.match(foots[1], /共 6 章/);
});

test('resume cards: most recently read first, link to the chapter the reader stopped at; none when nothing is being read', async () => {
  const s = setup({
    progress: { a: { ch: 5, resume: 4, ts: 100 }, c: { ch: 1, resume: 1, ts: 300 } },
    status: { a: 'reading', c: 'reading' },
  });
  await s.context.renderShelf(s.root);
  const cards = [...s.root.innerHTML.matchAll(/class="now-card[^"]*" href="#\/read\/([^/]+)\/(\d+)"/g)].map(m => [m[1], m[2]]);
  assert.deepEqual(cards, [['c', '1'], ['a', '4']]);
  assert.match(s.root.innerHTML, /class="mobile-resume[^"]*" href="#\/read\/c\/1"/);
  const empty = setup();
  await empty.context.renderShelf(empty.root);
  assert.doesNotMatch(empty.root.innerHTML, /now-card|mobile-resume/);
});

test('the retired spine code is gone with the spines', () => {
  assert.ok(!readdirSync(new URL('../app/web/js/', import.meta.url)).includes('spinecolor.js'), '书脊取色模块已随书脊一起下线');
  assert.doesNotMatch(source, /dominantColor|fitCoverArt|spineHtml/);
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
  const generation = 'v2';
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
