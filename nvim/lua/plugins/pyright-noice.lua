return {
  {
    "folke/noice.nvim",
    opts = function(_, opts)
      opts.routes = opts.routes or {}
      table.insert(opts.routes, 1, {
        filter = {
          event = "lsp",
          kind = "progress",
          cond = function(message)
            local progress = message.opts and message.opts.progress
            return progress ~= nil and progress.client == "pyright"
          end,
        },
        opts = { skip = true },
      })
    end,
  },
}
