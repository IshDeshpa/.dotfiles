const FIELDS = ["api", "endpoint", "model", "mode", "groupRoots", "thresholds", "minSize", "content", "groups"];
const $ = (id) => document.getElementById(id);

(async () => {
  const saved = await browser.storage.local.get(FIELDS);
  const defaults = { api: "ollama", endpoint: "http://localhost:11434", model: "qwen3-embedding:0.6b", mode: "auto", groupRoots: true, thresholds: "", minSize: 2, content: true, groups: "" };
  for (const f of FIELDS) {
    const v = saved[f] ?? defaults[f];
    if ($(f).type === "checkbox") $(f).checked = v;
    else $(f).value = Array.isArray(v) ? v.join(", ") : v ?? "";
  }
})();

for (const f of FIELDS) {
  $(f).addEventListener("change", () => {
    let v = $(f).type === "checkbox" ? $(f).checked : $(f).type === "number" ? Number($(f).value) : $(f).value;
    if (f === "thresholds") {
      v = v.split(",").map(Number).filter((x) => x > 0 && x < 1).slice(0, 3);
      if (!v.length) return browser.storage.local.remove("thresholds"); // back to the model's defaults
    }
    browser.storage.local.set({ [f]: v });
  });
}

$("go").addEventListener("click", async () => {
  $("out").textContent = "Embedding and clustering...";
  const r = await browser.runtime.sendMessage({ type: "organize" });
  if (r?.error) { $("out").textContent = "Error: " + r.error; return; }
  $("out").textContent = r.groups.length
    ? (r.tree
        ? `${r.tabs} tabs -> ${r.groups.length} ${r.grouped ? "grouped " : ""}trees (${r.tree}), ${r.attached} nested:\n` +
          r.groups.map((g) => `  ${g.label} (${g.size} tabs, ${g.depth} levels)`).join("\n")
        : `${r.tabs} tabs -> ${r.groups.length} groups${r.grouped ? "" : " (moved, no tab groups API)"}:\n` +
          r.groups.map((g) => `  ${g.label} (${g.size})`).join("\n"))
    : "Nothing to group.";
});
