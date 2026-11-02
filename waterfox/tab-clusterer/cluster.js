// Pure clustering helpers: no browser APIs, so they can be tested under node.

function normalize(v) {
  let n = 0;
  for (const x of v) n += x * x;
  n = Math.sqrt(n) || 1;
  return v.map((x) => x / n);
}

function dot(a, b) {
  let s = 0;
  for (let i = 0; i < a.length; i++) s += a[i] * b[i];
  return s;
}

// Average-linkage agglomerative clustering on cosine similarity.
// Merges until the best remaining cluster pair is below `threshold`.
// `bonus` (optional, n*n Float64Array) is added to each pairwise similarity; see structuralBonus.
// Returns an array of clusters, each an array of indices into `vectors`.
function agglomerate(vectors, threshold, bonus) {
  const vs = vectors.map(normalize);
  const n = vs.length;
  const sim = Array.from({ length: n }, () => new Float64Array(n));
  for (let i = 0; i < n; i++)
    for (let j = i + 1; j < n; j++) sim[i][j] = sim[j][i] = dot(vs[i], vs[j]) + (bonus ? bonus[i * n + j] : 0);

  const members = vs.map((_, i) => [i]);
  const alive = new Set(members.keys());

  while (alive.size > 1) {
    let best = -Infinity, bi = -1, bj = -1;
    for (const i of alive)
      for (const j of alive)
        if (j > i && sim[i][j] > best) { best = sim[i][j]; bi = i; bj = j; }
    if (best < threshold) break;

    const si = members[bi].length, sj = members[bj].length;
    for (const k of alive) {
      if (k === bi || k === bj) continue;
      const s = (sim[bi][k] * si + sim[bj][k] * sj) / (si + sj);
      sim[bi][k] = sim[k][bi] = s;
    }
    members[bi] = members[bi].concat(members[bj]);
    alive.delete(bj);
  }
  return [...alive].map((i) => members[i]);
}

const STOP = new Set(("the a an and or of to in on for with is are was by at from as it this that " +
  "be how what why new your you www com org net http https html page home").split(" "));

function tokens(text) {
  return (text.toLowerCase().match(/[a-z][a-z0-9]{2,}/g) || []).filter((t) => !STOP.has(t));
}

// c-TF-IDF style labels: terms frequent in one cluster but rare in the others.
// `docs[c]` is the concatenated text of cluster c. Returns one label per cluster.
function labelClusters(docs, termsPerLabel = 2) {
  const tf = docs.map((d) => {
    const m = new Map();
    for (const t of tokens(d)) m.set(t, (m.get(t) || 0) + 1);
    return m;
  });
  const df = new Map();
  for (const m of tf) for (const t of m.keys()) df.set(t, (df.get(t) || 0) + 1);

  return tf.map((m) => {
    const scored = [...m].map(([t, c]) => [t, c * Math.log(1 + docs.length / df.get(t))]);
    scored.sort((a, b) => b[1] - a[1]);
    return scored.slice(0, termsPerLabel).map(([t]) => t).join(" ") || "misc";
  });
}

// Nested clustering. `thresholds` are cosine-similarity cut points; the lowest gives the
// coarsest top-level clusters and each higher one splits them further. Average linkage is
// monotone, so the cuts nest. Returns top-level nodes: { members: [idx], children: [node] }.
// Every member appears in exactly one child, singletons included.
function hierarchy(vectors, thresholds, bonus) {
  const ts = [...thresholds].sort((a, b) => a - b);
  const parts = ts.map((t) => agglomerate(vectors, t, bonus));
  const build = (members, level) => {
    if (level + 1 >= parts.length) return { members, children: [] };
    const set = new Set(members);
    const children = parts[level + 1].filter((c) => set.has(c[0])).map((c) => build(c, level + 1));
    return { members, children };
  };
  return parts[0].map((c) => build(c, 0));
}

// Assign every vector to the most similar of the given group vectors (cosine). Returns one { members: [idx], children: [] } node per group,
// in group order; groups nobody matched come back with empty members.
function assignToGroups(vectors, groupVectors) {
  const gs = groupVectors.map(normalize);
  const nodes = gs.map(() => ({ members: [], children: [] }));
  vectors.forEach((v, i) => {
    const nv = normalize(v);
    let best = 0, bs = -Infinity;
    gs.forEach((g, k) => { const sc = dot(nv, g); if (sc > bs) { bs = sc; best = k; } });
    nodes[best].members.push(i);
  });
  return nodes;
}

// Member closest to the cluster centroid: the natural parent tab for a cluster.
function representative(vectors, members) {
  const vs = members.map((i) => normalize(vectors[i]));
  const c = vs[0].map((_, d) => vs.reduce((s, v) => s + v[d], 0));
  let best = 0, bs = -Infinity;
  vs.forEach((v, k) => { const s = dot(v, c); if (s > bs) { bs = s; best = k; } });
  return members[best];
}

// Non-text evidence that two tabs belong together, as an n*n similarity bonus. `infos[i]` is
// { url, id, opener } where `opener` is the id of the tab it was opened from (natural, not set by us).
// Direct opener links and pages of the same repo (github.com/org/repo/...) nudge pairs together.
// Sharing only a host is deliberately worth nothing: youtube.com or reddit.com tabs span every topic
// (measured: a host bonus lowered clustering accuracy).
const REPO_HOSTS = new Set(["github.com", "gitlab.com", "codeberg.org", "huggingface.co", "sr.ht", "bitbucket.org"]);

function structuralBonus(infos) {
  const n = infos.length;
  const bonus = new Float64Array(n * n);
  const repo = infos.map(({ url }) => {
    try {
      const u = new URL(url);
      const seg = u.pathname.split("/").filter(Boolean);
      const host = u.hostname.replace(/^www\./, "");
      return REPO_HOSTS.has(host) && seg.length >= 2 ? `${host}/${seg[0]}/${seg[1]}`.toLowerCase() : "";
    } catch { return ""; }
  });
  for (let i = 0; i < n; i++) {
    for (let j = i + 1; j < n; j++) {
      let v = 0;
      if (repo[i] && repo[i] === repo[j]) v = 0.12;
      const ti = infos[i], tj = infos[j];
      if (ti.opener != null && ti.opener === tj.id) v += 0.2;
      else if (tj.opener != null && tj.opener === ti.id) v += 0.2;
      else if (ti.opener != null && ti.opener === tj.opener) v += 0.1;
      bonus[i * n + j] = bonus[j * n + i] = Math.min(v, 0.3);
    }
  }
  return bonus;
}

// Drop a trailing/leading site name ("Foo - YouTube", "GitHub | Foo") when it matches the host.
function cleanTitle(title, host) {
  const base = (host || "").replace(/^www\./, "").split(".").slice(-2, -1)[0]?.toLowerCase() || "";
  const parts = (title || "").split(/\s+[-|–—·:]\s+/).map((p) => p.trim()).filter(Boolean);
  if (parts.length < 2 || !base) return (title || "").trim();
  const isSite = (p) => {
    const flat = p.toLowerCase().replace(/[^a-z0-9]/g, "");
    return flat.length > 0 && (flat === base || base.includes(flat) || flat.includes(base)) && p.split(/\s+/).length <= 3;
  };
  const kept = parts.filter((p) => !isSite(p));
  return (kept.length ? kept : parts).join(" - ");
}

// Host shared by at least `ratio` of the members (second-level label, e.g. "github"), else "".
function dominantHost(hosts, ratio = 0.6) {
  const counts = new Map();
  for (const h of hosts) {
    const b = (h || "").replace(/^www\./, "").split(".").slice(-2, -1)[0];
    if (b) counts.set(b, (counts.get(b) || 0) + 1);
  }
  const [best, n] = [...counts].sort((a, b) => b[1] - a[1])[0] || ["", 0];
  return n / Math.max(hosts.length, 1) >= ratio ? best : "";
}

// 1-3 word phrases from titles, never spanning a stopword. Returns [{ phrase, df }], where df is
// the number of titles containing the phrase, best first. For clusters of 3+ titles, phrases that
// occur in only one title are dropped when anything more shared exists.
function candidatePhrases(titles, max = 30) {
  const df = new Map();
  for (const t of titles) {
    const seen = new Set();
    let run = [];
    const flush = () => {
      for (let i = 0; i < run.length; i++)
        for (let n = 1; n <= 3 && i + n <= run.length; n++) seen.add(run.slice(i, i + n).join(" "));
      run = [];
    };
    for (const w of t.toLowerCase().match(/[a-z0-9][a-z0-9+#.']*|[^a-z0-9\s]/g) || []) {
      if (/^[a-z0-9]/.test(w) && w.length >= 3 && !STOP.has(w) && !/^\d+$/.test(w)) run.push(w);
      else flush();
    }
    flush();
    for (const p of seen) df.set(p, (df.get(p) || 0) + 1);
  }
  let all = [...df].map(([phrase, d]) => ({ phrase, df: d }));
  if (titles.length >= 3 && all.some((c) => c.df >= 2)) all = all.filter((c) => c.df >= 2);
  all.sort((a, b) => b.df + 0.3 * b.phrase.split(" ").length - (a.df + 0.3 * a.phrase.split(" ").length));
  return all.slice(0, max);
}

function centroid(vectors, members) {
  const vs = members.map((i) => normalize(vectors[i]));
  return normalize(vs[0].map((_, d) => vs.reduce((s, v) => s + v[d], 0)));
}

// KeyBERT-style: the candidate whose embedding is closest to the cluster centroid, with a small
// bonus for phrases shared by many titles. `candVecs[i]` embeds `cands[i].phrase`.
function pickLabel(cands, candVecs, cent, hostBonus = null) {
  let best = null, bs = -Infinity;
  cands.forEach((c, i) => {
    const score = dot(normalize(candVecs[i]), cent) + 0.02 * Math.min(c.df, 5) + (c.phrase === hostBonus ? 0.03 : 0);
    if (score > bs) { bs = score; best = c.phrase; }
  });
  return best;
}

function titleCase(p) {
  return p.replace(/(^|\s)([a-z])/g, (_, a, b) => a + b.toUpperCase());
}

if (typeof module !== "undefined") module.exports = { structuralBonus, cleanTitle, dominantHost, candidatePhrases, centroid, pickLabel, titleCase, agglomerate, assignToGroups, hierarchy, representative, labelClusters, normalize };
