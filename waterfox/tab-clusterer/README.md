# Tab Clusterer

Waterfox extension that embeds each tab (title + host) with a local model and groups tabs
by topic using average-linkage agglomerative clustering. Groups are named from distinctive
title terms. Tabs that are pinned or already in a group are left alone.

## Setup (AMD 780M iGPU)

Embeddings come from a local Ollama so the GPU does the work. It does not run as an always-on daemon:
`~/.dotfiles/ollama/install.sh` installs systemd user units where a socket on `localhost:11434` starts
Ollama on the first request and `systemd-socket-proxyd` stops it again after 5 idle minutes. The
extension just talks to `http://localhost:11434`; the first click after an idle period takes a few
extra seconds while the model loads. See `../../ollama/` (`install.sh`, `status.sh`, `pull-model.sh`).

Any other OpenAI-compatible embedding server also works (e.g. `llama-server --embedding`): set API to
"OpenAI-compatible" and the endpoint in the popup.

## Load

`about:debugging#/runtime/this-firefox` -> Load Temporary Add-on -> pick `manifest.json`.
Or `npx web-ext run --firefox=waterfox`. For permanent install, sign it or use a Waterfox
build/profile with `xpinstall.signatures.required=false`.

## Custom groups

Type a comma-separated list in the popup's "Groups" box (e.g. `School, Work, Shopping`) and Organize
embeds each name and files every tab under its closest group; empty groups are skipped. Leave it blank
and the extension discovers groups by clustering as before. More descriptive names ("Linux
configuration" over "Linux") match better.

## Shortcut

`Ctrl+Alt+O` runs "Organize tabs" without opening the popup. The toolbar icon shows `...` while it
works, then the number of groups made (green) or `!` on error (details in the extension's console at
`about:debugging`). Rebind it at `about:addons` -> gear -> Manage Extension Shortcuts.

## Quick tab switcher

`Ctrl+Alt+S` (or clicking the toolbar button) opens a search box over every open tab in every window.
Type to filter by title or URL (space-separated words must all match, fuzzy subsequences allowed),
`Enter` jumps to the top result, `Up`/`Down` or `Ctrl+N`/`Ctrl+P`/`Ctrl+J`/`Ctrl+K` move the selection,
`Esc` closes. With an empty box, tabs are listed most recently used first. The Organize button and
settings are below the list.

## Trees

Tabs are nested into a multi-level tree: the coarsest threshold makes the top-level topics and each
finer threshold splits them into sub-topics. The parent of each cluster is its most central tab.
Backends, in `auto` order:

1. **Tree Style Tab**, if installed (`attach` messages).
2. **Waterfox built-in tree tabs** (`browser.tabs.verticalTabs.tree.enabled = true`). Waterfox
   mirrors `openerTabId` into its tree, so the extension nests a tab with
   `tabs.update(id, {openerTabId: parent})`. If the pref is off this only sets openers and nothing
   visibly nests.
3. **Native tab groups** (flat, coarsest level) otherwise, or when Mode is "Native tab groups only".

With "Put each tree in a tab group" (default on), every top-level tree is also wrapped in a native tab
group titled with the topic's most distinctive words, so the tree's purpose is visible. Groups are
created before nesting because Waterfox only nests tabs that share a group.

Each run starts from scratch: every unpinned web tab is pulled out of its tab group and tree parent
and clustered again, so manual groups and tab nesting (including tabs Waterfox nested under the tab
that opened them) are replaced. Pinned tabs and non-http(s) tabs (about:, etc.) are left alone.

## Categorization

- **Page content**: each tab is embedded from title + host + h1 + meta description + a 300-char body
  snippet (via `scripting`, needs `<all_urls>`). Discarded or unscriptable tabs fall back to title + host.
  Inputs are wrapped in the model's task prefix/instruction (`PROFILES` in `background.js`).
- **Group names** (no generative model): site suffixes like "- YouTube" are stripped from titles, then 1-3
  word phrases are pulled from the member titles (plus the host when one site dominates the cluster).
  Each phrase is embedded and the one closest to the cluster centroid wins (KeyBERT-style), so a name is
  always words really present in the tabs. If embedding fails it falls back to c-TF-IDF terms, then to
  the central tab's title.

## New tabs

The extension doesn't touch new tabs. For Ctrl+T to open beside the current tab at the same level, set
`browser.tabs.verticalTabs.tree.autoAttach` to `2` in `about:config` (Waterfox's own sibling option).

## Embedding model

Default `qwen3-embedding:0.6b` (`ollama/pull-model.sh`); `embeddinggemma` and `nomic-embed-text` also have
profiles. On a 48-tab labelled set (8 topics, deliberately mixing youtube/github/reddit across topics),
best adjusted Rand index: Qwen3 with instruction 0.88, EmbeddingGemma with prefix 0.85, nomic 0.75; without
the task prefix both Qwen3 and Gemma drop to ~0.70. Small synthetic set, so treat it as a rough guide.

## Structural signals

Text similarity gets a small bonus for tabs of the same repo (`github.com/org/repo/...`, also gitlab,
huggingface) and for tabs opened from one another (+0.2 direct, +0.1 siblings). Openers are recorded when
a tab is created, since `openerTabId` also holds the nesting this extension applies. Sharing only a host
gets no bonus: it lowered accuracy in testing.

## Embedding cache

Vectors are cached in IndexedDB by model + exact input text (4000 entries, least recently used dropped),
so re-organizing only embeds new or changed tabs. Switching models or editing the prompt never reuses stale
vectors.

## Tuning

Up to 3 cosine-similarity cut points, coarse to fine (so at most 3 nesting levels). Leave the field blank
to use the model's profile: Qwen3 `0.56, 0.63, 0.72`, which on the test set gave 11 top-level groups for 8
topics. Raise values for more, tighter groups; lower for fewer, broader ones. Similarity scales differ per
model, so thresholds do not transfer between models. A single value gives a flat grouping.

## Shortcut conflicts

Waterfox hardcodes `Ctrl+Alt+T` (toggle private tab) and `Ctrl+Alt+P` (new private tab) in a
capture-phase key listener (`PrivateTab.sys.mjs`), so extension shortcuts can't override them and
they can't be unmapped from settings. Avoid those two keys. Firefox only applies a manifest's
`suggested_key` on first install; if you change it later, set it at `about:addons` -> gear ->
Manage Extension Shortcuts.
