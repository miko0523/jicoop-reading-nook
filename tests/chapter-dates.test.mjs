// 12/3 目录显示每章上架日期：只读后端 chapter_dates（台北日 YYYY-MM-DD 或 null），前端不转时区、不猜。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

function loadStore() {
  const source = readFileSync(new URL('../app/web/js/store.js', import.meta.url), 'utf8')
    .replace(/^import .*;\n/gm, '').replace(/^export /gm, '');
  const context = vm.createContext({
    Intl, Date, Number, Object, Array, console: { warn() {} },
    api: {}, refreshUnread: async () => {}, unreadOf: () => [], bookmarkActors: () => [],
    hasNewChapter: () => false, lastOpenedLocal: () => 0, authorActor: () => null,
  });
  vm.runInContext(source, context);
  return context;
}

const NOW = new Date('2026-12-03T12:00:00Z');
const book = { chapter_dates: [null, '2026-10-25', '2026-11-22', '2026-12-02', '11/22', '2026-13-01', '2026-1-5', '2025-12-31', '2026-02-29', '2026-04-31', '2024-02-29'] };

test('a Taipei day from the backend is shown as month/day, without any timezone shifting', () => {
  const s = loadStore();
  assert.equal(s.chapterDay(book, 1, NOW), '10/25');
  assert.equal(s.chapterDay(book, 2, NOW), '11/22');
  assert.equal(s.chapterDay(book, 3, NOW), '12/2');
});

test('null, missing, malformed or impossible dates show nothing rather than a guess', () => {
  const s = loadStore();
  assert.equal(s.chapterDay(book, 0, NOW), '');
  assert.equal(s.chapterDay(book, 4, NOW), '');
  assert.equal(s.chapterDay(book, 5, NOW), '');
  assert.equal(s.chapterDay(book, 6, NOW), '');
  assert.equal(s.chapterDay(book, 8, NOW), '');
  assert.equal(s.chapterDay(book, 9, NOW), '');
  assert.equal(s.chapterDay(book, 10, NOW), '2024/2/29');
  assert.equal(s.chapterDay(book, 99, NOW), '');
  assert.equal(s.chapterDay({ chapters: ['a'] }, 0, NOW), '');
  assert.equal(s.chapterDay(null, 0, NOW), '');
});

test('a date from another Taipei year carries the year', () => {
  const s = loadStore();
  assert.equal(s.chapterDay(book, 7, NOW), '2025/12/31');
  assert.equal(s.chapterDay(book, 3, new Date('2027-03-01T00:00:00Z')), '2026/12/2');
  // 台北已经跨年、UTC 还没跨：按台北的“今年”算
  assert.equal(s.chapterDay({ chapter_dates: ['2027-01-01'] }, 0, new Date('2026-12-31T17:00:00Z')), '1/1');
});

test('the frontend no longer reads raw chapter_publications', () => {
  const source = readFileSync(new URL('../app/web/js/store.js', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /chapter_publications/);
});

test('a told night wins over the shelf day; otherwise fall back to the shelf day; neither shows nothing', () => {
  const s = loadStore();
  const b = {
    chapter_told_dates: ['2026-08-17', null, '2026-02-30', null, '2025-09-04'],
    chapter_dates: ['2026-10-03', '2026-11-22', '2026-10-03', null, '2026-10-03'],
  };
  assert.equal(s.chapterDateLabel(b, 0, NOW), '讲于 8/17');
  assert.equal(s.chapterDateLabel(b, 1, NOW), '上架于 11/22');
  assert.equal(s.chapterDateLabel(b, 2, NOW), '上架于 10/3'); // 坏的首讲日不算数，回退上架日
  assert.equal(s.chapterDateLabel(b, 3, NOW), '');
  assert.equal(s.chapterDateLabel(b, 4, NOW), '讲于 2025/9/4');
  assert.equal(s.chapterDateLabel({ chapter_dates: ['2026-11-22'] }, 0, NOW), '上架于 11/22');
  assert.equal(s.chapterDateLabel(null, 0, NOW), '');
});
