-- Formatter configuration using conform.nvim

---@type LazySpec
return {
  "stevearc/conform.nvim",
  event = { "BufWritePre" },
  cmd = { "ConformInfo" },
  opts = {
    formatters_by_ft = {
      -- Lua: stylua (uses .stylua.toml in nvim config)
      lua = { "stylua" },

      -- Shell: shfmt
      sh = { "shfmt" },
      bash = { "shfmt" },
      zsh = { "shfmt" },

      -- Fish: fish_indent (built-in)
      fish = { "fish_indent" },

      eruby = { "htmlbeautifier" },

      -- TOML: taplo
      toml = { "taplo" },

      -- Web files: prettier via npx
      html = { "prettier" },
      css = { "prettier" },
      javascript = { "prettier" },
      javascriptreact = { "prettier" },
      typescript = { "prettier" },
      typescriptreact = { "prettier" },

      -- YAML: prettier via npx
      yaml = { "prettier" },
      yml = { "prettier" },

      -- JSON: prettier via npx
      json = { "prettier" },
      jsonc = { "prettier" },

      -- Markdown: prettier via npx
      markdown = { "prettier" },
    },
    -- Format on save
    format_on_save = {
      timeout_ms = 3000,
      lsp_format = "fallback",
    },
    formatters = {
      htmlbeautifier = {
        condition = function(_, ctx) return vim.endswith(ctx.filename, ".html.erb") end,
        args = { "--stop-on-errors", "--keep-blank-lines", "1" },
      },
      prettier = {
        command = "npx",
        args = { "prettier", "--stdin-filepath", "$FILENAME" },
      },
    },
  },
}
