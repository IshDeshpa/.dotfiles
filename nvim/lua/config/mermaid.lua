-- Renders ```mermaid fences in markdown buffers to PNG (via mermaid-cli) and
-- shows them inline below the fence with image.nvim. Renders are cached by
-- content hash under stdpath("cache")/mermaid, so unchanged diagrams are free.
--
-- Requires: `npm i -g @mermaid-js/mermaid-cli` (provides `mmdc`) and a
-- terminal supported by image.nvim (kitty, ghostty, wezterm, ...).
local M = {}

-- mermaid-cli's bundled Chrome is often missing; point it at a system browser
-- via a puppeteer config (see ~/.config/mermaid/puppeteer.json).
local puppeteer_config = vim.fn.expand("~/.config/mermaid/puppeteer.json")

M.cmd = { "mmdc" }
if vim.uv.fs_stat(puppeteer_config) then
  vim.list_extend(M.cmd, { "-p", puppeteer_config })
end

local cache_dir = vim.fn.stdpath("cache") .. "/mermaid"
local images = {} -- buf -> list of image.nvim Image objects
local generation = {} -- buf -> counter; stale async renders are dropped
local pending = {} -- buf -> defer timer

local function fences(buf)
  local blocks, current = {}, nil
  for i, line in ipairs(vim.api.nvim_buf_get_lines(buf, 0, -1, false)) do
    if not current and line:match("^%s*```mermaid%s*$") then
      current = { body = {}, index = #blocks + 1 }
    elseif current and line:match("^%s*```%s*$") then
      current.stop = i -- 1-based line of the closing fence
      table.insert(blocks, current)
      current = nil
    elseif current then
      table.insert(current.body, line)
    end
  end
  return blocks
end

-- Path next to the markdown file: <name>.png for the first diagram,
-- <name>-N.png for the Nth.
local function sidecar_path(buf, index)
  local md = vim.api.nvim_buf_get_name(buf)
  if md == "" then
    return nil
  end
  local base = vim.fn.fnamemodify(md, ":p:r")
  return index == 1 and base .. ".png" or base .. "-" .. index .. ".png"
end

local function render(block, callback)
  local text = table.concat(block.body, "\n") .. "\n"
  local hash = vim.fn.sha256(text)
  local png = cache_dir .. "/" .. hash .. ".png"
  if vim.uv.fs_stat(png) then
    return callback(png)
  end

  vim.fn.mkdir(cache_dir, "p")
  local src = cache_dir .. "/" .. hash .. ".mmd"
  vim.fn.writefile(vim.split(text, "\n", { plain = true }), src)

  local cmd = vim.list_extend(vim.deepcopy(M.cmd), { "-i", src, "-o", png, "-s", "2", "-b", "white" })
  vim.system(cmd, { text = true }, function(result)
    vim.schedule(function()
      if result.code == 0 then
        callback(png)
      else
        vim.notify("mermaid: render failed\n" .. (result.stderr or ""), vim.log.levels.WARN)
      end
    end)
  end)
end

function M.clear(buf)
  generation[buf] = (generation[buf] or 0) + 1
  for _, image in ipairs(images[buf] or {}) do
    image:clear()
  end
  images[buf] = {}
end

function M.refresh(buf)
  if not vim.api.nvim_buf_is_valid(buf) or vim.bo[buf].filetype ~= "markdown" then
    return
  end
  M.clear(buf)

  local win = vim.fn.bufwinid(buf)
  if win == -1 then
    return
  end

  local gen = generation[buf]
  for _, block in ipairs(fences(buf)) do
    render(block, function(png)
      if generation[buf] ~= gen or not vim.api.nvim_buf_is_valid(buf) then
        return
      end
      local target = sidecar_path(buf, block.index)
      if target then
        vim.uv.fs_copyfile(png, target)
      end
      local image = require("image").from_file(png, {
        buffer = buf,
        window = win,
        with_virtual_padding = true,
        -- Anchor below the closing fence (y is the 0-based buffer line).
        y = block.stop - 1,
      })
      if image then
        image:render()
        table.insert(images[buf], image)
      end
    end)
  end
end

-- Debounced so typing doesn't re-render on every keystroke.
function M.schedule(buf, delay)
  if pending[buf] then
    pending[buf]:stop()
    pending[buf]:close()
  end
  pending[buf] = vim.defer_fn(function()
    pending[buf] = nil
    M.refresh(buf)
  end, delay or 300)
end

local group = vim.api.nvim_create_augroup("MermaidInline", { clear = true })

vim.api.nvim_create_autocmd({ "BufEnter", "BufWritePost", "TextChanged", "InsertLeave" }, {
  group = group,
  pattern = "*.md",
  callback = function(event)
    M.schedule(event.buf)
  end,
})

vim.api.nvim_create_autocmd("BufWipeout", {
  group = group,
  callback = function(event)
    M.clear(event.buf)
    generation[event.buf] = nil
    images[event.buf] = nil
  end,
})

vim.api.nvim_create_user_command("MermaidRefresh", function()
  M.refresh(vim.api.nvim_get_current_buf())
end, { desc = "Re-render mermaid diagrams in this buffer" })

return M
