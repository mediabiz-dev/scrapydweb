// Loaded before the styles, so that a dark page never shows up in white first.
// The theme is the one chosen with the button in the top bar, or else the one of the system.
(function () {
    var system = window.matchMedia('(prefers-color-scheme: dark)');

    function applyTheme() {
        var theme = null;
        try {
            theme = localStorage.getItem('theme');
        } catch (err) {console.log(err);}
        document.documentElement.classList.toggle('dark', theme ? theme == 'dark' : system.matches);
        document.dispatchEvent(new Event('themechange'));  // See stats.js
    }

    window.toggleTheme = function () {
        var dark = document.documentElement.classList.contains('dark');
        try {
            localStorage.setItem('theme', dark ? 'light' : 'dark');
        } catch (err) {console.log(err);}
        applyTheme();
    };

    applyTheme();
    system.addEventListener('change', applyTheme);
    // Chosen in another tab
    window.addEventListener('storage', function (event) {
        if (event.key == 'theme') {applyTheme();}
    });
})();
