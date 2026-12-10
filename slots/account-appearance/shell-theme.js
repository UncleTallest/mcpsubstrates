(() => {
  const key = 'ut-theme';
  let current = 'dark';

  function applyTheme(preference) {
    current = preference === 'light' ? 'light' : 'dark';
    document.documentElement.classList.toggle('theme-light', current === 'light');
    document.querySelector('.shell-theme-toggle')
      ?.setAttribute('aria-pressed', String(current === 'light'));
  }

  function restoreTheme() {
    try { applyTheme(localStorage.getItem(key)); }
    catch { applyTheme(current); }
  }

  restoreTheme();
  document.addEventListener('DOMContentLoaded', () => {
    restoreTheme();
    document.querySelector('.shell-theme-toggle')?.addEventListener('click', () => {
      applyTheme(current === 'light' ? 'dark' : 'light');
      try { localStorage.setItem(key, current); }
      catch { /* The selected theme still applies to this document. */ }
    });
  });
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) restoreTheme();
  });
  window.addEventListener('pageshow', restoreTheme);
})();
