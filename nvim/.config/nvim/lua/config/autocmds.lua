-- Autocmds are automatically loaded on the VeryLazy event
-- Default autocmds that are always set: https://github.com/LazyVim/LazyVim/blob/main/lua/lazyvim/config/autocmds.lua
--
-- Add any additional autocmds here
-- with `vim.api.nvim_create_autocmd`
--
-- Or remove existing autocmds by their group name (which is prefixed with `lazyvim_` for the defaults)
-- e.g. vim.api.nvim_del_augroup_by_name("lazyvim_wrap_spell")

-- ОМ: палитра из om-theme (~/.config/om/nvim-theme.lua), если сгенерирована
local om_theme = vim.fn.expand("~/.config/om/nvim-theme.lua")
if vim.fn.filereadable(om_theme) == 1 then
  vim.api.nvim_create_autocmd({ "ColorScheme", "VimEnter" }, {
    callback = function()
      pcall(dofile, om_theme)
    end,
  })
end
