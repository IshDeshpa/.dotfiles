const { test } = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const context = { module: { exports: {} }, require: () => ({ Plugin: class {} }) };
vm.runInNewContext(fs.readFileSync(__dirname + '/main.js', 'utf8'), context);
const { entries, merge } = context.module.exports;
const item = (start, end, task) => ({ task, position: { start: { line: start }, end: { line: end } } });

test('copies unchecked children of completed parents and keeps continuation text', () => {
  const source = '- [x] Parent\n  - [ ] Child\n    details\n- [ ] Next\n- [x] Done';
  const parsed = entries(source, [item(0, 2, 'x'), item(1, 2, ' '), item(3, 3, ' '), item(4, 4, 'x')]);
  assert.equal(merge('', parsed, []), '- [ ] Child\n  details\n- [ ] Next\n');
});

test('repeat invocation and completed copies do not duplicate tasks', () => {
  const previous = entries('- [ ] Task', [item(0, 0, ' ')]);
  for (const content of ['- [ ] Task\n', '- [x] Task\n']) {
    assert.equal(merge(content, previous, entries(content, [item(0, 0, content[3])])), content);
  }
});

test('only parser-recognized tasks are copied; preserves target text', () => {
  const source = '```\n- [ ] Example\n```\n- [ ] Actual';
  assert.equal(merge('# Today\n', entries(source, [item(3, 3, ' ')]), []), '# Today\n\n- [ ] Actual\n');
  assert.equal(merge('# Today', [], []), '# Today');
});
