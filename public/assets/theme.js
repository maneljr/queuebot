(() => {
  'use strict';
  const key = 'queuebot.theme';
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  const root = document.documentElement;
  let choice = null;
  let button;
  function readChoice() {
    try { choice = localStorage.getItem(key); } catch { /* Session-only preference. */ }
  }
  function apply() {
    const dark = choice === 'dark' || (choice !== 'light' && system.matches);
    root.dataset.theme = dark ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]').content = dark ? '#0d1627' : '#14213d';
    if (button) {
      button.title = dark ? 'Ativar modo claro' : 'Ativar modo escuro';
      button.setAttribute('aria-label', button.title);
    }
  }
  readChoice();
  apply();
  document.addEventListener('DOMContentLoaded', () => {
    button = document.getElementById('themeToggle');
    apply();
    button.addEventListener('click', () => {
      choice = root.dataset.theme === 'dark' ? 'light' : 'dark';
      try { localStorage.setItem(key, choice); } catch { /* Keep this tab usable. */ }
      apply();
    });
  });
  system.addEventListener?.('change', apply);
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) { readChoice(); apply(); }
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) { readChoice(); apply(); }
  });
})();
