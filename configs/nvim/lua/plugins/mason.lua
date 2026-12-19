---@type LazySpec
return {
  {
    "WhoIsSethDaniel/mason-tool-installer.nvim",
    opts = { ensure_installed = { "htmlbeautifier" } },
  },
  {
    "jay-babu/mason-null-ls.nvim",
    -- Let Conform restrict htmlbeautifier to HTML templates.
    opts = { handlers = { htmlbeautifier = function() end } },
  },
}
