local wezterm = require 'wezterm'
local act = wezterm.action
local config = wezterm.config_builder()
local is_windows = wezterm.target_triple:find('windows', 1, true) ~= nil
local is_mac = wezterm.target_triple:find('apple-darwin', 1, true) ~= nil

config.color_scheme = 'Tokyo Night Storm'
config.colors = { split = '#414868' }
config.font = wezterm.font_with_fallback { 'UDEV Gothic NF', 'JetBrains Mono' }
config.font_size = 14.0
config.line_height = 1.10 -- Approximate Ghostty's extra 2 pixels across DPI settings.
config.default_cursor_style = 'SteadyBar'
config.scrollback_lines = 100000
config.hide_tab_bar_if_only_one_tab = true
config.window_close_confirmation = 'NeverPrompt'

config.keys = {
  { key = '\\', mods = 'CTRL', action = act.SplitHorizontal { domain = 'CurrentPaneDomain' } },
  { key = '-', mods = 'CTRL', action = act.SplitVertical { domain = 'CurrentPaneDomain' } },
}

if is_mac then
  config.send_composed_key_when_left_alt_is_pressed = false
  config.send_composed_key_when_right_alt_is_pressed = false

  -- The 20240203 release draws with OpenGL by default, which can crash after
  -- the screen is unlocked on macOS 26 (wezterm/wezterm#7291).
  config.front_end = 'WebGpu'

  -- Start the shell through login, as Ghostty and Terminal do. The approval
  -- hook of lazygtd (lazygtd-approval.py) looks for it above the TUI.
  config.default_prog = {
    '/usr/bin/login', '-flp', os.getenv 'USER',
    '/bin/bash', '--noprofile', '--norc', '-c', 'exec -l "${SHELL:-/bin/zsh}"',
  }
  -- Lua in this file can type into a pane, so an edit must not take effect in
  -- the running WezTerm by itself. Cmd+R reads the file again.
  config.automatically_reload_config = false

  -- The click that focuses the window also reaches the program in it, so one
  -- click opens a link in a TUI. It applies to every TUI, not only to links.
  config.swallow_mouse_click_on_window_focus = false

  -- Like Ghostty: no beep, and a notice only when the window is not focused.
  config.audible_bell = 'Disabled'
  config.notification_handling = 'SuppressFromFocusedPane'
  wezterm.on('bell', function(window, pane)
    if not window:is_focused() then
      window:toast_notification('WezTerm', pane:get_title(), nil, 4000)
    end
  end)

  -- Ghostty's default macOS keys that WezTerm lacks or uses for something else.
  local mac_keys = {
    -- Ctrl+J: a new line in Claude Code, Codex and lazygtd, also inside tmux.
    { key = 'Enter', mods = 'SHIFT', action = act.SendString '\n' },
    -- Leave these to the program (Option+Enter is a new line in Claude Code).
    { key = 'Enter', mods = 'ALT', action = act.DisableDefaultAssignment },
    { key = '=', mods = 'CTRL', action = act.DisableDefaultAssignment },
    { key = '0', mods = 'CTRL', action = act.DisableDefaultAssignment },
    -- Line editing
    { key = 'LeftArrow', mods = 'SUPER', action = act.SendString '\x01' },
    { key = 'RightArrow', mods = 'SUPER', action = act.SendString '\x05' },
    { key = 'Backspace', mods = 'SUPER', action = act.SendString '\x15' },
    { key = 'LeftArrow', mods = 'ALT', action = act.SendString '\x1bb' },
    { key = 'RightArrow', mods = 'ALT', action = act.SendString '\x1bf' },
    -- Splits, tabs and the window
    { key = 'd', mods = 'SUPER', action = act.SplitHorizontal { domain = 'CurrentPaneDomain' } },
    { key = 'D', mods = 'SUPER|SHIFT', action = act.SplitVertical { domain = 'CurrentPaneDomain' } },
    { key = '[', mods = 'SUPER', action = act.ActivatePaneDirection 'Prev' },
    { key = ']', mods = 'SUPER', action = act.ActivatePaneDirection 'Next' },
    { key = 'Enter', mods = 'SUPER|SHIFT', action = act.TogglePaneZoomState },
    { key = 'Enter', mods = 'SUPER', action = act.ToggleFullScreen },
    { key = 'w', mods = 'SUPER', action = act.CloseCurrentPane { confirm = false } },
    { key = 'w', mods = 'SUPER|ALT', action = act.CloseCurrentTab { confirm = false } },
    -- Scrollback and the command palette
    { key = 'k', mods = 'SUPER', action = act.ClearScrollback 'ScrollbackAndViewport' },
    { key = 'UpArrow', mods = 'SUPER', action = act.ScrollToPrompt(-1) },
    { key = 'DownArrow', mods = 'SUPER', action = act.ScrollToPrompt(1) },
    { key = 'P', mods = 'SUPER|SHIFT', action = act.ActivateCommandPalette },
  }
  for _, direction in ipairs { 'Left', 'Right', 'Up', 'Down' } do
    local arrow = direction .. 'Arrow'
    table.insert(mac_keys, { key = arrow, mods = 'SUPER|ALT', action = act.ActivatePaneDirection(direction) })
    table.insert(mac_keys, { key = arrow, mods = 'SUPER|CTRL', action = act.AdjustPaneSize { direction, 2 } })
  end
  for _, key in ipairs(mac_keys) do
    table.insert(config.keys, key)
  end
end

if is_windows then
  config.font_dirs = { wezterm.home_dir .. '/.local/share/wezterm/fonts' }
  local domains = wezterm.default_wsl_domains()
  for _, domain in ipairs(domains) do
    if domain.distribution == 'Ubuntu' then
      config.default_domain = domain.name
      domain.default_prog = {
        '/bin/bash', '-lc',
        'if command -v fish >/dev/null 2>&1; then exec fish; else exec bash -i; fi',
      }
      break
    end
  end
  config.wsl_domains = domains
end

-- Normal text selection and tmux mouse handling are preserved. Only an
-- intentional modifier-click may open a URL; reject file/other URI schemes.
local link_mod = is_mac and 'SUPER' or 'CTRL'
local left_up = { Up = { streak = 1, button = 'Left' } }
config.mouse_bindings = {
  { event = left_up, mods = 'NONE', action = act.CompleteSelection 'ClipboardAndPrimarySelection' },
  { event = left_up, mods = 'SHIFT', action = act.CompleteSelection 'ClipboardAndPrimarySelection' },
  { event = { Down = { streak = 1, button = 'Left' } }, mods = link_mod, action = act.Nop },
  { event = left_up, mods = link_mod, action = act.OpenLinkAtMouseCursor },
}
wezterm.on('open-uri', function(_, _, uri)
  return uri:lower():match('^https?://') ~= nil
end)

return config
