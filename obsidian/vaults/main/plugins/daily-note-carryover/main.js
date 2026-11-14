const { Plugin, Notice, moment, normalizePath } = require('obsidian');
// Use Obsidian's Markdown parser so code blocks and frontmatter are excluded.
function entries(content, items) {
  const lines = content.split(/\r?\n/);
  return items.filter(item => item.task !== undefined).map(item => {
    const start = item.position.start.line;
    const next = items.find(other => other.position.start.line > start);
    const end = Math.min(item.position.end.line + 1, next ? next.position.start.line : lines.length);
    const indent = lines[start].match(/^\s*/)[0].length;
    const first = lines[start].trimStart().replace(/^(?:[-+*]|\d+[.)])\s+\[[^\]]\]\s*/, '- [ ] ');
    const rest = lines.slice(start + 1, end).map(line => line.slice(Math.min(indent, line.match(/^\s*/)[0].length)));
    return { unchecked: item.task === ' ', key: first.slice(6).trim(), text: [first, ...rest].join('\n').trimEnd() };
  });
}

function merge(content, previous, current) {
  // Include completed tasks in the comparison: checking a carried task off
  // must not cause the next invocation to bring it back.
  const existing = new Set(current.map(task => task.key));
  const missing = previous.filter(task => task.unchecked && !existing.has(task.key));
  if (!missing.length) return content;
  return content + (content ? (content.endsWith('\n') ? '\n' : '\n\n') : '') + missing.map(task => task.text).join('\n') + '\n';
}




module.exports = class DailyNoteCarryover extends Plugin {
  onload() {
    this.addCommand({
      id: 'open-and-carry',
      name: 'Open today and copy previous unchecked tasks',
      callback: () => this.run(),
    });
  }

  async run() {
    if (this.running) return;
    this.running = true;
    try {
      const daily = this.app.internalPlugins.getPluginById('daily-notes');
      if (!daily?.enabled || typeof daily.instance.getDailyNote !== 'function') {
        throw new Error('Enable the core Daily Notes plugin first.');
      }
      const options = daily.instance.options;
      const format = options.format || 'YYYY-MM-DD';
      const prefix = options.folder ? normalizePath(options.folder) + '/' : '';
      const today = moment().startOf('day');
      const previous = this.app.vault.getMarkdownFiles()
        .filter(file => file.path.startsWith(prefix))
        .map(file => ({ file, date: moment(file.path.slice(prefix.length, -3), format, true) }))
        .filter(({ date }) => date.isValid() && date.isBefore(today, 'day'))
        .sort((a, b) => b.date.valueOf() - a.date.valueOf())[0]?.file;

      // Delegate note creation and templates to the core Daily Notes plugin.
      const target = await daily.instance.getDailyNote();
      if (!target) throw new Error('Could not open today’s daily note.');
      await this.app.workspace.getLeaf(false).openFile(target);
      if (!previous) {
        new Notice('Opened today’s daily note. No earlier daily note found.');
        return;
      }
      const source = await this.app.vault.read(previous);
      const sourceCache = this.app.metadataCache.getFileCache(previous);
      if (!sourceCache) throw new Error('Previous note is still indexing; try again shortly.');
      const tasks = entries(source, sourceCache.listItems || []);
      let count = 0;
      await this.app.vault.process(target, content => {
        // Parse current checkbox lines directly because metadata may lag edits.
        // False positives only suppress duplicates, never introduce new tasks.
        const current = [...content.matchAll(/^\s*(?:[-+*]|\d+[.)])\s+\[[^\]]\]\s*(.*)$/gm)]
          .map(match => ({ key: match[1].trim() }));
        const updated = merge(content, tasks, current);
        count = tasks.filter(task => task.unchecked && !current.some(item => item.key === task.key)).length;
        return updated;
      });
      if (count) {
        new Notice(`Copied ${count} unchecked task${count === 1 ? '' : 's'} from ${previous.basename}.`);
      } else {
        new Notice(`Opened today’s daily note. No new unchecked tasks to copy from ${previous.basename}.`);
      }
    } catch (error) {
      console.error('Daily Note Carryover:', error);
      new Notice(`Daily Note Carryover: ${error.message}`);
    } finally {
      this.running = false;
    }
  }
};

module.exports.entries = entries;
module.exports.merge = merge;
