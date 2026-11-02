-- Toggle how clangd parses .cu files: as CUDA (the project .clangd default) or as host C++.
--
-- clangd reads user config from $XDG_CONFIG_HOME/clangd/config.yaml when started with
-- --enable-config. That fragment is applied after the project .clangd, so a `-x c++`
-- override there replaces the `-x cuda` that .clangd adds for .cu files.
-- A mode switch points XDG_CONFIG_HOME at that mode's directory and restarts clangd.
local M = {}

local MODES = {
  cuda = {
    -- No overrides: the project .clangd keeps parsing .cu files as CUDA.
    config = "# CUDA mode: no overrides, the project .clangd applies.\n",
  },
  cpp = {
    config = table.concat({
      "If:",
      "  PathMatch: .*\\.cu",
      "CompileFlags:",
      "  Add: [-x, c++]",
      "",
    }, "\n"),
  },
}

local function mode_dir(mode)
  return vim.fn.stdpath("state") .. "/clangd-modes/" .. mode
end

-- Write every mode's config up front so switching never touches the project tree.
for mode, def in pairs(MODES) do
  local dir = mode_dir(mode) .. "/clangd"
  vim.fn.mkdir(dir, "p")
  vim.fn.writefile(vim.split(def.config, "\n", { plain = true }), dir .. "/config.yaml")
end

local function apply(mode)
  -- Keep the cmd flags LazyVim already sets; only add --enable-config so clangd reads user config.
  local cmd = vim.deepcopy(vim.lsp.config.clangd.cmd)
  if not vim.tbl_contains(cmd, "--enable-config") then
    table.insert(cmd, "--enable-config")
  end
  vim.lsp.config("clangd", {
    cmd = cmd,
    cmd_env = { XDG_CONFIG_HOME = mode_dir(mode) },
  })
end

function M.toggle()
  local next_mode = vim.g.clangd_parse_mode == "cpp" and "cuda" or "cpp"
  vim.g.clangd_parse_mode = next_mode
  apply(next_mode)

  -- Restart only if clangd is running; otherwise the next start picks up the new mode.
  -- `:lsp restart` reuses the old client's config, so start fresh from the resolved config.
  local clients = vim.lsp.get_clients({ name = "clangd" })
  if #clients > 0 then
    local bufs = {}
    for _, client in ipairs(clients) do
      vim.list_extend(bufs, vim.tbl_keys(client.attached_buffers))
      client:stop()
    end
    -- clangd takes a few seconds to shut down; poll instead of blocking the UI.
    local function start_when_gone(tries)
      if #vim.lsp.get_clients({ name = "clangd" }) > 0 and tries > 0 then
        return vim.defer_fn(function() start_when_gone(tries - 1) end, 100)
      end
      for _, buf in ipairs(bufs) do
        if vim.api.nvim_buf_is_valid(buf) then
          vim.lsp.start(vim.lsp.config.clangd, { bufnr = buf })
        end
      end
    end
    start_when_gone(100)
  end
  vim.notify("clangd parses .cu files as " .. (next_mode == "cpp" and "C++" or "CUDA"))
end

return M
