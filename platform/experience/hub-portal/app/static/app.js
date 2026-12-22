// Hub portal: the light/dark choice (remembered in this browser, else the system's) and code
// highlighting. Runs in <head> so the theme is set before the first paint.
(function () {
  var KEY = "portal-theme", root = document.documentElement;
  try { var saved = localStorage.getItem(KEY); if (saved) root.setAttribute("data-theme", saved); } catch (e) {}
  function current() {
    return root.getAttribute("data-theme") ||
      (window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  }
  document.addEventListener("DOMContentLoaded", function () {
    var button = document.getElementById("theme-toggle");
    if (button) {
      button.setAttribute("aria-pressed", current() === "dark" ? "true" : "false");
      button.addEventListener("click", function () {
        var next = current() === "dark" ? "light" : "dark";
        root.setAttribute("data-theme", next);
        button.setAttribute("aria-pressed", next === "dark" ? "true" : "false");
        try { localStorage.setItem(KEY, next); } catch (e) {}
      });
    }
    if (window.hljs) {
      document.querySelectorAll("pre code[class*='language-']").forEach(function (el) { hljs.highlightElement(el); });
    }
  });
})();
