// Quick tab switcher: type to filter every open tab, Enter jumps to the selected one.
const q = document.getElementById("q");
const list = document.getElementById("list");
let tabs = [], shown = [], sel = 0;

function host(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}

function render() {
  list.replaceChildren(...shown.map((tab, i) => {
    const li = document.createElement("li");
    li.className = i === sel ? "sel" : "";
    const icon = document.createElement("img");
    icon.src = tab.favIconUrl && /^(https?:|data:)/.test(tab.favIconUrl) ? tab.favIconUrl : "icons/icon.svg";
    const title = document.createElement("span");
    title.className = "title";
    title.textContent = tab.title || tab.url;
    const meta = document.createElement("span");
    meta.className = "host";
    meta.textContent = host(tab.url);
    li.append(icon, title, meta);
    li.addEventListener("click", () => go(tab));
    return li;
  }));
  list.children[sel]?.scrollIntoView({ block: "nearest" });
}

function update() {
  shown = rankTabs(q.value, tabs);
  sel = 0;
  render();
}

async function go(tab) {
  await browser.tabs.update(tab.id, { active: true });
  await browser.windows.update(tab.windowId, { focused: true });
  window.close();
}

function move(d) {
  if (!shown.length) return;
  sel = (sel + d + shown.length) % shown.length;
  render();
}

q.addEventListener("input", update);
q.addEventListener("keydown", (e) => {
  const ctrl = e.ctrlKey && !e.altKey;
  if (e.key === "ArrowDown" || (ctrl && (e.key === "n" || e.key === "j"))) move(1);
  else if (e.key === "ArrowUp" || (ctrl && (e.key === "p" || e.key === "k"))) move(-1);
  else if (e.key === "Enter") { if (shown[sel]) go(shown[sel]); }
  else if (e.key === "Escape") window.close();
  else return;
  e.preventDefault();
});

(async () => {
  tabs = await browser.tabs.query({});
  update();
  q.focus();
})();
