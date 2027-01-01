// Apply the last server-confirmed theme before the stylesheet paints.
try {
    const savedTheme = JSON.parse(localStorage.getItem('aichat-theme'));
    const mode = savedTheme?.theme_mode;
    const palette = savedTheme?.theme_palette;
    if (['dark', 'light', 'auto'].includes(mode) && ['indigo', 'green', 'blue', 'amber'].includes(palette)) {
        const { dataset } = document.documentElement;
        dataset.themeMode = mode;
        dataset.theme = mode === 'auto' ? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light') : mode;
        dataset.palette = palette;
    }
} catch {}
