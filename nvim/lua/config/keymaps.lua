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

-- Close all buffers except the current one
vim.keymap.set("n", "<leader>bo", function()
  local cur = vim.api.nvim_get_current_buf()
  for _, b in ipairs(vim.api.nvim_list_bufs()) do
    if b ~= cur and vim.bo[b].buflisted then
      pcall(vim.api.nvim_buf_delete, b, {})
    end
  end
end, { desc = "Close all other buffers" })
