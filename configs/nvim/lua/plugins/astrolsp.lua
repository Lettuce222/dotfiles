---@type LazySpec
return {
  "AstroNvim/astrolsp",
  opts = {
    -- Conform already formats on save and falls back to LSP.
    autocmds = { lsp_auto_format = false },
    servers = { "rubocop" },
    config = {
      rubocop = {
        root_dir = function(path)
          local root = vim.fs.root(path, "Gemfile")
          if root and vim.uv.fs_stat(root .. "/.rubocop.yml") then return root end
        end,
        cmd = {
          "mise",
          "exec",
          "--",
          "bundle",
          "exec",
          "rubocop",
          "--lsp",
          "--config",
          vim.fn.stdpath "config" .. "/rubocop.yml",
        },
        on_new_config = function(config, root)
          config.cmd_env = { BUNDLE_WITH = "lint", NVIM_RUBOCOP_CONFIG = root .. "/.rubocop.yml" }
        end,
        init_options = { layoutMode = true },
      },
    },
  },
}
