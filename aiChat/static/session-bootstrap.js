(() => {
    const data = document.getElementById('__SESSION_TOKEN__');
    if (data) window.__SESSION_TOKEN__ = JSON.parse(data.textContent);
})();
