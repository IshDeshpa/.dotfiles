-- Keymaps are automatically loaded on the VeryLazy event
-- Default keymaps that are always set: https://github.com/LazyVim/LazyVim/blob/main/lua/lazyvim/config/keymaps.lua
-- Add any additional keymaps here
vim.keymap.set("n", "<leader><leader>", function()
  local session = package.loaded["live-share.session"]
  if session and session.role == "guest" then
    vim.cmd("LiveShareWorkspace")
    return
  end

  Snacks.picker.files({
    cwd = vim.uv.cwd(),   -- IMPORTANT: use uv.cwd()
    root = false,         -- disables root detection
  })
end, { desc = "Find Files (local or shared workspace)" })

-- Switch clangd between CUDA and host-C++ parsing of .cu files (see lua/config/clangd_mode.lua)
vim.keymap.set("n", "<leader>cp", function()
  require("config.clangd_mode").toggle()
end, { desc = "Toggle clangd .cu parse mode (CUDA / C++)" })

-- Open a URL in a vertical scratch buffer as raw markdown from `reader -o`
local function open_with_reader(url)
  local lines = vim.fn.systemlist({ "reader", "-o", url })
  if vim.v.shell_error ~= 0 then
    vim.notify("reader failed:\n" .. table.concat(lines, "\n"), vim.log.levels.ERROR)
    return
  end

  vim.cmd("tabnew")
  local buf = vim.api.nvim_get_current_buf()
  vim.api.nvim_buf_set_lines(buf, 0, -1, false, lines)
  vim.bo[buf].buftype = "nofile"
  vim.bo[buf].swapfile = false
  vim.bo[buf].filetype = "markdown"
  vim.bo[buf].modifiable = false

  -- Name the buffer after the page title (first "# " heading), falling back to the URL
  local title = url
  for _, line in ipairs(lines) do
    local heading = line:match("^#%s+(.+)$")
    if heading then
      title = vim.trim(heading)
      break
    end
  end

  -- Buffer names must be unique, so add a counter when the title is already taken
  local name = title
  local count = 1
  while not pcall(vim.api.nvim_buf_set_name, buf, name) do
    count = count + 1
    name = title .. " (" .. count .. ")"
  end
end

-- Open the WORD under the cursor with reader
local function open_cursor_with_reader()
  open_with_reader(vim.fn.expand("<cWORD>"))
end

-- Open the link on the system clipboard with reader
local function open_clipboard_with_reader()
  open_with_reader(vim.trim(vim.fn.getreg("+")))
end

-- Open the URL under the cursor with reader
vim.keymap.set("n", "gx", open_cursor_with_reader, { desc = "Open URL under cursor with reader" })

-- :Reader <url> opens a pasted link with reader; with no argument, it uses the system clipboard
vim.api.nvim_create_user_command("Reader", function(opts)
  if opts.args == "" then
    open_clipboard_with_reader()
  else
    open_with_reader(opts.args)
  end
end, { nargs = "?", desc = "Open URL with reader (defaults to the clipboard link)" })

-- Open the clipboard link with reader
vim.keymap.set("n", "<leader>or", open_clipboard_with_reader, { desc = "Open clipboard URL with reader" })

-- Close all buffers except the current one
vim.keymap.set("n", "<leader>bo", function()
  local cur = vim.api.nvim_get_current_buf()
  for _, b in ipairs(vim.api.nvim_list_bufs()) do
    if b ~= cur and vim.bo[b].buflisted then
      pcall(vim.api.nvim_buf_delete, b, {})
    end
  end
end, { desc = "Close all other buffers" })

