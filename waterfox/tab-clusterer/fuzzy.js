// Small fuzzy matcher for the tab switcher. Pure functions, no browser APIs.

// Score one query token against `text` (both lowercase). 0 = no match.
function scoreToken(token, text) {
  const at = text.indexOf(token);
  if (at !== -1) {
    const wordStart = at === 0 || /[^a-z0-9]/.test(text[at - 1]);
    return 100 + (wordStart ? 40 : 0) - Math.min(at, 50) * 0.5;
  }
  // Subsequence match: every character in order, rewarding runs and word starts.
  // The matched characters must stay close together, or long URLs match anything.
  let ti = 0, score = 0, run = 0, first = -1;
  for (const ch of token) {
    const found = text.indexOf(ch, ti);
    if (found === -1) return 0;
    if (first === -1) first = found;
    if (found + 1 - first > token.length * 3) return 0;
    run = found === ti ? run + 1 : 0;
    score += 4 + run * 3 + (found === 0 || /[^a-z0-9]/.test(text[found - 1]) ? 6 : 0) - Math.min(found - ti, 8) * 0.5;
    ti = found + 1;
  }
  return Math.max(score, 1);
}

// Every whitespace-separated token must match the title or the url. Titles count for more.
function scoreTab(query, title, url) {
  const t = (title || "").toLowerCase(), u = (url || "").toLowerCase();
  let total = 0;
  for (const token of query.toLowerCase().split(/\s+/).filter(Boolean)) {
    const s = Math.max(scoreToken(token, t) * 1.5, scoreToken(token, u));
    if (!s) return 0;
    total += s;
  }
  return total;
}

// Best matches first; ties (and the empty query) fall back to most recently used.
function rankTabs(query, tabs, limit = 50) {
  const q = query.trim();
  return tabs
    .map((tab) => ({ tab, score: q ? scoreTab(q, tab.title, tab.url) : 1 }))
    .filter((r) => r.score > 0)
    .sort((a, b) => b.score - a.score || (b.tab.lastAccessed || 0) - (a.tab.lastAccessed || 0))
    .slice(0, limit)
    .map((r) => r.tab);
}

if (typeof module !== "undefined") module.exports = { scoreTab, rankTabs };
