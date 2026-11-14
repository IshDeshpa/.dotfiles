// BEGIN_THEME palette
const THEME = {
  rosewater: "#dce6f6",
  flamingo: "#c8d9f4",
  pink: "#b8d6ff",
  mauve: "#8dbaff",
  red: "#7eb0ff",
  maroon: "#96b9f2",
  peach: "#9fc7ff",
  yellow: "#c9e6ff",
  green: "#a6d2ff",
  teal: "#b3d2ff",
  sky: "#adceff",
  sapphire: "#97bcf9",
  blue: "#89b4fa",
  lavender: "#a1c4fe",
  text: "#cdd6f4",
  subtext1: "#bac2de",
  subtext0: "#a6adc8",
  overlay2: "#9399b2",
  overlay1: "#7f849c",
  overlay0: "#6c7086",
  surface2: "#585b70",
  surface1: "#45475a",
  surface0: "#313244",
  base: "#1e1e2e",
  mantle: "#181825",
  crust: "#11111b",
};
// END_THEME palette
const DEFAULTS = {
  api: "ollama", // "ollama" -> POST /api/embed, "openai" -> POST /v1/embeddings (llama.cpp, vLLM, ...)
  endpoint: "http://localhost:11434",
  model: "qwen3-embedding:0.6b",
  mode: "auto", // "auto": Tree Style Tab, else Waterfox tree tabs, else native groups; or "tst" | "waterfox" | "groups"
  groupRoots: true, // wrap each top-level tree in a native tab group named for its topic
  thresholds: null, // nested cosine-similarity cut points, coarse -> fine; null = the model's profile below
  minSize: 2,
  groups: "", // optional comma-separated group names to sort tabs into; empty = discover groups automatically
  content: true, // embed page content (meta description, h1, body snippet), not just title + host
};
// Per-model embedding input format and cut points. Measured on a 48-tab labelled set (see README):
// the task prefix/instruction matters a lot (Qwen3 ARI 0.70 -> 0.88 with it), and similarity scales differ
// per model, so thresholds are per model. Three values = three nesting levels, tuned for more, smaller
// top-level groups than the best flat cut. Unknown models get no prefix and the generic thresholds.
const TASK = "Group browser tabs by the project or task the user is working on";
const PROFILES = [
  { match: /qwen3-embedding/i, prefix: (t) => `Instruct: ${TASK}\nQuery:${t}`, thresholds: [0.56, 0.63, 0.72] },
  { match: /embeddinggemma/i, prefix: (t) => `task: clustering | query: ${t}`, thresholds: [0.74, 0.8, 0.87] },
  { match: /nomic/i, prefix: (t) => `clustering: ${t}`, thresholds: [0.7, 0.78, 0.86] },
];
const GENERIC = { prefix: (t) => t, thresholds: [0.5, 0.65, 0.8] };
const MAX_LEVELS = 3;
const profileFor = (model) => PROFILES.find((p) => p.match.test(model)) || GENERIC;
const COLORS = ["blue", "red", "yellow", "green", "pink", "purple", "cyan", "orange"];

// The tab each tab was opened from, recorded at creation. openerTabId can't be read at organize time:
// Waterfox mirrors our own nesting into it, which would feed our last result back into the next one.
const naturalOpener = new Map(); // tabId -> opener tabId
const openersLoaded = browser.storage.session?.get("openers")
  .then((r) => { for (const [k, v] of Object.entries(r.openers || {})) naturalOpener.set(Number(k), v); })
  .catch(() => {});
const saveOpeners = () => browser.storage.session?.set({ openers: Object.fromEntries(naturalOpener) }).catch(() => {});
browser.tabs.onCreated.addListener((tab) => {
  if (tab.openerTabId == null) return;
  naturalOpener.set(tab.id, tab.openerTabId);
  saveOpeners();
});
browser.tabs.onRemoved.addListener((id) => { if (naturalOpener.delete(id)) saveOpeners(); });

const vecCache = new Map(); // "model|text" -> embedding

async function getSettings() {
  const s = { ...DEFAULTS, ...(await browser.storage.local.get(Object.keys(DEFAULTS))) };
  const ts = Array.isArray(s.thresholds) && s.thresholds.length ? s.thresholds : profileFor(s.model).thresholds;
  s.thresholds = [...ts].sort((a, b) => a - b).slice(0, MAX_LEVELS);
  return s;
}

// Persistent embedding cache (IndexedDB), so re-organizing only embeds new or changed tabs. Entries
// are keyed by model + exact input text, so a model or prompt change never reads stale vectors.
// Least recently used entries are dropped past MAX_CACHE. All of it is best-effort.
const MAX_CACHE = 4000;
let dbp;
const db = () => (dbp ??= new Promise((res, rej) => {
  const r = indexedDB.open("tab-clusterer", 1);
  r.onupgradeneeded = () => r.result.createObjectStore("vec").createIndex("t", "t");
  r.onsuccess = () => res(r.result);
  r.onerror = () => rej(r.error);
}));

async function cacheGet(keys) {
  const st = (await db()).transaction("vec").objectStore("vec");
  return Promise.all(keys.map((k) => new Promise((res) => {
    const q = st.get(k);
    q.onsuccess = () => res(q.result?.vec);
    q.onerror = () => res(undefined);
  })));
}

async function cachePut(entries) {
  const tx = (await db()).transaction("vec", "readwrite");
  const now = Date.now();
  for (const [k, vec] of entries) tx.objectStore("vec").put({ vec, t: now }, k);
  await new Promise((res) => { tx.oncomplete = tx.onerror = tx.onabort = res; });
}

async function cachePrune() {
  const st = (await db()).transaction("vec", "readwrite").objectStore("vec");
  const count = await new Promise((res) => { const q = st.count(); q.onsuccess = () => res(q.result); q.onerror = () => res(0); });
  let drop = count - MAX_CACHE;
  if (drop <= 0) return;
  st.index("t").openCursor().onsuccess = (e) => {
    const c = e.target.result;
    if (c && drop-- > 0) { c.delete(); c.continue(); }
  };
}

async function embed(texts, s) {
  const key = (t) => `${s.model}|${t}`;
  let missing = [...new Set(texts.filter((t) => !vecCache.has(key(t))))];

  if (missing.length) {
    try {
      const hits = await cacheGet(missing.map(key));
      const touched = [];
      missing = missing.filter((t, i) => {
        if (!hits[i]) return true;
        vecCache.set(key(t), hits[i]);
        touched.push([key(t), hits[i]]);
        return false;
      });
      if (touched.length) await cachePut(touched); // refresh recency
    } catch (e) {
      console.warn("Tab Clusterer: embedding cache unavailable:", e);
    }
  }

  for (let i = 0; i < missing.length; i += 32) {
    const batch = missing.slice(i, i + 32);
    const base = s.endpoint.replace(/\/$/, "");
    const url = s.api === "ollama" ? `${base}/api/embed` : `${base}/v1/embeddings`;
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: s.model, input: batch }),
    });
    if (!res.ok) throw new Error(`Embedding server returned ${res.status}: ${await res.text()}`);
    const json = await res.json();
    const vecs = (s.api === "ollama" ? json.embeddings : json.data.map((d) => d.embedding)).map((v) => Float32Array.from(v));
    batch.forEach((t, k) => vecCache.set(key(t), vecs[k]));
    try { await cachePut(batch.map((t, k) => [key(t), vecs[k]])); } catch {}
  }
  if (missing.length) cachePrune().catch(() => {});
  return texts.map((t) => vecCache.get(key(t)));
}

const detailCache = new Map(); // url -> page summary

// Pull a short summary (h1, meta description, body snippet) out of each tab. Pages that can't be
// scripted (discarded, about:, still loading) just yield "".
async function pageDetails(tabs) {
  const grab = () => {
    const meta = (sel) => document.querySelector(sel)?.content?.trim() || "";
    const h1 = document.querySelector("h1")?.textContent?.trim() || "";
    const desc = meta('meta[name="description"]') || meta('meta[property="og:description"]');
    const root = document.querySelector("article, main") || document.body;
    const body = (root?.innerText || "").slice(0, 2000).replace(/\s+/g, " ").trim().slice(0, 300);
    return [h1, desc, body].filter(Boolean).join(" | ");
  };
  return Promise.all(tabs.map(async (t) => {
    if (detailCache.has(t.url)) return detailCache.get(t.url);
    let d = "";
    try {
      const r = await Promise.race([
        browser.scripting.executeScript({ target: { tabId: t.id }, func: grab }),
        new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), 3000)),
      ]);
      d = r?.[0]?.result || "";
    } catch {}
    if (d) detailCache.set(t.url, d);
    return d;
  }));
}

// Wrap the text in the model's task prefix/instruction.
function embedText(text, detail, s) {
  return profileFor(s.model).prefix(detail ? `${text} - ${detail}` : text);
}

function tabText(tab) {
  let host = "";
  try { host = new URL(tab.url).hostname.replace(/^www\./, ""); } catch {}
  return `${tab.title || ""} (${host})`;
}

const TST_ID = "treestyletab@piro.sakura.ne.jp";

async function tstSend(msg) {
  return browser.runtime.sendMessage(TST_ID, msg);
}

// Tree Style Tab backend, or null if TST is absent. `nested` = tabs that already have a parent.
async function tstBackend(windowId) {
  try {
    await tstSend({ type: "register-self", name: "Tab Clusterer" });
    const tree = await tstSend({ type: "get-light-tree", window: windowId, tabs: "*" });
    return {
      name: "tst",
      nested: new Set(tree.filter((t) => t.ancestorTabIds?.length).map((t) => t.id)),
      attach: (parent, child) => tstSend({ type: "attach", parent, child }),
      detach: (child) => tstSend({ type: "detach", tab: child }),
    };
  } catch {
    return null;
  }
}

// Waterfox's built-in tree tabs (browser.tabs.verticalTabs.tree.enabled). It mirrors a tab's
// openerTabId into the tree, so setting the opener on an existing tab nests it under that parent
// and -1 detaches it. Both tabs must be unpinned and in the same native group.
async function waterfoxBackend(tabs) {
  const info = await browser.runtime.getBrowserInfo?.().catch(() => null);
  if (info?.name !== "Waterfox") return null;
  return {
    name: "waterfox",
    nested: new Set(tabs.filter((t) => t.openerTabId != null).map((t) => t.id)),
    attach: (parent, child) => browser.tabs.update(child, { openerTabId: parent }),
    detach: (child) => browser.tabs.update(child, { openerTabId: -1 }),
  };
}

async function pickBackend(mode, windowId, tabs) {
  if (mode === "groups") return null;
  if (mode !== "waterfox") {
    const tst = await tstBackend(windowId);
    if (tst || mode === "tst") return tst;
  }
  return waterfoxBackend(tabs);
}

// Turn a nested cluster into parent/child attachments. Returns the node's head tab index.
// The head of a node is also the head of the child containing it, so it is never attached twice.
async function placeTree(node, vecs, tabs, forcedHead, stats, backend) {
  const head = forcedHead ?? representative(vecs, node.members);
  for (const child of node.children) {
    if (child.members.includes(head)) {
      await placeTree(child, vecs, tabs, head, stats, backend);
    } else {
      const ch = await placeTree(child, vecs, tabs, undefined, stats, backend);
      await backend.attach(tabs[head].id, tabs[ch].id);
      stats.attached++;
    }
  }
  if (!node.children.length) {
    for (const m of node.members) {
      if (m === head) continue;
      await backend.attach(tabs[head].id, tabs[m].id);
      stats.attached++;
    }
  }
  return head;
}

function depthOf(node) {
  return 1 + Math.max(0, ...node.children.map(depthOf));
}

function tabHost(tab) {
  try { return new URL(tab.url).hostname.replace(/^www\./, ""); } catch { return ""; }
}

// Name each root from its own tabs. KeyBERT-style: embed candidate phrases from the member titles
// and take the one closest to the cluster centroid, so a name is always words that are really in
// the tabs. A host that dominates the cluster ("github") is a candidate too. Falls back to
// c-TF-IDF terms, then to the central tab's title, if embedding the candidates fails.
async function nameRoots(roots, tabs, vecs, s) {
  const clean = tabs.map((t) => cleanTitle(t.title || "", tabHost(t)));
  const central = (r) => clean[representative(vecs, r.members)].split(/\s+/).slice(0, 4).join(" ") || "misc";
  const tfidf = labelClusters(roots.map((r) => r.members.map((i) => clean[i]).join(" ")));

  const plans = roots.map((r) => {
    const cands = candidatePhrases(r.members.map((i) => clean[i]));
    const host = dominantHost(r.members.map((i) => tabHost(tabs[i])));
    if (host && !cands.some((c) => c.phrase === host)) cands.push({ phrase: host, df: r.members.length });
    return { cands, host };
  });

  let candVecs;
  try {
    const all = [...new Set(plans.flatMap((p) => p.cands.map((c) => c.phrase)))];
    const vs = await embed(all.map((p) => embedText(p, "", s)), s);
    candVecs = new Map(all.map((p, i) => [p, vs[i]]));
  } catch (e) {
    console.warn("Tab Clusterer: candidate embedding failed, using keyword labels:", e);
  }

  return roots.map((r, i) => {
    const { cands, host } = plans[i];
    if (candVecs && cands.length) {
      const label = pickLabel(cands, cands.map((c) => candVecs.get(c.phrase)), centroid(vecs, r.members), host || null);
      if (label) return titleCase(label);
    }
    return tfidf[i] !== "misc" ? titleCase(tfidf[i]) : central(r);
  });
}

// Every run starts from scratch: all unpinned web tabs are pulled out of their native groups and
// tree parents and clustered again. Pinned tabs can't be grouped or nested, so they stay put.
async function organize() {
  const s = await getSettings();
  const all = await browser.tabs.query({ currentWindow: true, pinned: false });
  const windowId = all[0]?.windowId;
  const backend = await pickBackend(s.mode, windowId, all);

  const tabs = all.filter((t) => /^https?:|^file:/.test(t.url || ""));
  if (tabs.length < 2) return { tabs: tabs.length, groups: [] };

  const texts = tabs.map(tabText);
  const details = s.content && browser.scripting ? await pageDetails(tabs) : tabs.map(() => "");
  const vecs = await embed(texts.map((t, i) => embedText(t, details[i], s)), s); // before touching tabs, so a server error leaves them untouched
  await openersLoaded;
  const bonus = structuralBonus(tabs.map((t) => ({ url: t.url, id: t.id, opener: naturalOpener.get(t.id) })));
  let roots, labels;
  const wanted = [...new Set(String(s.groups || "").split(",").map((g) => g.trim()).filter(Boolean))];
  if (wanted.length) {
    // User-supplied groups: every tab goes to its closest group, so nothing is left out.
    const gvecs = await embed(wanted.map((g) => embedText(g, "", s)), s);
    const nodes = assignToGroups(vecs, gvecs);
    roots = nodes.filter((n) => n.members.length);
    labels = wanted.filter((_, i) => nodes[i].members.length);
  } else {
    roots = hierarchy(vecs, s.thresholds, bonus).filter((n) => n.members.length >= s.minSize);
    labels = await nameRoots(roots, tabs, vecs, s);
  }

  const grouped = tabs.filter((t) => (t.groupId ?? -1) !== -1).map((t) => t.id);
  if (grouped.length && browser.tabs.ungroup) await browser.tabs.ungroup(grouped);
  if (backend) {
    // Detach everything nested, not just the web tabs: a leftover child of a regrouped tab
    // would be stranded outside its parent's group.
    for (const t of all) if (backend.nested.has(t.id)) await backend.detach(t.id);
  }

  const canGroup = typeof browser.tabs.group === "function";

  if (backend) {
    const useGroups = s.groupRoots && canGroup;
    const stats = { attached: 0 };
    for (const [ri, root] of roots.entries()) {
      // Group first: Waterfox only nests tabs that share a native group.
      if (useGroups) {
        const groupId = await browser.tabs.group({ tabIds: root.members.map((i) => tabs[i].id) });
        await browser.tabGroups?.update(groupId, { title: labels[ri], color: COLORS[ri % COLORS.length] });
      }
      await placeTree(root, vecs, tabs, undefined, stats, backend);
    }
    return {
      tabs: tabs.length, tree: backend.name, attached: stats.attached, grouped: useGroups,
      groups: roots.map((r, ri) => ({ label: labels[ri], root: tabs[representative(vecs, r.members)].title, size: r.members.length, depth: depthOf(r) })),
    };
  }

  const result = [];
  for (const [ci, root] of roots.entries()) {
    const ids = root.members.map((i) => tabs[i].id);
    if (canGroup) {
      const groupId = await browser.tabs.group({ tabIds: ids });
      await browser.tabGroups?.update(groupId, { title: labels[ci], color: COLORS[ci % COLORS.length] });
    } else {
      // No tab groups API: at least make each cluster contiguous at the end of the strip.
      await browser.tabs.move(ids, { index: -1 });
    }
    result.push({ label: labels[ci], size: ids.length });
  }
  return { tabs: tabs.length, groups: result, grouped: canGroup };
}

let running = null;

// Single entry point for the popup button and the keyboard shortcut. Concurrent calls share one run.
function runOrganize() {
  running ??= organize()
    .catch((e) => ({ error: String(e.message || e) }))
    .finally(() => { running = null; });
  return running;
}

async function badge(text, color) {
  await browser.action.setBadgeBackgroundColor({ color });
  await browser.action.setBadgeText({ text });
}

// The shortcut has no popup to report into, so show progress on the toolbar button.
browser.commands.onCommand.addListener(async (command) => {
  // The switcher is the popup itself; openPopup is allowed because a shortcut is a user action.
  if (command === "quick-switch") return browser.action.openPopup();
  if (command !== "organize-tabs") return;
  await badge("...", THEME.blue);
  const r = await runOrganize();
  if (r.error) console.error("Tab Clusterer:", r.error);
  await badge(r.error ? "!" : String(r.groups.length), r.error ? THEME.red : THEME.green);
  setTimeout(() => browser.action.setBadgeText({ text: "" }), 4000);
});

browser.runtime.onMessage.addListener((msg) => {
  if (msg?.type === "organize") return runOrganize();
});

// Right-click a tab -> copy the URLs of every multi-selected (highlighted) tab in its window, one per line.
// The clicked tab is always highlighted when it's the only selection, so this also copies a single link.
browser.menus.removeAll().then(() => browser.menus.create({
  id: "copy-tab-links",
  title: "Copy Links of Selected Tabs",
  contexts: ["tab"],
}));

browser.menus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "copy-tab-links") return;
  const selected = await browser.tabs.query({ windowId: tab.windowId, highlighted: true });
  const text = selected.map((t) => t.url).filter(Boolean).join("\n");
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    // Fallback for when the async clipboard API is refused in this context.
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.append(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  await badge(String(selected.length), THEME.green);
  setTimeout(() => browser.action.setBadgeText({ text: "" }), 2000);
});
